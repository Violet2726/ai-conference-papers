import { test, expect } from '@playwright/test'
import { production } from './production.ts'
import { review } from '../src/data/exchange.ts'
import { readFile, readdir } from 'node:fs/promises'
import { queryFrom, wireQuery } from '../../contracts/query.ts'
import { searchPath } from '../src/data/exchange.ts'
import { Core } from '../../paperdata/reader/core.ts'
import type { Page, Detail } from '../../contracts/catalog.ts'

const formatter = await Core.open()
const citeKey = (text: string) => formatter.scalar<string>({ op: 'cite_key', text })
const parse = async (p: string) => JSON.parse(await readFile(p, 'utf8'))
test('production worker matches SDK in the browser', async ({ page }) => {
  test.setTimeout(360_000)
  const file = (await readdir('dist/assets')).find((p) => /^worker-.*\.js$/.test(p))
  expect(file).toBeTruthy()
  const pin = await parse('dist/catalog.json')
  const examplePin = await parse('../.checks/example.json')
  const expected =
    pin.snapshot === examplePin.snapshot ? await parse('../.checks/example-expected.json') : production
  if (!expected) throw Error('No SDK comparison for the staged snapshot')
  expect(expected.snapshot).toBe(pin.snapshot)
  await page.goto('/')
  // Exercise the exact bundled worker without a public test channel in the app.
  const engine = await page.evaluateHandle(async (workerURL) => {
    const w = new Worker(workerURL, { type: 'module' })
    let id = 0
    function ask(method: string, data: unknown) {
      return new Promise<any>((resolve, reject) => {
        w.onmessage = ({ data: r }) => {
          if ('progress' in r) return
          resolve(r)
        }
        w.onerror = () => reject(new Error('worker error'))
        w.postMessage({ id: ++id, method, data })
      })
    }
    const start = await ask('init', { base: document.baseURI })
    if (!start.ok) throw new Error(start.error)
    if (!(start.module instanceof WebAssembly.Module) || WebAssembly.Module.imports(start.module).length)
      throw new Error('Expected the shared, host-independent module')
    return { ask, stop: () => w.terminate() }
  }, '/assets/' + file)
  for (const c of expected.cases) {
    const got = await engine.evaluate(
      (worker, q) => worker.ask('page', { q, offset: 0, limit: 20, firstVisible: 5 }),
      c.input,
    )
    const tag = JSON.stringify(c.input)
    if (c.error) {
      expect(got.code, tag).toBe(c.error)
      if (c.details?.reason) {
        const [reason, field] = got.error.split(':')
        expect(reason, tag).toBe(c.details.reason)
        if (field) expect(field, tag).toBe(c.details.field)
      }
      continue
    }
    expect(got.ok, tag + ' ' + got.error).toBe(true)
    const data: Page = got.data
    expect(data.expansions, tag).toEqual(c.expansions)
    expect(data.terms, tag).toEqual(c.terms)
    expect(data.unmatched, tag).toEqual(c.unmatched)
    const ids = data.hits.map((h) => h.card.id)
    expect(ids, tag).toEqual(c.ids)
    expect(data.total, tag).toBe(c.total)
    expect(data.facets, tag).toEqual(c.facets)
    expect(data.scope, tag).toEqual(c.scope)
    expect(data.warnings, tag).toEqual(c.warnings)
    expect(wireQuery(data.query), tag).toEqual(c.query)
    expect(ids.slice(0, 3).map(citeKey), tag).toEqual(c.cite_keys)
    if (c.url) expect(searchPath(pin.snapshot, data.query, ids[0]), tag).toBe(c.url)
    for (const [i, matches] of c.matches.entries()) {
      const reply = await engine.evaluate((worker, d) => worker.ask('detail', d), {
        q: c.input,
        id: ids[i],
      })
      expect(reply.ok, tag).toBe(true)
      const detail: Detail = reply.data
      expect(detail.matches, tag).toEqual(matches)
    }
    if (c.exports) {
      const { review: fromSDK, sha256 } = c.exports
      const { created_at, ...fromWeb } = review(pin.snapshot, data.query, fromSDK.ids)
      expect(fromWeb, tag).toEqual(fromSDK)
      const imported = await engine.evaluate((w, doc) => w.ask('review', doc), {
        ...fromSDK,
        created_at,
      })
      expect(imported.data, tag).toEqual({
        matched: fromSDK.ids,
        count: c.total,
        outside: [],
        missing: [],
        duplicate: [],
      })
      const [first, ...rest] = fromSDK.ids as string[]
      const mixed = first!.replace(/^[^-]+/, (s) => s.toUpperCase())
      const missing = 'acl-2023-notInTheIndex'
      const noisy = await engine.evaluate((w, doc) => w.ask('review', doc), {
        ...fromSDK,
        created_at,
        ids: [mixed, missing, ...rest, first, missing],
      })
      expect(noisy.data, tag).toEqual({
        matched: fromSDK.ids,
        count: c.total,
        outside: [],
        missing: [missing],
        duplicate: [first, missing],
      })
      for (const [format, expectedDigest] of Object.entries(sha256)) {
        const bytes = await engine.evaluate(
          async (worker, args) => {
            const response = await worker.ask('export', args)
            if (!response.ok) throw Error(response.code)
            const hash = await crypto.subtle.digest('SHA-256', await response.data.file.arrayBuffer())
            return {
              count: response.data.count,
              digest: Array.from(new Uint8Array(hash), (v) => v.toString(16).padStart(2, '0')).join(''),
            }
          },
          { format, q: c.input, ids: fromSDK.ids },
        )
        expect(bytes, tag + ' ' + format).toEqual({ count: fromSDK.ids.length, digest: expectedDigest })
      }
    }
    if (c.next_ids) {
      const r = await engine.evaluate(
        (worker, q) => worker.ask('page', { q, offset: 20, limit: 5 }),
        c.input,
      )
      expect(
        (r.data as Page).hits.map((h) => h.card.id),
        tag,
      ).toEqual(c.next_ids)
    }
  }
  if (pin.snapshot === examplePin.snapshot) {
    const vectors = await parse('../contracts/catalog/vectors.json')
    for (const v of vectors) {
      const r = await engine.evaluate(
        (worker, q) => worker.ask('page', { q, offset: 0, limit: 20 }),
        v.query,
      )
      if (v.error) expect(r.code).toBe(v.error)
      else {
        expect((r.data as Page).hits.map((h) => h.card.id)).toEqual(v.ids)
        expect((r.data as Page).query).toEqual(queryFrom(v.query))
      }
    }
  }
  await engine.evaluate((w) => w.stop())
})

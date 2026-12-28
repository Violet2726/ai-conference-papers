import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { Store } from '../src/data/snapshot.ts'
import { searchPath, parseSearch } from '../src/data/exchange.ts'
import { citeKey } from '../src/data/formats.ts'
import { Engine } from '../src/data/engine.ts'
import { CatalogFailure } from '../src/data/types.ts'
import type { Query, Pin } from '../src/data/types.ts'
import { queryFrom, wireQuery } from '../src/data/query.ts'

type Vector = { query: Partial<Query>; ids?: string[]; error?: string }
type Sample = {
  input: Partial<Query>
  query: Partial<Query>
  error?: string
  details?: { reason?: string }
  ids: string[]
  matches: unknown[][]
  next_ids?: string[]
  url?: string
  cite_keys: string[]
  total: number
  facets: unknown
  warnings: string[]
  terms?: string[]
  unmatched?: string[]
  expansions?: Record<string, string>
  scope: unknown
}
const path = process.env.ACP_CONTRACTS
const base = 'tests/sample'
const parse = async (p: string) => JSON.parse(await readFile(p, 'utf8'))
const open = async (root: string, pin: Pin) =>
  new Engine(await Store.open(async (p) => new Uint8Array(await readFile(join(root, p))), pin))
async function cases<T extends { error?: string; details?: { reason?: string } }>(
  entries: T[],
  run: (c: T) => Promise<void>,
) {
  const errors: string[] = []
  for (const [i, c] of entries.entries()) {
    try {
      await run(c)
      if (c.error) errors.push('#' + i + ' missing error ' + c.error)
    } catch (e) {
      if (!(
        e instanceof CatalogFailure &&
        c.error === e.code &&
        (!c.details?.reason || e.message.split(':')[0] === c.details.reason)
      ))
        errors.push('#' + i + ' ' + JSON.stringify(c).slice(0, 105) + ' ' + String(e).slice(0, 370))
    }
  }
  assert.equal(errors.length, 0, errors.slice(0, 8).join('\n'))
}
const vectors: Vector[] = await parse(join(base, 'vectors.json'))
test(vectors.length + ' independent scan cases', async () => {
  const engine = await open(base, await parse(join(base, 'pin.json')))
  await cases(vectors, async (c) => {
    const page = await engine.search({ q: queryFrom(c.query), limit: 20, offset: 0 })
    assert.deepEqual(
      page.hits.map((h) => h.card.id),
      c.ids,
    )
  })
})
for (const key of path ? ['example', 'acl', 'full'] : ['example']) {
  const root = path ? join(path, key) : base
  const pin: Pin = await parse(path ? join(path, key + '.json') : join(base, 'pin.json'))
  const values: { cases: Sample[]; snapshot: string } = await parse(
    path ? join(path, key + '-expected.json') : join(base, 'cases.json'),
  )
  test(key + ' · ' + values.cases.length + ' SDK results with facets, evidence and paging', async () => {
    assert.equal(values.snapshot, pin.snapshot)
    const engine = await open(root, pin)
    await cases(values.cases, async (c) => {
      const q = queryFrom(c.input)
      const page = await engine.search({ q, offset: 0, limit: 20 })
      assert.deepEqual(wireQuery(page.query), c.query)
      assert.equal(page.total, c.total)
      assert.deepEqual(
        page.hits.map((h) => h.card.id),
        c.ids,
      )
      assert.deepEqual(page.scope, c.scope)
      assert.deepEqual(page.warnings, c.warnings)
      assert.deepEqual(page.expansions, c.expansions)
      assert.deepEqual(page.terms, c.terms)
      assert.deepEqual(page.unmatched, c.unmatched)
      assert.deepEqual(JSON.parse(JSON.stringify(page.facets)), c.facets)
      assert.deepEqual(c.ids.slice(0, 3).map(citeKey), c.cite_keys)
      if (c.url) {
        assert.equal(searchPath(pin.snapshot, q, c.ids[0]), c.url)
        assert.deepEqual(parseSearch(new URLSearchParams(c.url.split('?')[1])).q, q)
      }
      for (const [i, r] of c.matches.entries())
        assert.deepEqual((await engine.detail(c.ids[i]!, q)).matches, r)
      if (c.next_ids) {
        const next = await engine.search({ q, offset: 20, limit: 5 })
        assert.deepEqual(
          next.hits.map((h) => h.card.id),
          c.next_ids,
        )
      }
    })
  })
}

test('a pasted title uses a verified catalog hit and keeps filters, authors and replay semantics', async () => {
  const paths: string[] = []
  const engine = new Engine(
    await Store.open(
      async (p) => {
        paths.push(p)
        return new Uint8Array(await readFile(join(base, p)))
      },
      await parse(join(base, 'pin.json')),
    ),
  )
  const raw = 'C++ retrieval augmented generation'
  const find = (q: string, pasted = true, author = '') =>
    engine.search({
      q: queryFrom({ q, author }),
      offset: 0,
      limit: 20,
      fromInput: pasted ? 'paste' : 'text',
    })
  const known = await find(raw)
  assert.equal(known.hits[0]?.titleHits[0]?.text, raw)
  assert.ok(!paths.some((p) => p.startsWith('search/terms/')))
  const page = await find(raw, true, 'Li Wei')
  assert.equal(page.query.q, 'title:"' + raw + '"')
  assert.equal(page.query.author, 'Li Wei')
  assert.deepEqual(
    page.hits.map((h) => h.card.id),
    ['iclr-2025-a'],
  )
  assert.deepEqual((await engine.search({ q: page.query, offset: 0, limit: 20 })).hits, page.hits)
  assert.equal((await find(raw, true, 'UnknownName')).total, 0)
  assert.equal((await find(raw, false)).query.q, raw)
  assert.equal((await find('retrieval augmented')).query.q, 'retrieval augmented')
  assert.equal((await find('RAG OR retrieval')).query.q, 'RAG OR retrieval')
  for (const bad of [
    'title:"unclosed field',
    'Missing: Unsupported Text',
    'https://example.org/a wrong url',
    'doi: 10.1 check',
  ]) {
    await assert.rejects(find(bad), { code: 'INVALID_QUERY' })
  }
  assert.ok(paths.some((p) => p.startsWith('lookup/keys/')))
})

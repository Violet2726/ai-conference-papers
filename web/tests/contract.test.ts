import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { Store } from '../../paperdata/reader/snapshot.ts'
import { searchPath, parseSearch } from '../src/data/exchange.ts'
import { Core } from '../../paperdata/reader/core.ts'
import { Engine } from '../src/data/engine.ts'
import { CatalogFailure } from '../../contracts/catalog.ts'
import type { Query, Pin } from '../../contracts/catalog.ts'
import { queryFrom, wireQuery } from '../../contracts/query.ts'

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
const formatter = await Core.open()
const citeKey = (text: string) => formatter.scalar<string>({ op: 'cite_key', text })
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

const full = path ? join(path, 'full') : process.env.ACP_DATA
if (full)
  test('verified pages bind each visible occurrence to its own source and original offsets', async () => {
    const engine = await open(
      full,
      await parse(path ? join(path, 'full.json') : '../paperdata/pin.json'),
    )
    const titles = await engine.reviewHits(
      ['iclr-2023-39z0zPZ0AvB'],
      queryFrom({ q: 'title:nullspace' }),
    )
    assert.deepEqual(
      titles[0]!.titleHits.map((h) => [h.start, h.text]),
      [
        [17, 'nullspace'],
        [28, 'Nullspace'],
      ],
    )
    const item = await engine.detail(
      'iclr-2023-CJd-BtnwtXq',
      queryFrom({ q: 'abstract:graph OR abstract:graph OR title:missing oversmoothing' }),
    )
    assert.equal(item.matches.length, 1)
    assert.deepEqual(item.matches[0], item.abstractHits[0])
    assert.deepEqual(
      item.abstractHits.map((h) => [h.start, h.text]),
      [
        [63, 'Graph'],
        [189, 'graph'],
        [408, 'graph'],
        [649, 'graphs'],
        [920, 'graphs'],
        [1288, 'graph'],
        [1326, 'graphs'],
      ],
    )
    const original = Array.from(item.paper.abstract!)
    for (const { start, end, text } of item.abstractHits)
      assert.equal(original.slice(start, end).join(''), text)
    const core = await engine.core
    assert.throws(
      () =>
        core.scalar(
          { op: 'hits', role: 'details', query: { q: 'abstract:graph' }, ordinals: [0] },
          new TextEncoder().encode('[{}]'),
        ),
      (error: unknown) => error instanceof CatalogFailure && error.code === 'INVALID_ARGUMENT',
    )
  })
if (full)
  test('WebAssembly resolves printed model names only at entry and returns replayable evidence', async () => {
    const engine = await open(
      full,
      await parse(path ? join(path, 'full.json') : '../paperdata/pin.json'),
    )
    for (const [typed, raw, id] of [
      ['K²VAE', '$K^2$VAE', 'icml-2025-71Mm8GDGYd'],
      ['A₂DEPT', '$A_2$DEPT', 'icml-2026-IymM8s8Dme'],
      ['P2C2Net', 'P$^2$C$^2$Net', 'neurips-2024-motImXq3B1'],
      ['3DGS2-TR', '3DGS$^2$-TR', 'icml-2026-Kaliw0BQL9'],
    ] as const) {
      const request = { q: queryFrom({ q: typed }), offset: 0, limit: 5 }
      const page = await engine.search({ ...request, fromInput: 'text' })
      assert.equal(page.query.q, 'title:"' + raw + '"')
      assert.deepEqual(
        page.hits.map((h) => h.card.id),
        [id],
      )
      const { titleHits, card } = page.hits[0]!
      assert.ok(titleHits.length)
      for (const m of titleHits)
        assert.equal(Array.from(card.title).slice(m.start, m.end).join(''), m.text)
      const replay = await engine.search({ ...request, q: page.query })
      assert.deepEqual(replay.hits, page.hits)
      assert.equal((await engine.search(request)).total, 0)
    }
    for (const q of ['K₂VAE', 'S2AM³D']) {
      const page = await engine.search({ q: queryFrom({ q }), fromInput: 'text', offset: 0, limit: 5 })
      assert.equal(page.query.q, q)
    }
  })

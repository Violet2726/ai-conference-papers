import { prepareLocal } from '../src/data/local.ts'
import { transferUrl } from '../src/translation/transfer.ts'
import { jobPath, uploadPath } from '../../cloud/storage.ts'
import { randomUUID } from 'node:crypto'
import { minimal } from '../../contracts/catalog.ts'
import { reviewSignals } from '../../contracts/translation.ts'
import { locatedReasons } from '../../contracts/editions.ts'
import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { Engine } from '../src/data/engine.ts'
import { Store } from '../../paperdata/reader/snapshot.ts'
import { digest, readLimited } from '../../contracts/bytes.ts'
import { queryFrom } from '../../contracts/query.ts'
import type { Entry, Pack, Pin, Match } from '../../contracts/catalog.ts'
import { formats } from '../../contracts/formats.ts'
import type { Format } from '../../contracts/formats.ts'
import { excerpt } from '../src/ui/snippet.ts'
import { backupFiles, translationKey, validateBackup, byteLimit } from '../../contracts/backup.ts'

await prepareLocal()

const root = '../.checks/example'
const raw = async (name: string) => new Uint8Array(await readFile(join(root, name)))
const pin: Pin = JSON.parse(await readFile('../.checks/example.json', 'utf8'))
const engine = new Engine(await Store.open(raw, pin))
const { paper } = await engine.detail('iclr-2025-a')
const entry = {
  card: minimal(paper),
  snapshot: pin.snapshot,
  saved: 1,
  opened: 2,
  read: true,
  note: '中英并排',
  version: 1,
  modified: 2,
}

test('private PDF grants bind the actual storage key before transfer or cache lookup', async () => {
  const owner = randomUUID(),
    id = randomUUID(),
    attempt = randomUUID()
  const auth = 'vercel-blob-delegation=test&vercel-blob-signature=test'
  const host = 'https://store.private.blob.vercel-storage.com/'
  const upload = uploadPath(owner, id)
  const send = 'https://vercel.com/api/blob/?pathname=' + encodeURIComponent(upload) + '&' + auth
  const file = { kind: 'upload', id, sha256: 'a'.repeat(64) } as const
  assert.equal((await transferUrl(send, owner, file, 'PUT')).href, send)
  await assert.rejects(transferUrl(send, owner, { ...file, id: attempt }, 'PUT'))
  await assert.rejects(transferUrl(send + '&pathname=other', owner, file, 'PUT'))
  await assert.rejects(transferUrl(send.replace('/api/blob/', '/'), owner, file, 'PUT'))
  const receive = new URL(upload + '?' + auth, host).href
  assert.equal((await transferUrl(receive, owner, file, 'GET')).href, receive)
  for (const address of [
    receive + '#extra',
    receive + '&' + auth,
    receive.replace('private.', 'public.'),
    receive.replace('papers/', 'other/../papers/'),
    receive.replace('papers/', 'other/%2e%2e/papers/'),
    receive.replace('uploads/', 'uploads%2F'),
    receive.replace(auth, 'cache=0'),
  ])
    await assert.rejects(transferUrl(address, owner, file, 'GET'))
  const copy = (kind: 'original' | 'bilingual') => host + jobPath(owner, id, attempt, kind) + '?' + auth
  const target = { kind: 'bilingual', id } as const
  assert.equal((await transferUrl(copy('bilingual'), owner, target, 'GET')).href, copy('bilingual'))
  await assert.rejects(transferUrl(copy('bilingual'), randomUUID(), target, 'GET'))
  await assert.rejects(transferUrl(copy('bilingual'), owner, { ...target, id: attempt }, 'GET'))
  await assert.rejects(transferUrl(copy('bilingual'), owner, { ...target, kind: 'monolingual' }, 'GET'))
  const original = { kind: 'original', sha256: file.sha256 } as const
  assert.equal((await transferUrl(copy('original'), owner, original, 'GET')).href, copy('original'))
  await assert.rejects(transferUrl(copy('original'), owner, target, 'GET'))
})

test('a packed read combines adjacent members only and delivers exact byte slices', async () => {
  const calls: number[][] = []
  const bytes = Uint8Array.from({ length: 28 }, (_, i) => i)
  const reader = Object.assign(
    async (path: string, size: number, _signal?: AbortSignal, pack?: Pack) => {
      if (!pack) return raw(path)
      calls.push([pack.offset, size])
      return bytes.subarray(pack.offset, pack.offset + size)
    },
    { packed: true },
  )
  const store = await Store.open(reader, pin)
  const parts: Entry[] = [2, 5, 8, 17, 20, 23].map((offset, index) => ({
    ...store.manifest.files[0]!,
    path: 'search/cards/' + index + '.json.gz',
    bytes: 3,
    pack: { path: 'search/cards/p1-' + (index < 5 ? '0' : '5') + '.bin', bytes: 28, offset },
  }))
  const seen = new Set<string>()
  await store.feed(parts, (block, value) => {
    const start = block.pack!.offset
    assert.deepEqual(value, bytes.subarray(start, start + 3))
    seen.add(block.path)
  })
  assert.deepEqual(calls, [
    [2, 9],
    [17, 6],
    [23, 3],
  ])
  assert.equal(seen.size, parts.length)
  calls.length = 0
  reader.packed = false
  await store.feed(parts, () => {})
  assert.deepEqual(
    calls,
    parts.map((p) => [p.pack!.offset, 3]),
  )
})

test('shared data read survives cancellation of one subscriber', async () => {
  let release!: () => void
  const gate = new Promise<void>((r) => {
    release = r
  })
  let count = 0
  let shared: AbortSignal | undefined
  const store = await Store.open(async (path, _, signal) => {
    if (path !== 'manifest.json') {
      count++
      shared = signal
      await gate
      signal?.throwIfAborted()
    }
    return raw(path)
  }, pin)
  const reader = new AbortController()
  const core = await new Engine(store).core
  const first = core.request({ op: 'prime', roles: ['facets'] }, reader.signal)
  const second = core.request({ op: 'prime', roles: ['facets'] })
  reader.abort()
  await assert.rejects(first, { name: 'AbortError' })
  assert.equal(shared?.aborted, false)
  release()
  assert.ok(await second)
  assert.equal(count, 1)
  await core.request({ op: 'prime', roles: ['facets'] })
  assert.equal(count, 1)
})
test('abandoned read is aborted and a subsequent caller can recover', async () => {
  let count = 0
  const store = await Store.open(async (path, _, signal) => {
    if (path !== 'manifest.json' && count++ === 0) {
      await new Promise<void>((_, reject) =>
        signal!.addEventListener('abort', () => reject(signal!.reason), { once: true }),
      )
    }
    return raw(path)
  }, pin)
  const a = new AbortController()
  const core = await new Engine(store).core
  const abandoned = core.request({ op: 'prime', roles: ['facets'] }, a.signal)
  a.abort()
  const next = core.request({ op: 'prime', roles: ['facets'] })
  await assert.rejects(abandoned, { name: 'AbortError' })
  assert.ok(await next)
  assert.equal(count, 2)
})
test('pin check precedes decoding, invalid blocks never enter the cache, stream limit cancels input', async () => {
  await assert.rejects(Store.open(raw, { ...pin, snapshot: 'c'.repeat(64) }), {
    code: 'INTEGRITY_FAILED',
  })
  let broken = true
  const store = await Store.open(async (name) => {
    const bytes = await raw(name)
    if (name !== 'manifest.json' && broken) bytes[0] = 13
    return bytes
  }, pin)
  const core = await new Engine(store).core
  await assert.rejects(core.request({ op: 'prime', roles: ['facets'] }), { code: 'INTEGRITY_FAILED' })
  broken = false
  assert.ok(await core.request({ op: 'prime', roles: ['facets'] }))
  let cancelled = false
  const source = new ReadableStream({
    start(c) {
      c.enqueue(new Uint8Array(65))
    },
    cancel() {
      cancelled = true
    },
  })
  await assert.rejects(readLimited(source, 64), { code: 'INTEGRITY_FAILED' })
  assert.equal(cancelled, true)
})
test('query length and hits count Unicode code points, not UTF-16 units', () => {
  assert.equal(queryFrom({ q: '🪻'.repeat(512) }).q.length, 1024)
  for (const q of ['🪻'.repeat(513), '\ud800', 'x\0y']) {
    assert.throws(() => queryFrom({ q }), { code: 'INVALID_QUERY' })
  }
  const before = '😃 论文. '.repeat(120)
  const text = before + '🧪 C#'
  const start = Array.from(before).length + 2
  const hit: Match = {
    field: 'abstract',
    term: 'C#',
    text: 'C#',
    start,
    end: start + 2,
    expanded: false,
  }
  for (const compact of [true, false]) {
    const snippet = excerpt(text, [hit], compact)
    const m = snippet.marks[0]!
    assert.equal(Array.from(snippet.text).slice(m.start, m.end).join(''), 'C#')
    assert.ok(snippet.text.startsWith('… '))
  }
})
test('chunked citations, CSV formula guards, literal TeX and private fields', async () => {
  const core = await engine.core
  const citations = core.format.bind(core)
  const risky = {
    ...paper,
    title: '  ＝ a, "x" \n# & \\',
    authors: ['=SUM(1)', '李'],
    note: 'secret note',
    privateKey: 'never ship',
  }
  for (const fmt of Object.keys(formats) as Format[]) {
    const result = citations([paper, risky], fmt)
    assert.equal(result, citations([paper], fmt, 0, false) + citations([risky], fmt, 1, true))
    assert.doesNotMatch(result, /secret note|never ship/)
  }
  const csv = citations([risky], 'csv')
  assert.ok(csv.includes('"\'  ＝ a, ""x""'))
  assert.ok(csv.includes("'=SUM(1)"))
  assert.ok(citations([risky], 'bibtex').includes('\\# \\& \\textbackslash{}'))
  assert.equal(JSON.parse(citations([paper, risky], 'csl-json')).length, 2)
  assert.doesNotMatch(citations([risky], 'ris'), /x" \n/)
})
test('a large library is partitioned into independently restorable parts', async () => {
  const papers = Array.from({ length: 10001 }, (_, i) => ({
    ...entry,
    card: { ...entry.card, id: 'iclr-2025-n' + i },
  }))
  const files = await backupFiles({ papers, queries: [], translations: [] })
  assert.equal(files.length, 2)
  const ids = new Set<string>()
  for (const file of files.reverse()) {
    assert.ok(file.size < byteLimit)
    for (const r of await validateBackup(JSON.parse(await file.text()))) ids.add(r.key)
  }
  assert.equal(ids.size, papers.length)
})
test('backup checksum alone cannot bind a translation to the wrong paper or model', async () => {
  const sourceHash = await digest('test')
  const key = await translationKey(paper.id, sourceHash, 'zh-CN', 'Exam')
  const translation = {
    key,
    sourceHash,
    paperId: paper.id,
    model: 'Exam',
    title: '已译',
    abstract: '',
    target: 'zh-CN',
    created: 10,
    signals: [{ code: 'claim_direction', fields: ['abstract'] }],
    retainedOnly: false,
  }
  const restored = async (model: string) => {
    const files = await backupFiles({
      papers: [entry],
      queries: [],
      translations: [{ ...translation, model }],
    })
    return validateBackup(JSON.parse(await files[0]!.text()))
  }
  assert.equal((await restored('Exam')).length, 2)
  await assert.rejects(restored('Other'), { code: 'INVALID_BACKUP' })
})

test('one-sided review locations resolve against the selected edition without editing the receipt', () => {
  const report = {
    semantic_review: 'not_performed',
    level: 'review',
    reasons: [
      { code: 'pdf_math_symbols', source_pages: [9, 11] },
      { code: 'unknown', source_pages: [], output_pages: [2] },
      { code: 'terminology_incomplete' },
    ],
    page_mapping: [9, 10, 11].map((source_page, i) => ({ source_page, output_page: i + 1 })),
  } as const
  const receipt: unknown = structuredClone(report)
  assert.ok(reviewSignals(receipt))
  assert.deepEqual(locatedReasons(receipt), [
    { code: 'pdf_math_symbols', source_pages: [9, 11], output_pages: [1, 3] },
    { code: 'unknown', source_pages: [10], output_pages: [2] },
    { code: 'terminology_incomplete' },
  ])
  assert.deepEqual(receipt, report)
  assert.deepEqual(locatedReasons(null), [])
})

test('PDF coverage is bounded by the selected edition and distinguishes retained from verified', () => {
  const report = {
    level: 'review',
    semantic_review: 'not_performed',
    reasons: [{ code: 'alignment_unverified', source_pages: [17] }],
    page_mapping: [{ source_page: 17, output_page: 1 }],
  }
  const coverage = { required: 9, verified: 8, retained: 13, source_pages: 1, checked_pages: 1 }
  assert.ok(reviewSignals({ ...report, coverage }))
  assert.ok(reviewSignals({ ...report, coverage: {} }))
  assert.ok(reviewSignals({ ...report, coverage: { required: null, verified: null } }))
  assert.ok(!reviewSignals({ ...report, coverage, level: 'checked', reasons: [] }))
  assert.ok(
    reviewSignals({ ...report, coverage: { ...coverage, verified: 9 }, level: 'checked', reasons: [] }),
  )
  const checked = { ...report, level: 'checked', reasons: [] }
  assert.ok(reviewSignals(checked))
  const part = { ...coverage, verified: 9, checked_pages: 0 }
  assert.ok(reviewSignals({ ...report, coverage: part }))
  assert.ok(!reviewSignals({ ...checked, coverage: part }))
  assert.ok(!reviewSignals({ ...checked, coverage: { checked_pages: 0 } }))
  for (const invalid of [
    { required: 7 },
    { verified: 10 },
    { verified: 0.2 },
    { retained: -1 },
    { retained: 2 ** 53 },
    { source_pages: 17 },
    { checked_pages: 2 },
    { checked_pages: '1' },
  ])
    assert.ok(!reviewSignals({ ...report, coverage: { ...coverage, ...invalid } }))
  assert.ok(!reviewSignals({ ...report, coverage: [] }))
})

test('glossary evidence can be shortened without inflating literal matches or claiming a clean report', () => {
  const term = { src: 'kernel', tgt: '核函数', source_rows: 4, rendered_rows: 1 }
  const suggestion = {
    code: 'terminology_inconsistent',
    terminology_term_count: 3,
    terminology_terms: [term],
    output_pages: [1],
  }
  const report = {
    level: 'review',
    semantic_review: 'not_performed',
    reasons: [suggestion],
    page_mapping: [{ source_page: 7, output_page: 1 }],
  }
  assert.ok(reviewSignals(report))
  assert.deepEqual(locatedReasons(report)[0]?.source_pages, [7])
  assert.ok(!reviewSignals({ ...report, level: 'checked' }))
  assert.ok(!reviewSignals({ ...report, reasons: [{ ...suggestion, terminology_term_count: 0 }] }))
  for (const edit of [{ source_rows: 0 }, { rendered_rows: 5 }])
    assert.ok(
      !reviewSignals({
        ...report,
        reasons: [{ ...suggestion, terminology_terms: [{ ...term, ...edit }] }],
      }),
    )
})

test('service report distinguishes one-based source/output pages and preserves unfamiliar signals', () => {
  const report = {
    semantic_review: 'not_performed',
    level: 'review',
    reasons: [{ code: 'new_check', fields: ['title'] }],
    page_mapping: [{ source_page: 9, output_page: 1 }],
  }
  assert.ok(reviewSignals(report))
  assert.ok(
    reviewSignals({
      ...report,
      reasons: [{ code: 'alignment_unverified', source_pages: [9], output_pages: [1] }],
    }),
  )
  assert.ok(
    !reviewSignals({
      ...report,
      reasons: [{ code: 'alignment_unverified', source_pages: [8], output_pages: [1] }],
    }),
  )
  assert.ok(
    !reviewSignals({
      ...report,
      page_mapping: [...report.page_mapping, { source_page: 11, output_page: 2 }],
    }),
  )
  assert.ok(!reviewSignals({ ...report, page_mapping: [{ source_page: 9, output_page: 3 }] }))
  assert.ok(
    !reviewSignals({ ...report, reasons: [{ code: 'alignment_unverified', output_pages: [2] }] }),
  )
  assert.ok(
    !reviewSignals({
      ...report,
      reasons: [{ code: 'pdf_links_not_fully_preserved', source_pages: [10] }],
    }),
  )
  assert.ok(
    !reviewSignals({ ...report, reasons: [{ code: 'upstream_fallback_used', output_pages: [1, 1] }] }),
  )
  assert.ok(!reviewSignals({ ...report, semantic_review: 'approved' }))
  assert.ok(!reviewSignals({ ...report, page_mapping: [{ source_page: 0, output_page: 1 }] }))
  assert.ok(!reviewSignals({ ...report, reasons: [{ code: 'claim_direction', fields: 42 }] }))
})
test('facet validation overlaps term reads and still gates the result', async () => {
  const query = { q: queryFrom({ q: 'retrieval' }), offset: 0, limit: 20, firstVisible: 2 }
  const expected = await engine.search(query)
  assert.ok(expected.total)
  for (const mode of ['cold', 'corrupt', 'invalid-filter']) {
    const requests: string[] = []
    let release!: () => void
    const started = new Promise<void>((resolve) => {
      release = resolve
    })
    const store = await Store.open(async (path) => {
      requests.push(path)
      const bytes = await raw(path)
      if (path.startsWith('search/terms/')) release()
      if (path === 'search/facets.json.gz' && mode !== 'invalid-filter') {
        await started
        if (mode === 'corrupt') bytes[0] = 0
      }
      return bytes
    }, pin)
    const s = new Engine(store)
    if (mode === 'invalid-filter') {
      await assert.rejects(
        s.search({ ...query, q: queryFrom({ q: 'retrieval', tracks: ['missing'] }) }),
        { code: 'INVALID_QUERY' },
      )
      assert.ok(!requests.some((p) => p.startsWith('search/terms/')))
    } else if (mode === 'corrupt') {
      await assert.rejects(s.search(query), { code: 'INTEGRITY_FAILED' })
      assert.ok(!requests.some((p) => p.includes('search/cards') || p.includes('search/details')))
    } else {
      assert.deepEqual(await s.search(query), expected)
      assert.equal(requests.filter((p) => p.startsWith('search/terms/')).length, 1)
    }
  }
})

test('the first visible block serves both titles and details, while corrupt detail bytes stay unavailable', async () => {
  const query = { q: queryFrom({}), offset: 0, limit: 20 }
  const expected = await engine.search(query)
  for (const broken of ['', 'search/details/', 'search/details.json.gz']) {
    const names: string[] = []
    const s = new Engine(
      await Store.open(async (path) => {
        names.push(path)
        const body = await raw(path)
        if (broken && path.startsWith(broken)) body[0] = 0
        return body
      }, pin),
    )
    const result = await s.search({ ...query, firstVisible: 1 })
    assert.deepEqual(result, expected)
    assert.ok(!names.includes('search/lexicon.json.gz'))
    assert.equal(
      names.some((v) => v.startsWith('search/cards/')),
      !!broken,
    )
    assert.equal(names.filter((v) => v === 'search/details.json.gz').length, 1)
    if (broken) await assert.rejects(s.detail(paper.id), { code: 'INTEGRITY_FAILED' })
    else {
      const before = names.length
      assert.equal((await s.detail(paper.id)).paper.title, paper.title)
      assert.equal(names.length, before)
    }
  }
})

test('a deep link shares its detail block between the result and reader', async () => {
  for (const broken of [false, true]) {
    const requests: string[] = []
    const e = new Engine(
      await Store.open(async (path) => {
        requests.push(path)
        const bytes = await raw(path)
        if (broken && path.startsWith('search/details/')) bytes[0] = 0
        return bytes
      }, pin),
    )
    const found = await e.search({
      q: queryFrom({ q: paper.id }),
      anchor: paper.id,
      offset: 0,
      limit: 20,
    })
    assert.equal(found.hits[0]?.card.id, paper.id)
    assert.equal(requests.includes('search/cards.json.gz'), broken)
    assert.ok(!requests.includes('search/lexicon.json.gz'))
    if (broken) await assert.rejects(e.detail(paper.id), { code: 'INTEGRITY_FAILED' })
    else {
      assert.equal((await e.detail(paper.id)).paper.id, paper.id)
      assert.equal(requests.filter((path) => path.startsWith('search/details/')).length, 1)
    }
  }
})

test('reader rank is relative to the filtered result and includes its zero index', async () => {
  const e = new Engine(await Store.open(raw, pin))
  const args = { q: queryFrom({}), offset: 0, limit: 3 }
  const page = await e.search(args)
  assert.equal(page.hits.length, 3)
  const [a, b, c] = page.hits.map((h) => h.card.id)
  const scope = { ...args, limit: 1, omit: [a!] }
  for (const [anchor, id] of [b, c].entries()) {
    const at = await e.search({ ...scope, anchor })
    assert.equal(at.hits[0]?.card.id, id)
    assert.equal(at.position, anchor)
    assert.equal(at.offset, anchor)
  }
  for (const anchor of [-1, 0.5, page.total]) {
    await assert.rejects(e.search({ ...scope, anchor }), { code: 'INVALID_ARGUMENT' })
  }
})

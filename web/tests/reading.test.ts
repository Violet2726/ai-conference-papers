import { glyphs, reflow, divide, sideNote } from '../src/translation/page-lines.ts'
import { pageLayout, regions } from '../src/translation/page-layout.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { initial, features } from '../../cloud/policy.ts'
import { availablePdfs, editionOf } from '../../contracts/editions.ts'
import {
  checkedPdfPosition,
  lastCopy,
  readingPlace,
  savePdfPage,
  pdfStart,
  pdfPoint,
  mergePdfPositions,
} from '../../contracts/position.ts'
import { reconcile } from '../src/library/exchange.ts'
import { Core } from '../../paperdata/reader/core.ts'
import { prepareLocal } from '../src/data/local.ts'
import { notePreview } from '../src/library/notebook.ts'
import { excerptFile, excerpts, passage, uniqueHit } from '../src/translation/pdf-excerpts.ts'
import { pdfSearch } from '../src/translation/pdf-find.ts'
import { externalLink, resolveDestination } from '../src/translation/navigation.ts'
import type { PDFDocumentProxy } from 'pdfjs-dist'
import type { Task } from '../../contracts/translation.ts'

const id = 'icml-2024-35052'
const digest = '5'.repeat(64)

test('a synced PDF quotation is local to the matching file, side and task across readers', async () => {
  await prepareLocal()
  const pair = {
    kind: 'bilingual',
    sha256: 'a'.repeat(64),
    task: 'edition-a',
    first: 12,
    last: 16,
  } as const
  const point = { x: 0.25, y: 0.5 }
  const original = passage(
    pair,
    12,
    { side: 'source', point, text: 'typi-\ncally' },
    'Preprint arXiv 2401.12345v2',
    true,
  )
  assert.equal(
    original,
    '【Preprint arXiv 2401.12345v2 · #S4080ff5377aa0be01b467ef3/2 · Source p. 12】\n“typi-\ncally”',
  )
  const translated = '【机器译文 · #T40804c3e3ff23cba550de624 · 原文第 12 页】\n“表格检索 𝛼”'
  const note = [original, translated].join('\n\n')
  assert.equal(
    notePreview(note),
    '【Preprint arXiv 2401.12345v2 · Source p. 12】\n“typi-\ncally”\n\n【机器译文 · 原文第 12 页】\n“表格检索 𝛼”',
  )
  assert.deepEqual(excerpts(pair, notePreview(note)), [])
  const source = excerptFile(
    { task: { id: 'another', source_sha256: pair.sha256 }, kind: 'original' },
    1,
    24,
  )
  assert.deepEqual(
    excerpts(source, note).map((x) => x.side),
    ['source'],
  )
  assert.equal(
    passage(
      source,
      12,
      { side: 'source', point, text: 'typi-\ncally' },
      'Preprint arXiv 2401.12345v2',
      true,
    ),
    original,
  )
  assert.throws(() =>
    passage(source, 12, { side: 'translation', point, text: 'typi-\ncally' }, 'Preprint', true),
  )
  const results = excerpts(pair, note)
  assert.deepEqual(
    results.map((x) => x.text),
    ['typi-\ncally', '表格检索 𝛼'],
  )
  assert.deepEqual(
    excerpts({ ...pair, kind: 'monolingual' }, note).map((x) => x.side),
    ['translation'],
  )
  assert.deepEqual(
    excerpts({ ...pair, task: 'edition-b' }, note).map((x) => x.side),
    ['source'],
  )
  assert.deepEqual(excerpts({ ...pair, sha256: 'a'.repeat(63) + 'b' }, note), [])
  assert.deepEqual(excerpts({ ...pair, first: 13 }, note), [])
  assert.equal(uniqueHit(results[0]!.point, [{ x: 0.8, y: 0.3 }, point]), 1)
  assert.equal(uniqueHit(results[0]!.point, [point, point]), -1)
  assert.deepEqual(excerpts(pair, translated.replace('表格', '数据')), [])
})

test('PDF find maps synthetic EOLs to printed runs, reuses pages and stops on close', async () => {
  const requests: number[] = []
  const released: number[] = []
  const lines = ['🧠 data', 'pre-', 'processing and low-', 'rank maps, x².']
  const doc = {
    numPages: 3,
    async getPage(page: number) {
      requests.push(page)
      return {
        async getTextContent(options: object) {
          assert.deepEqual(options, { disableNormalization: true })
          return { items: lines.map((str) => ({ str, hasEOL: true })) }
        },
        cleanup() {
          released.push(page)
        },
      }
    },
  } as unknown as PDFDocumentProxy
  const scan = pdfSearch(doc, () => 2)
  const current = new AbortController()
  const found = scan('preprocessing and low-rank', current.signal)
  const first = (await found.next()).value!.hits[0]!
  assert.equal(first.page, 2)
  assert.equal(lines.join('').slice(first.from, first.to), 'pre-processing and low-rank')
  assert.deepEqual(first.snippet, {
    before: '🧠 data ',
    hit: 'preprocessing and low-rank',
    after: ' maps, x².',
  })
  current.abort()
  await assert.rejects(found.next(), { name: 'AbortError' })
  assert.deepEqual(requests, [2])

  const signal = new AbortController().signal
  const order: number[] = []
  for await (const { hits } of scan('rank', signal)) order.push(hits[0]!.page)
  assert.deepEqual(order, [2, 3, 1])
  assert.equal((await scan('x2', signal).next()).done, true)
  assert.deepEqual(requests, [2, 3, 1])
  assert.deepEqual(released, [3, 1])
})

function translated(now = 100): Task {
  const task = initial(
    randomUUID(),
    {
      kind: 'pdf',
      source: { type: 'paper', paper_id: id, snapshot: features.snapshot },
      provider_id: 'personal',
      model: 'scientific',
      target_language: 'zh-CN',
      outputs: ['monolingual'],
      pages: 'all',
      rights_confirmed: true,
      limits: features.limits,
    },
    now,
  )
  return {
    ...task,
    status: 'succeeded',
    source_pages: 22,
    source_version: 'proceedings',
    source_sha256: digest,
    artifact_state: 'available',
    available_outputs: ['monolingual'],
  }
}
test('ready versions prefer complete proceedings over a new excerpt, revision or preprint', () => {
  const full = translated(),
    partial = { first: 1, last: 3 }
  const copies: Task[] = [
    { ...translated(501), repair_from: full.id, pages: partial },
    { ...translated(401), source_version: 'preprint', preprint_id: '1234.56789v2' },
    { ...translated(301), pages: partial },
    { ...translated(201), source_version: 'review' },
    full,
  ]
  const gone: Task[] = [
    { ...translated(), expires_at: new Date().toISOString() },
    { ...translated(), status: 'failed' },
    { ...translated(), available_outputs: [] },
    { ...translated(), artifact_state: 'unavailable' },
    { ...translated(), artifact_state: 'deleted' },
    { ...translated(), source: { type: 'upload', reader_paper_id: 'different' } },
  ]
  assert.deepEqual(availablePdfs([...gone, ...copies], id), [
    full,
    copies[3],
    copies[1],
    copies[2],
    copies[0],
  ])
  const uploaded: Task = {
    ...translated(110),
    source_version: 'uploaded',
    source_match: 'title',
    source: { type: 'upload', upload_id: randomUUID(), reader_paper_id: id },
    source_pages: 31,
  }
  const alternatives = availablePdfs([copies[1]!, uploaded], id)
  assert.deepEqual(alternatives, [uploaded, copies[1]])
  assert.deepEqual(availablePdfs([{ ...uploaded, source_match: 'unconfirmed' }, full], id), [full])
  assert.equal(editionOf(alternatives[0]!), 'uploaded')
  const updated = { ...translated(801), model: 'new', profile_version: 3, pages: { first: 1, last: 22 } }
  assert.equal(availablePdfs([...copies, updated], id)[0], updated)
  const { source_version: _, ...unknown } = full
  assert.equal(editionOf(unknown), 'catalog')
  assert.equal(
    editionOf({ ...unknown, source: { type: 'upload', upload_id: randomUUID() } }),
    'uploaded',
  )
})

test('a page revision never displaces the full copy, even across concurrent offline edits', async () => {
  const full = translated()
  const excerpt = { ...full, pages: { first: 5, last: 9 } }
  const fix = { ...excerpt, pages: { first: 3, last: 3 }, repair_from: full.id }
  const other = { ...full, source_sha256: 'b'.repeat(64) }
  const progress = savePdfPage(full, 'monolingual', 7, 500)!
  assert.equal(pdfStart(excerpt, progress), 3)
  assert.equal(savePdfPage(fix, 'monolingual', 1, 600, progress), progress)
  const paused = savePdfPage(fix, 'bilingual', 1, 600, progress, { x: 0.25, y: 0.64 })!
  assert.equal(pdfStart(full, paused), 7)
  assert.deepEqual(pdfPoint(fix, 'bilingual', paused), { x: 0.25, y: 0.64 })
  assert.equal(pdfPoint(fix, 'bilingual', savePdfPage(fix, 'bilingual', 1, 601, paused)), undefined)
  const phone = savePdfPage(excerpt, 'monolingual', 5, 601, progress)!
  const pc = savePdfPage(other, 'monolingual', 13, 602, progress)!
  const record = { opened: 1, pdfPosition: progress }
  const sync = reconcile(
    await Core.open(),
    'papers',
    record,
    { ...record, pdfPosition: phone },
    { ...record, pdfPosition: pc },
  )
  const merged = checkedPdfPosition(sync.value!.pdfPosition, Number.isSafeInteger)
  assert.equal(pdfStart(full, merged), 7)
  assert.equal(pdfStart(excerpt, merged), 5)
  assert.equal(pdfStart(other, merged), 13)
  const alternate: Task = { ...full, model: 'new', outputs: ['bilingual'] }
  assert.equal(pdfStart(alternate, merged), 7)
  assert.equal(pdfStart({ ...full, pages: { first: 11, last: 14 } }, merged), 1)
  assert.equal(pdfStart(full, mergePdfPositions(merged, savePdfPage(full, 'monolingual', 4, 87)!)), 7)
  assert.throws(() => checkedPdfPosition({ ...progress, others: [progress] }, Number.isSafeInteger))
  assert.throws(() => checkedPdfPosition({ ...progress, first: 8, last: 11 }, Number.isSafeInteger))
})
test('a whole original shares the native source bookmark and never inherits a translated excerpt', () => {
  const selection = { ...translated(), pages: { first: 4, last: 7 } }
  const point = { x: 0.75, y: 0.16 }
  const excerpt = savePdfPage(selection, 'monolingual', 3, 10, undefined, point)!
  assert.equal(pdfStart(selection, excerpt, 'original'), 1)
  const current = savePdfPage(selection, 'original', 21, 11, excerpt, point)!
  assert.deepEqual(current, { sha256: digest, page: 21, at: 11, others: [excerpt] })
  assert.equal(pdfStart(selection, current, 'original'), 21)
  assert.equal(pdfStart(selection, current, 'monolingual'), 3)
  assert.deepEqual(pdfPoint(selection, 'monolingual', current), point)
  assert.equal(pdfPoint(selection, 'original', current), undefined)
  assert.equal(savePdfPage(selection, 'original', 21, 12, current, point), current)
  assert.equal(savePdfPage(selection, 'original', 23, 12, current), current)
  assert.deepEqual(lastCopy([selection], id, current), { task: selection, kind: 'original', page: 21 })
  const isolated = savePdfPage(selection, 'original', 21, 11)!
  for (const change of [
    { source_sha256: 'e'.repeat(64) },
    { source_match: 'unconfirmed' as const },
    { artifact_state: 'expired' as const },
    { source_pages: 20 },
  ])
    assert.equal(lastCopy([{ ...selection, ...change }], id, isolated), undefined)
  const receipt = { upload_id: randomUUID(), sha256: digest, pages: 22, bytes: 4096, expires_at: null }
  const uploaded: Task = {
    ...selection,
    source: { type: 'upload', upload_id: receipt.upload_id, reader_paper_id: id },
    source_match: 'title',
  }
  assert.equal(lastCopy([uploaded], id, isolated), undefined)
  assert.equal(lastCopy([uploaded], id, isolated, [{ ...receipt, sha256: 'e'.repeat(64) }]), undefined)
  assert.equal(
    lastCopy([uploaded], id, isolated, [{ ...receipt, expires_at: '2000-01-01T00:00:00Z' }]),
    undefined,
  )
  assert.equal(lastCopy([uploaded], id, isolated, [receipt])?.kind, 'original')
  const full = { ...selection, pages: 'all' as const }
  const complete = savePdfPage(full, 'monolingual', 5, 15, current, point)!
  assert.equal(pdfPoint(full, 'original', complete), undefined)
  assert.equal(pdfStart(full, complete, 'original'), 5)
  assert.equal(savePdfPage(full, 'original', 5, 16, complete)?.copy, undefined)
})

test('continue reading finds the latest available exact edition across saved ranges', () => {
  const original = translated()
  const selection = { ...translated(), pages: { first: 4, last: 7 } }
  const expired = { ...translated(), pages: { first: 8, last: 10 } }
  const first = savePdfPage(original, 'monolingual', 7, 500)!
  const next = savePdfPage(selection, 'monolingual', 3, 520, first)!
  const history = savePdfPage(expired, 'monolingual', 2, 550, next)!
  const jobs: Task[] = [original, selection, { ...expired, artifact_state: 'expired' }]
  assert.deepEqual(lastCopy(jobs, id, history), { task: selection, kind: 'monolingual', page: 6 })
  assert.equal(pdfStart(selection, history), 3)
  assert.equal(lastCopy([expired, ...jobs.slice(0, 2)], id, history)?.page, 9)
  assert.equal(lastCopy([original], id, history)?.page, 7)
  assert.equal(lastCopy([{ ...selection, source_match: 'unconfirmed' }], id, history), undefined)
  assert.equal(lastCopy([{ ...selection, id: randomUUID() }], id, history), undefined)
  const tied = savePdfPage(selection, 'monolingual', 3, first.at)!
  assert.equal(lastCopy(jobs, id, { ...first, others: [tied] })?.task, selection)
})
test('continue reading resolves only the last rendered file and its exact page range', () => {
  const first = translated()
  const another = translated(200)
  const subset = {
    ...first,
    pages: { first: 3, last: 6 },
    available_outputs: ['bilingual', 'monolingual'] as Task['available_outputs'],
  }
  const spot = savePdfPage(subset, 'bilingual', 3, 900)!
  const validated = checkedPdfPosition(spot, Number.isSafeInteger)
  assert.deepEqual(lastCopy([another, subset], id, validated), {
    task: subset,
    kind: 'bilingual',
    page: 5,
  })
  assert.equal(lastCopy([another], id, spot), undefined)
  assert.equal(lastCopy([subset], id + 'x', spot), undefined)
  for (const changed of [
    { pages: 'all' as const },
    { artifact_state: 'expired' as const },
    { source_sha256: 'c'.repeat(64) },
    { available_outputs: ['monolingual'] as Task['available_outputs'] },
  ]) {
    assert.equal(lastCopy([{ ...subset, ...changed }], id, spot), undefined)
  }
  const mono = savePdfPage(subset, 'monolingual', 3, 920, spot)!
  assert.equal(mono.copy?.kind, 'monolingual')
  assert.equal(pdfStart(subset, mono), 3)
  assert.equal(savePdfPage(subset, 'monolingual', 3, 930, mono), mono)
  assert.throws(() =>
    checkedPdfPosition({ ...spot, copy: { id: 'foreign', kind: 'text' } }, Number.isSafeInteger),
  )
})

test('reading order keeps wide ink and centred labels whole and needs two columns of real text', () => {
  const w = 432,
    h = 592
  const data = new Uint8ClampedArray(w * h * 4).fill(255)
  const image = { data, width: w, height: h } as ImageData
  const bar = (x: number, y: number, end: number) => data.fill(0, (y * w + x) * 4, (y * w + end) * 4)
  const text = []
  for (let i = 0; i < 27; i++) {
    const y = 145 + i * 14
    bar(31, y, 206)
    bar(215, y, 385)
    for (const a of [31, 215]) text.push({ x: a / w, y: y / h, n: 16, height: 8 / h, width: 165 / w })
  }
  bar(25, 90, 390)
  bar(36, 56, 175)
  bar(245, 56, 376)
  bar(208, 566, 214)
  text.push({ x: 208 / w, y: 566 / h, width: 6 / w, height: 0.015, n: 1 })
  const [header, l, r, footer] = regions(image, text)
  assert(header && l && r && footer)
  assert(header.b < l.y && header.b > 90 / h && header.x <= 25 / w && header.r >= 390 / w)
  assert(l.b < footer.y && footer.b > 566 / h && l.r === r.x && l.r < 0.5 && l.y === r.y)
  assert.equal(
    regions(
      image,
      text.filter((i) => i.x < 0.46),
    ).length,
    1,
  )
  // A uniform full-width appendix and a table with a vertical rule
  // cannot be split just because many individual spans are short.
  for (let y = 143; y < 522; y++) bar(205, y, 217)
  assert.equal(regions(image, text).length, 1)
})
test('reversible PDF coordinates keep the correct column and side at every reading scale', () => {
  const bands = [
    { x: 0.07, r: 0.9, y: 0.05, b: 0.25 },
    { x: 0.07, r: 0.495, y: 0.26, b: 0.9 },
    { x: 0.495, r: 0.91, y: 0.26, b: 0.9 },
  ]
  const frame = pageLayout(780, 0.65, [bands, bands])
  assert.equal(frame.tiles.length, 6)
  for (const p of [
    { x: 0.23, y: 0.17 },
    { x: 0.1, y: 0.31 },
    { x: 0.41, y: 0.59 },
    { x: 0.7, y: 0.85 },
    { x: 0.86, y: 0.51 },
  ]) {
    const shown = frame.onScreen(p)
    const back = frame.onPage(shown)
    assert(Math.abs(back.x - p.x) < 0.0001 && Math.abs(back.y - p.y) < 0.0001)
    assert.equal(shown.x >= 390, p.x >= 0.5)
  }
  assert(frame.onScreen({ x: 0.41, y: 0.29 }).y > frame.onScreen({ x: 0.1, y: 0.89 }).y)
})

test('PDF navigation restricts links to passive web URLs and resolvable in-document destinations', async () => {
  const view = {
    width: 500,
    height: 800,
    viewBox: [0, 0, 500, 800],
    convertToViewportPoint: (x: number, y: number) => [x, 800 - y],
  }
  const doc = {
    numPages: 3,
    getPageIndex: async () => 1,
    getDestination: async (id: string) =>
      id === 'figure' ? [{ num: 12, gen: 0 }, { name: 'XYZ' }, 250, 600, null] : null,
    getPage: async () => ({ getViewport: () => view }),
  } as unknown as PDFDocumentProxy
  const columns = {
    ...doc,
    getPage: async () => ({
      getViewport: () => ({ ...view, userUnit: 1 }),
      getTextContent: async () => ({
        items: [
          { str: '(2)', transform: [0, 0, 0, 0, 227, 590], height: 10 },
          { str: 'Lee, 2024', transform: [0, 0, 0, 0, 251, 588], height: 10 },
          { str: 'caption', transform: [0, 0, 0, 0, 235, 372], height: 10 },
        ],
      }),
    }),
  } as unknown as PDFDocumentProxy
  const point = (n: number) => [0, { name: 'XYZ' }, n, 600, null]
  assert.equal((await resolveDestination(columns, point(235), true))?.x, 251 / 500)
  assert.equal((await resolveDestination(columns, point(227), true))?.x, 227 / 500)
  assert.equal((await resolveDestination(columns, point(235)))?.x, 235 / 500)
  assert.deepEqual(await resolveDestination(doc, 'figure'), { page: 2, x: 0.5, y: 0.25 })
  assert.deepEqual(await resolveDestination(doc, [0, { name: 'Fit' }]), { page: 1 })
  for (const bad of ['missing', [3, { name: 'Fit' }], [-1, { name: 'Fit' }], [0, { name: 'Launch' }]])
    assert.equal(await resolveDestination(doc, bad), undefined)
  for (const bad of [
    'file:///doc.pdf',
    'javascript:print()',
    'data:text/plain,x',
    '/internal',
    'https://me@example.org',
    'blob:https://example.org/id',
  ])
    assert.equal(externalLink(bad), undefined)
  assert.equal(externalLink('https://example.org/abs/paper'), 'https://example.org/abs/paper')
})

test('paper coordinates follow the rendered copy, not the dimensions of the last device', () => {
  const paper = translated()
  const saved = savePdfPage(paper, 'monolingual', 7, 100, undefined, { x: 0.75, y: 0.38 })!
  assert.deepEqual(pdfPoint(paper, 'monolingual', saved), { x: 0.75, y: 0.38 })
  assert.deepEqual(pdfPoint(paper, 'bilingual', saved), { x: 0.875, y: 0.38 })
  const back = savePdfPage(paper, 'bilingual', 7, 120, saved, { x: 0.125, y: 0.45 })!
  assert.deepEqual(pdfPoint(paper, 'monolingual', back), { x: 0.25, y: 0.45 })
  assert.equal(pdfPoint(translated(80), 'monolingual', back), undefined)
  assert.equal(pdfPoint({ ...paper, pages: { first: 3, last: 10 } }, 'monolingual', back), undefined)
  assert.equal(pdfPoint({ ...paper, source_sha256: '1'.repeat(64) }, 'bilingual', back), undefined)
  assert.deepEqual(checkedPdfPosition(back, Number.isSafeInteger), back)
  assert.equal(pdfPoint(paper, 'bilingual', savePdfPage(paper, 'bilingual', 8, 150, back)), undefined)
  assert.equal(pdfPoint(paper, 'bilingual', savePdfPage(paper, 'bilingual', 7, 150, back)), undefined)
  for (const x of [NaN, Infinity, -1, 1.1, null, '0.6']) {
    assert.throws(() =>
      checkedPdfPosition(
        { ...back, copy: { ...back.copy, point: { x, y: 0.2 } } },
        Number.isSafeInteger,
      ),
    )
  }
})

test('wide prose wraps only between verified glyphs and never through a citation or a continuous stroke', () => {
  const width = 600,
    height = 800,
    data = new Uint8ClampedArray(width * height * 4).fill(255)
  const whole = { x: 0.1, y: 0.08, r: 0.9, b: 0.95 }
  const ops = { setFont: 1, moveText: 2, setTextMatrix: 3, showText: 4 }
  const list = { fnArray: [1], argsArray: [['font', 10]] as unknown[][] }
  const runs = Array.from({ length: 7 }, (_, i) => {
    const y = 180 + i * 17,
      str = String.fromCharCode(0x4e00 + i) + '科研文本'.repeat(9) + '附录'
    for (let k = 0; k < str.length; k++)
      for (let t = y - 8; t < y; t++) {
        const a = 4 * (t * width + 100 + k * 10)
        data.fill(0, a, a + 8 * 4)
      }
    list.fnArray.push(3, 4)
    list.argsArray.push(
      [[1, 0, 0, 1, 100, height - y]],
      [[...str].map((unicode) => ({ width: 1000, unicode }))],
    )
    const item = {
      str,
      dir: 'ltr',
      fontName: 'font',
      height: 10,
      width: str.length * 10,
      transform: [10, 0, 0, 10, 100, height - y],
      hasEOL: true,
    }
    return { item, x: 100 / width, r: (100 + item.width) / width, em: 10 / height, y: y / height }
  })
  const image = { data, width, height } as ImageData
  const at = glyphs(list, ops)
  const cut = reflow(image, whole, runs, at, [])
  assert(cut)
  assert.equal(cut.divs.length, runs.length)
  const first = cut.divs[0]!,
    item = first.item
  const content = { items: [item], styles: {}, lang: null }
  const split = divide(content, new Map([[item, { at: first.offset, width: first.offset * 10 }]]))
  assert.equal(split.items.length, 2)
  assert.equal(split.items.map((i) => ('str' in i ? i.str : '')).join(''), item.str)
  assert.deepEqual(item.transform, [10, 0, 0, 10, 100, 620])
  const frame = pageLayout(390, 4 / 3, [cut.areas])
  assert(frame.tiles[1]!.top > frame.tiles[0]!.top)
  assert.equal(frame.tileAt({ x: 0.62, y: 0.22 }), frame.tiles[1])
  assert.equal(reflow(image, whole, runs, at, [{ x: 0.33, r: 0.72, y: 0, b: 1 }]), undefined)
  assert.equal(reflow(image, whole, runs, glyphs({ fnArray: [], argsArray: [] }, ops), []), undefined)
  // A form can uniformly scale a table. A font factor independent
  // of the measured line must account for its whole printed width.
  const firstRow = runs[0]!
  const scaled = {
    ...firstRow,
    r: firstRow.x + 0.8 * (firstRow.r - firstRow.x),
    item: { ...firstRow.item, width: firstRow.item.width * 0.8, transform: [8, 0, 0, 8, 100, 600] },
  }
  const atScale = [...at(scaled)]
  assert.equal(atScale.length, [...at(firstRow)].length)
  assert(Math.abs((atScale[0]!.x - firstRow.x) / ([...at(firstRow)][0]!.x - firstRow.x) - 0.8) < 0.0001)
  assert.equal([...at({ ...scaled, item: { ...scaled.item, width: scaled.item.width + 1 } })].length, 0)
  // Repeated cells are safe only when the relative advances agree,
  // even if the final width is the same.
  const copies = {
    fnArray: [...list.fnArray, 3, 4],
    argsArray: [...list.argsArray, [[1, 0, 0, 1, 40, 400]], list.argsArray[2]!],
  }
  assert.equal([...glyphs(copies, ops)(runs[0]!)].length, [...at(runs[0]!)].length)
  const repeated = [...item.str].map((unicode, k) => ({
    unicode,
    width: k === 0 ? 900 : k === 1 ? 1100 : 1000,
  }))
  copies.argsArray[copies.argsArray.length - 1] = [repeated]
  assert.equal([...glyphs(copies, ops)(runs[0]!)].length, 0)
  // A real vertical imprint must stay selectable without fastening
  // unrelated rows of text into a single band.
  for (let y = 134; y < 295; y++) {
    const pos = 4 * (y * width + 18)
    data.fill(0, pos, pos + 4 * 10)
  }
  const stamp = { x: 0.03, r: 0.05, y: 134 / height, b: 295 / height }
  const printed = { ...whole, x: 0.02 }
  const note = sideNote(image, runs, [], stamp)!
  assert(note)
  const adapted = reflow(image, { ...printed, x: note.r }, runs, at, [])!
  assert(adapted)
  const frameWithNote = pageLayout(390, 4 / 3, [[...adapted.areas, note]])
  const p = { x: 0.036, y: 0.26 }
  const where = frameWithNote.onScreen(p)
  assert(where.x > 0 && where.x < 14)
  assert(Math.abs(frameWithNote.onPage(where).y - p.y) < 0.001)
  assert.equal(adapted.divs.length, runs.length)
  assert.equal(sideNote(image, runs, [stamp], stamp), undefined)
  // An overlaid line is ink even if both text objects have valid advances.
  for (const r of runs) {
    const position = 4 * ((Math.round(r.y * height) - 3) * width + 100)
    data.fill(0, position, position + 4 * item.width)
  }
  assert.equal(reflow(image, whole, runs, at, []), undefined)
})

test('an artifact grant carries just its matching bookmark and respects an offline advance', () => {
  const full = translated()
  const range = { ...full, pages: { first: 4, last: 8 } }
  const other = { ...full, source_sha256: 'b'.repeat(64) }
  const base = savePdfPage(full, 'monolingual', 5, 1000)!
  const unrelated = savePdfPage(other, 'monolingual', 13, 1080, base)!
  const remote = readingPlace(range, unrelated)!
  assert.deepEqual(remote, base)
  assert(!('others' in remote))
  assert.equal(readingPlace({ ...full, pages: { first: 8, last: 9 } }, unrelated), undefined)
  const changed = savePdfPage(full, 'monolingual', 9, 1100, base)!
  assert.equal(pdfStart(full, mergePdfPositions(changed, remote)), 9)
  const clipped = savePdfPage(range, 'monolingual', 3, 1020, unrelated)!
  assert.equal(readingPlace(range, clipped)?.page, 6)
  assert.equal(readingPlace(full, clipped)?.page, 5)
})

test('multiple prose columns stay aligned under their shared header and zoom on the tapped cell', () => {
  const width = 600,
    height = 800
  const data = new Uint8ClampedArray(width * height * 4).fill(255)
  const at = (x: number, r: number, y: number) => data.fill(0, 4 * (y * width + x), 4 * (y * width + r))
  const run = (str: string, x: number, right: number, y: number) => {
    for (let k = y - 8; k < y; k++) at(x, right, k)
    const item = {
      str,
      dir: 'ltr',
      fontName: 'Serif',
      height: 10,
      width: right - x,
      transform: [10, 0, 0, 10, x, height - y],
      hasEOL: true,
    }
    return { item, x: x / width, r: right / width, em: 10 / height, y: y / height }
  }
  for (const y of [110, 133, 215]) at(60, 540, y)
  const runs = [run('分类', 65, 82, 124), run('记录', 165, 194, 124), run('说明', 350, 384, 124)]
  for (const y of [149, 165, 181, 197]) {
    runs.push(
      run('样本', 65, 90, y),
      run('这是完整的观测记录', 165, 334, y),
      run('这一列是样本的说明', 350, 528, y),
    )
  }
  const grid = reflow(
    { width, height, data } as ImageData,
    { x: 0.09, r: 0.91, y: 0, b: 1 },
    runs,
    function* () {},
    [],
  )!
  assert(grid)
  assert.equal(grid.areas.length, 1)
  assert.equal(grid.divs.length, 0)
  for (const spread of [false, true]) {
    const layout = pageLayout(
      spread ? 780 : 390,
      spread ? 2 / 3 : 4 / 3,
      spread ? [grid.areas, grid.areas] : [grid.areas],
    )
    const point = { x: spread ? 0.65 : 0.3, y: 0.2 }
    const cell = layout.columnAt(point)!
    assert(cell)
    assert(Math.abs(cell.width - 185 / 600 / (spread ? 2 : 1)) < 1e-5)
    assert(Math.abs(cell.center - (spread ? 0.71458 : 0.42916)) < 0.001)
    assert.equal(layout.columnAt({ ...point, y: 0.5 }), undefined)
  }
})

test('two printed captions can identify independent plates but never cross spanning ink', () => {
  const w = 432,
    h = 592
  const data = new Uint8ClampedArray(w * h * 4).fill(255)
  const image = { data, width: w, height: h } as ImageData
  const bar = (x: number, y: number, end: number) => data.fill(0, (y * w + x) * 4, (y * w + end) * 4)
  for (let i = 80; i < 460; i++) {
    bar(34, i, 196)
    bar(225, i, 383)
  }
  bar(35, 478, 164)
  bar(225, 478, 375)
  const labels = (a: string, b: string) =>
    [a, b].map((str, i) => ({
      x: i ? 0.52 : 0.08,
      y: 478 / h,
      n: str.length,
      height: 0.01,
      width: 0.07,
      item: { str },
    }))
  for (const [a, b] of [
    ['Figure 4.', 'Figure 5.'],
    ['图 4.', '图 5：'],
  ] as const) {
    const parts = regions(image, labels(a, b))
    assert.equal(parts.length, 2)
    assert.equal(parts[0]!.r, parts[1]!.x)
  }
  assert.equal(regions(image, labels('Model 4.', 'Model 5.')).length, 1)
  assert.equal(regions(image, labels('Figure 4.', 'Figure 4.')).length, 1)
  for (let y = 80; y < 460; y++) bar(190, y, 232)
  assert.equal(regions(image, labels('图 4.', '图 5.')).length, 1)
})

test('a ruled glossary needs one label and one definition per row, plus an uninterrupted gutter', () => {
  const width = 1000,
    height = 1200,
    data = new Uint8ClampedArray(width * height * 4).fill(255)
  const image = { data, width, height } as ImageData
  const area = { x: 0.08, y: 0.1, r: 0.92, b: 0.6 }
  const ink = (l: number, t: number, r: number, b: number, shade = 0) => {
    for (let y = t; y < b; y++) data.fill(shade, (y * width + l) * 4, (y * width + r) * 4)
  }
  const line = (x: number, r: number, y: number, str: string) => {
    ink(x, y - 11, r, y)
    return {
      x: x / width,
      r: r / width,
      em: 12 / height,
      y: y / height,
      item: {
        str,
        dir: 'ltr',
        fontName: 'font',
        height: 12,
        width: r - x,
        transform: [12, 0, 0, 12, x, height - y],
        hasEOL: true,
      },
    }
  }
  const rows = ['标题', '图注', '定义', '结论', '索引'].flatMap((key, i) => {
    const y = 180 + i * 30
    ink(100, y + 9, 840, y + 10)
    return [line(104, 158, y, key), line(240, 575, y, '这是这一行对应的说明文字')]
  })
  ink(215, 169, 216, 310)
  const cuts = glyphs(
    { fnArray: [], argsArray: [] },
    { setFont: 1, moveText: 2, setTextMatrix: 3, showText: 4 },
  )
  const read = () => reflow(image, area, rows, cuts, [])
  const parts = read()
  assert(parts)
  const placed = pageLayout(390, 1.2, [parts.areas])
  for (let i = 0; i < rows.length; i += 2) {
    const y = rows[i]!.y - 0.005
    assert(placed.onScreen({ x: 0.12, y }).y < placed.onScreen({ x: 0.27, y }).y)
  }
  assert.equal(reflow(image, area, rows, cuts, [{ x: 0.18, r: 0.38, y: 0.15, b: 0.21 }]), undefined)
  // A pale edge from resizing the translation half of a spread
  // doesn't turn two cells into one. Actual strokes still do.
  ink(121, 180, 122, 189, 245)
  assert(read())
  ink(121, 180, 122, 189)
  assert.equal(read(), undefined)
  ink(121, 180, 122, 189, 255)
  const end = rows[3]!.r
  rows[3]!.r = 0.72
  assert.equal(read(), undefined)
  // A continuous wide definition without a verifiable word gap.
  ink(575, 199, 720, 210)
  assert.equal(read(), undefined)
  ink(575, 199, 720, 210, 255)
  rows[3]!.r = end
  const original = rows[3]!.item.str
  rows[3]!.item.str = '1.28 ± 0.04'
  assert.equal(read(), undefined)
  rows[3]!.item.str = original
  ink(215, 169, 221, 310)
  assert.equal(read(), undefined)
})

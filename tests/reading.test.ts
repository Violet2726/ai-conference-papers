import test from 'node:test'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { initial, features } from '../server/policy.ts'
import { availablePdfs, editionOf } from '../src/translation/matching.ts'
import {
  checkedPdfPosition,
  lastCopy,
  savePdfPage,
  pdfStart,
  mergePdfPositions,
} from '../src/library/pdf-position.ts'
import { reconcile } from '../src/library/merge.ts'
import { externalLink, resolveDestination, readingArea } from '../src/translation/navigation.ts'
import type { PDFDocumentProxy } from 'pdfjs-dist'
import type { Task } from '../src/translation/contract.ts'

const id = 'icml-2024-35052'
const digest = '5'.repeat(64)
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

test('a page revision never displaces the full copy, even across concurrent offline edits', () => {
  const full = translated()
  const excerpt = { ...full, pages: { first: 5, last: 9 } }
  const fix = { ...excerpt, pages: { first: 3, last: 3 }, repair_from: full.id }
  const other = { ...full, source_sha256: 'b'.repeat(64) }
  const progress = savePdfPage(full, 'monolingual', 7, 500)!
  assert.equal(pdfStart(excerpt, progress), 3)
  assert.equal(savePdfPage(fix, 'monolingual', 1, 600, progress), progress)
  const phone = savePdfPage(excerpt, 'monolingual', 5, 601, progress)!
  const pc = savePdfPage(other, 'monolingual', 13, 602, progress)!
  const record = { opened: 1, pdfPosition: progress }
  const sync = reconcile(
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

test('a mobile column crop requires body lines on both sides, not a gutter-spanning appendix or chart', () => {
  const text = (lines: number[][]) =>
    ({
      items: lines.flatMap(([x, width]) =>
        Array.from({ length: 8 }, (_, i) => ({
          str: 'section text',
          width,
          dir: 'ltr',
          transform: [1, 0, 0, 1, x, 130 + 28 * i],
        })),
      ),
    }) as Parameters<typeof readingArea>[0]
  const viewport = {
    width: 600,
    height: 760,
    userUnit: 1,
    rotation: 0,
    convertToViewportPoint: (x: number, y: number) => [x, y],
  }
  const cols = [
    [55, 221],
    [315, 224],
  ]
  assert.deepEqual(readingArea(text(cols), viewport, false), { columns: true, scale: 1 })
  assert(!readingArea(text([[50, 502]]), viewport, false).columns)
  assert(!readingArea(text([...cols, [124, 399]]), viewport, false).columns)
  assert.deepEqual(
    readingArea(
      text([
        [70, 17],
        [320, 19],
      ]),
      viewport,
      false,
    ),
    { columns: false, scale: 1 },
  )
  const spread = { ...viewport, width: 1200 }
  assert(readingArea(text([...cols, [655, 220], [915, 221]]), spread, true).columns)
  assert(!readingArea(text([...cols, [650, 504]]), spread, true).columns)
  assert.deepEqual(readingArea(text(cols), { ...viewport, rotation: 90 }, false), {
    columns: false,
    scale: 1,
  })
  const single = readingArea(text([[104, 392]]), viewport, false)
  assert(!single.columns && single.scale > 1.4 && single.scale < 1.5)
  // A short item such as an equation number outside the regular text
  // blocks must stay visible, even on the opposite side of a spread.
  const wide = text([
    [104, 392],
    [704, 392],
    [574, 10],
  ])
  assert.equal(readingArea(wide, spread, true).scale, 1)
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

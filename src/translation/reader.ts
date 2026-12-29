import { shallowRef } from 'vue'
import { recordVisits } from '../ui/preferences.ts'
import { change } from '../library/database.ts'
import { items, visit, type Entry } from '../library/library.ts'
import { pdfStart, pdfPoint, savePdfPage, type PdfPoint } from '../library/pdf-position.ts'
import type { Card } from '../data/types.ts'
import { info } from '../workspace.ts'
import type { Task } from './contract.ts'
import { outputName } from './status.ts'

export type DocumentView = {
  file: Blob
  kind: 'monolingual' | 'bilingual'
  task: Task
  start: number
  point?: PdfPoint | undefined
  name: string
  trigger: EventTarget | null
  card?: Card | undefined
}
// Start only the public reader code on an explicit read action. Download,
// ownership and integrity checks for the document stay on their own path.
export const readerPanel = () => import('./PdfReader.vue')
export function prepareReader() {
  void Promise.all([readerPanel(), import('pdfjs-dist')]).catch(() => {
    // The reader retries interrupted imports when the verified file is ready.
  })
}
export const documentView = shallowRef<DocumentView>()
function paper(task: Task) {
  return task.source.paper_id ?? task.source.reader_paper_id
}
export function openDocument(
  file: Blob,
  task: Task,
  kind: DocumentView['kind'],
  page?: number,
  card?: Card,
  trigger: EventTarget | null = document.activeElement,
) {
  const id = paper(task)
  const entry = id && recordVisits.value === 'enabled' ? items.get(id) : undefined
  const related = id && card?.id === id && task.source_match !== 'unconfirmed' ? card : undefined
  if (related && info.value) void visit(related, info.value.snapshot)
  documentView.value = {
    file,
    kind,
    task,
    start: page ?? pdfStart(task, entry?.pdfPosition),
    point: page === undefined ? pdfPoint(task, kind, entry?.pdfPosition) : undefined,
    name: outputName(task, undefined, kind),
    trigger,
    card: related,
  }
}
export function recordPage(task: Task, kind: DocumentView['kind'], index: number, point?: PdfPoint) {
  const id = paper(task)
  if (!id || recordVisits.value !== 'enabled') return
  const at = Date.now()
  void change<Entry>('papers', id, (row) => {
    if (!row?.opened || recordVisits.value !== 'enabled') return row
    const pdfPosition = savePdfPage(task, kind, index, at, row.pdfPosition, point)
    return !pdfPosition || pdfPosition === row.pdfPosition
      ? row
      : { ...row, pdfPosition, opened: Math.max(row.opened, at) }
  }).catch(() => {
    /* A readable, verified PDF remains available for download. */
  })
}

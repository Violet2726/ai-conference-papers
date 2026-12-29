import { shallowRef } from 'vue'
import { recordVisits } from '../ui/preferences.ts'
import { change } from '../library/database.ts'
import { items, visit, type Entry } from '../library/library.ts'
import { pdfStart, savePdfPage } from '../library/pdf-position.ts'
import type { Card } from '../data/types.ts'
import { info } from '../workspace.ts'
import type { Task } from './contract.ts'
import { outputName } from './status.ts'

export type DocumentView = {
  file: Blob
  kind: 'monolingual' | 'bilingual'
  task: Task
  start: number
  name: string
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
) {
  const id = paper(task)
  const entry = id && recordVisits.value === 'enabled' ? items.get(id) : undefined
  if (id && card?.id === id && info.value && !entry?.opened) void visit(card, info.value.snapshot)
  documentView.value = {
    file,
    kind,
    task,
    start: page ?? pdfStart(task, entry?.pdfPosition),
    name: outputName(task, undefined, kind),
  }
}
export function recordPage(task: Task, index: number) {
  const id = paper(task)
  if (!id || recordVisits.value !== 'enabled') return
  const at = Date.now()
  void change<Entry>('papers', id, (row) => {
    if (!row?.opened || recordVisits.value !== 'enabled') return row
    const pdfPosition = savePdfPage(task, index, at, row.pdfPosition)
    return !pdfPosition || pdfPosition === row.pdfPosition ? row : { ...row, pdfPosition }
  }).catch(() => {
    /* A readable, verified PDF remains available for download. */
  })
}

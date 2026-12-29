import { shallowRef } from 'vue'
import { recordVisits } from '../ui/preferences.ts'
import { change } from '../library/database.ts'
import { items, type Entry } from '../library/library.ts'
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
function offset(task: Task) {
  return task.pages && task.pages !== 'all' ? task.pages.first - 1 : 0
}

// Store original page numbers. A page selected from a full PDF can be
// restored in a shorter translation of the exact same source and vice versa.
export function openDocument(file: Blob, task: Task, kind: DocumentView['kind'], page?: number) {
  const id = paper(task)
  const last = id && recordVisits.value === 'enabled' ? items.get(id)?.pdfPosition : undefined
  const restored = last?.sha256 === task.source_sha256 ? last.page - offset(task) : 1
  documentView.value = {
    file,
    kind,
    task,
    start: page ?? Math.max(restored, 1),
    name: outputName(task, undefined, kind),
  }
}
export function recordPage(task: Task, index: number) {
  const id = paper(task)
  if (!id || recordVisits.value !== 'enabled') return
  const page = index + offset(task),
    sha256 = task.source_sha256,
    at = Date.now()
  void change<Entry>('papers', id, (row) => {
    if (
      !row?.opened ||
      recordVisits.value !== 'enabled' ||
      (row.pdfPosition?.at ?? 0) > at ||
      (row.pdfPosition?.sha256 === sha256 && row.pdfPosition.page === page)
    )
      return row
    return { ...row, pdfPosition: { page, sha256, at } }
  }).catch(() => {
    /* A readable, verified PDF remains available for download. */
  })
}

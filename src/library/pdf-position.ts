import { isTaskId, type Task, type Output } from '../translation/contract.ts'
import { readablePdf } from '../translation/matching.ts'
import { fail, isObject, isPin } from '../data/types.ts'

// The latest location is directly readable. Other source copies and
// excerpts are independent bookmarks in the same paper record.
type Format = Exclude<Output, 'text'>
type Place = {
  sha256: string
  page: number
  at: number
  first?: number
  last?: number
  copy?: { id: string; kind: Format }
}
export type PdfPosition = Place & { others?: Place[] }
type Selection = Pick<Task, 'source_sha256' | 'pages' | 'source_pages' | 'repair_from'>
function key(p: Pick<Place, 'sha256' | 'first' | 'last'>) {
  return p.first ? p.sha256 + '/' + p.first + '-' + p.last : p.sha256
}
function scope(task: Selection) {
  const { pages, source_sha256: sha256 } = task
  return pages &&
    pages !== 'all' &&
    (task.repair_from || pages.first !== 1 || pages.last !== task.source_pages)
    ? { sha256, first: pages.first, last: pages.last }
    : { sha256 }
}
function places(p?: PdfPosition): Place[] {
  if (!p) return []
  const { others = [], ...head } = p
  return [head, ...others]
}
function latest(rows: Place[]): PdfPosition {
  const [head, ...others] = rows
  return others.length ? { ...head!, others } : head!
}
export function mergePdfPositions(left: PdfPosition | undefined, right: PdfPosition) {
  const byRange = new Map<string, Place>()
  for (const p of [...places(left), ...places(right)]) {
    const previous = byRange.get(key(p))
    if (!previous || p.at > previous.at) byRange.set(key(p), p)
  }
  return latest([...byRange.values()].sort((a, b) => b.at - a.at))
}
export function pdfStart(task: Selection, position?: PdfPosition) {
  const target = scope(task)
  const saved = places(position)
  const found =
    saved.find((p) => key(p) === key(target)) ?? saved.find((p) => key(p) === task.source_sha256)
  if (
    !found ||
    found.page < (target.first ?? 1) ||
    found.page > (target.last ?? task.source_pages ?? Infinity)
  )
    return 1
  return found.page - (target.first ?? 1) + 1
}
// Positions can be shared by two formats of the same pages. A shortcut
// must reopen the exact file, never a newer translation of those pages.
export function lastCopy(jobs: Task[], paper: string, position?: PdfPosition) {
  const copy = position?.copy
  if (!position || !copy) return
  const task = jobs.find((j) => j.id === copy.id)
  if (
    !task ||
    !readablePdf(task) ||
    !task.available_outputs.includes(copy.kind) ||
    (task.source.paper_id ?? task.source.reader_paper_id) !== paper ||
    task.source_match === 'unconfirmed' ||
    key(scope(task)) !== key(position) ||
    position.page > (task.source_pages ?? Infinity)
  )
    return
  return { task, kind: copy.kind, page: position.page }
}
export function savePdfPage(
  task: Selection & Pick<Task, 'id'>,
  kind: Format,
  index: number,
  at: number,
  position?: PdfPosition,
) {
  const target = scope(task)
  if (target.first === target.last && target.first !== undefined) return position
  const page = index + (target.first ?? 1) - 1
  if (!Number.isSafeInteger(index) || index < 1 || page > (target.last ?? task.source_pages ?? Infinity))
    return position
  const prior = places(position).find((p) => key(p) === key(target))
  if (prior && prior.at >= at) return position
  if (
    position &&
    key(position) === key(target) &&
    position.page === page &&
    position.copy?.id === task.id &&
    position.copy.kind === kind
  )
    return position
  return mergePdfPositions(position, { ...target, page, at, copy: { id: task.id, kind } })
}

export function checkedPdfPosition(data: unknown, goodTime: (v: unknown) => boolean) {
  if (!isObject(data) || (data.others !== undefined && !Array.isArray(data.others)))
    fail('INVALID_BACKUP')
  const rows: Place[] = []
  const seen = new Set<string>()
  const positive = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v) && v > 0
  for (const item of [data, ...(data.others ?? [])]) {
    if (
      !isObject(item) ||
      !isPin(item.sha256) ||
      !positive(item.page) ||
      typeof item.at !== 'number' ||
      !goodTime(item.at)
    )
      fail('INVALID_BACKUP')
    const p: Place = { sha256: item.sha256, page: item.page, at: item.at }
    if (item.first !== undefined || item.last !== undefined) {
      if (!positive(item.first) || !positive(item.last) || item.first > p.page || item.last < p.page)
        fail('INVALID_BACKUP')
      p.first = item.first
      p.last = item.last
    }
    if (item.copy !== undefined) {
      const copy = item.copy
      if (
        !isObject(copy) ||
        !isTaskId(copy.id) ||
        (copy.kind !== 'monolingual' && copy.kind !== 'bilingual')
      )
        fail('INVALID_BACKUP')
      p.copy = { id: copy.id, kind: copy.kind }
    }
    if (seen.has(key(p))) fail('INVALID_BACKUP')
    seen.add(key(p))
    rows.push(p)
  }
  return latest(rows)
}

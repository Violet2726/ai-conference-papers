import { isTaskId, paperOf, type Task, type Output, type Upload } from './translation.ts'
import { readablePdf, hasOriginal } from './editions.ts'
import { fail, isObject, isPin } from './catalog.ts'

// The latest location is directly readable. Other source copies and
// excerpts are independent bookmarks in the same paper record.
type Format = Exclude<Output, 'text'>
export type PdfKind = Format | 'original'
export type PdfPoint = { x: number; y: number }
type Place = {
  sha256: string
  page: number
  at: number
  first?: number
  last?: number
  copy?: { id: string; kind: Format; point?: PdfPoint }
}
export type PdfPosition = Place & { others?: Place[] }
type Selection = Pick<Task, 'source_sha256' | 'pages' | 'source_pages' | 'repair_from'>
function key(p: Pick<Place, 'sha256' | 'first' | 'last'>) {
  return p.first ? p.sha256 + '/' + p.first + '-' + p.last : p.sha256
}
export function pdfScope(task: Selection, kind?: PdfKind) {
  const { pages, source_sha256: sha256 } = task
  return kind !== 'original' &&
    pages &&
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
// Match the native reader and shared conflict resolver when two visits
// to different scopes have the same timestamp.
function newestFirst(a: Place, b: Place) {
  if (a.at !== b.at) return b.at - a.at
  const left = key(a)
  const right = key(b)
  return left === right ? 0 : left < right ? 1 : -1
}
export function mergePdfPositions(left: PdfPosition | undefined, right: PdfPosition) {
  const byRange = new Map<string, Place>()
  for (const p of [...places(left), ...places(right)]) {
    const previous = byRange.get(key(p))
    if (!previous || p.at > previous.at) byRange.set(key(p), p)
  }
  return latest([...byRange.values()].sort(newestFirst))
}
// One scoped location is sufficient to open this file. Never include a
// paper's other sources or its notes in the artifact response.
export function readingPlace(task: Selection, position?: PdfPosition, kind?: PdfKind) {
  const target = pdfScope(task, kind)
  const saved = places(position)
  const found =
    saved.find((p) => key(p) === key(target)) ?? saved.find((p) => key(p) === task.source_sha256)
  if (
    found &&
    found.page >= (target.first ?? 1) &&
    found.page <= (target.last ?? task.source_pages ?? Infinity)
  )
    return found
}
export function pdfStart(task: Selection, position?: PdfPosition, kind?: PdfKind) {
  const found = readingPlace(task, position, kind)
  return found ? found.page - (pdfScope(task, kind).first ?? 1) + 1 : 1
}
// Page numbers apply across editions of the same source. Coordinates are
// meaningful only inside the specific rendering that produced them.
export function pdfPoint(task: Selection & Pick<Task, 'id'>, kind: PdfKind, position?: PdfPosition) {
  if (kind === 'original') return
  const copy = places(position).find((p) => key(p) === key(pdfScope(task)))?.copy
  if (!copy?.point || copy.id !== task.id) return
  if (copy.kind === kind) return copy.point
  return mirrorPoint(copy.point, copy.kind === 'bilingual')
}

export function mirrorPoint(p: PdfPoint, fromSpread: boolean): PdfPoint {
  return { x: fromSpread ? p.x * 2 - (p.x >= 0.5 ? 1 : 0) : 0.5 + p.x / 2, y: p.y }
}
// A more recent visit on the phone can refer to a local original or
// an expired artifact. Each shortcut still needs its own recorded visit.
export function lastCopy(jobs: Task[], paper: string, position?: PdfPosition, uploads: Upload[] = []) {
  if (!position || !jobs.length) return
  for (const place of places(position).sort(newestFirst)) {
    const { copy, page } = place
    if (!copy) {
      // An original belongs to source bytes, not to a translation task.
      // A grant can come from another confirmed job for the same file.
      if (!place.first) {
        const task = jobs.find(
          (j) =>
            j.source_sha256 === place.sha256 &&
            paperOf(j) === paper &&
            page <= (j.source_pages ?? 0) &&
            hasOriginal(j, uploads),
        )
        if (task) return { task, kind: 'original' as const, page }
      }
      continue
    }
    const task = jobs.find((j) => j.id === copy.id)
    if (
      task &&
      readablePdf(task) &&
      task.available_outputs.includes(copy.kind) &&
      paperOf(task) === paper &&
      key(pdfScope(task)) === key(place) &&
      page <= (task.source_pages ?? Infinity)
    )
      return { task, kind: copy.kind, page }
  }
}
export function savePdfPage(
  task: Selection & Pick<Task, 'id'>,
  kind: PdfKind,
  index: number,
  at: number,
  position?: PdfPosition,
  point?: PdfPoint,
) {
  const target = pdfScope(task, kind)
  const page = index + (target.first ?? 1) - 1
  if (!Number.isSafeInteger(index) || index < 1 || page > (target.last ?? task.source_pages ?? Infinity))
    return position
  const prior = places(position).find((p) => key(p) === key(target))
  if (prior && prior.at >= at) return position
  // Just previewing a one-page correction has no page progress. Scrolling
  // into it or choosing the facing source is a meaningful position.
  if (target.first !== undefined && target.first === target.last && !point && !prior?.copy?.point)
    return position
  if (
    position &&
    key(position) === key(target) &&
    position.page === page &&
    (kind === 'original'
      ? !position.copy
      : position.copy?.id === task.id &&
        position.copy.kind === kind &&
        position.copy.point?.x === point?.x &&
        position.copy.point?.y === point?.y)
  )
    return position
  return mergePdfPositions(position, {
    ...target,
    page,
    at,
    ...(kind === 'original' ? {} : { copy: { id: task.id, kind, ...(point ? { point } : {}) } }),
  })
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
      if (copy.point !== undefined) {
        const v = copy.point
        const unit = (x: unknown): x is number => typeof x === 'number' && x >= 0 && x <= 1
        if (!isObject(v) || !unit(v.x) || !unit(v.y)) fail('INVALID_BACKUP')
        p.copy.point = { x: v.x, y: v.y }
      }
    }
    if (seen.has(key(p))) fail('INVALID_BACKUP')
    seen.add(key(p))
    rows.push(p)
  }
  return latest(rows)
}

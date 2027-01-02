import { paperOf, type Task, type Output, type Range, type Reason, type Upload } from './translation.ts'

// reviewSignals accepts either side of the verified, contiguous page map.
// Keep the original receipt intact. Both the reader and the report need
// source numbers for labels and edition numbers for navigation.
export function locatedReasons(quality: Task['quality']): Reason[] {
  if (!quality) return []
  const map = quality.page_mapping
  return quality.reasons.map((reason) => {
    if (reason.output_pages?.length && !reason.source_pages?.length)
      return { ...reason, source_pages: reason.output_pages.map((n) => map[n - 1]!.source_page) }
    if (reason.source_pages?.length && !reason.output_pages?.length)
      return {
        ...reason,
        output_pages: reason.source_pages.map((n) => map[n - map[0]!.source_page]!.output_page),
      }
    return reason
  })
}

export function editionOf(item: Task) {
  if (item.source_version) return item.source_version
  if (item.preprint_id || item.source.arxiv_id) return 'preprint'
  if (item.source_origin === 'openreview.net') return 'review'
  if (item.source.type === 'upload') return item.source_origin ? 'linked' : 'uploaded'
  // A pinned catalog locator is not evidence of a particular publisher's file.
  return 'catalog'
}
export function fullText(job: Task) {
  const p = job.pages
  return p === 'all' || (!!p && p.first === 1 && p.last === job.source_pages)
}
function order(job: Task) {
  // A preprint is an explicit alternative, including when an author-supplied
  // copy was uploaded after the publisher refused the cloud download.
  const origin = { proceedings: 0, catalog: 1, review: 2, linked: 3, uploaded: 3, preprint: 4 }[
    editionOf(job)
  ]
  return [Number(!!job.repair_from), Number(!fullText(job)), origin]
}
export function readablePdf(j: Task, now = Date.now()) {
  return (
    j.kind === 'pdf' &&
    j.status === 'succeeded' &&
    j.artifact_state === 'available' &&
    (!j.expires_at || Date.parse(j.expires_at) > now) &&
    j.available_outputs.some((k) => k === 'bilingual' || k === 'monolingual')
  )
}
// The publisher file shares its job's lifetime. An uploaded source
// has its own receipt and may have been removed independently.
export function hasOriginal(job: Task, uploads: Upload[], now = Date.now()) {
  if (!readablePdf(job, now) || job.source_sha256 === '0'.repeat(64)) return false
  if (job.source.type === 'paper') return true
  return (
    job.source.type === 'upload' &&
    uploads.some(
      (u) =>
        u.upload_id === job.source.upload_id &&
        u.sha256 === job.source_sha256 &&
        (!job.source_pages || u.pages === job.source_pages) &&
        (!u.expires_at || Date.parse(u.expires_at) > now),
    )
  )
}
export function pdfKinds(job: Task, uploads: Upload[]) {
  return (['monolingual', 'bilingual', 'original'] as const).filter((k) =>
    k === 'original' ? hasOriginal(job, uploads) : job.available_outputs.includes(k),
  )
}
export function availablePdfs(jobs: Task[], paper: string, now = Date.now()) {
  return jobs
    .filter((j) => paperOf(j) === paper && readablePdf(j, now))
    .sort((a, b) => {
      const x = order(a),
        y = order(b)
      return (
        x[0]! - y[0]! ||
        x[1]! - y[1]! ||
        x[2]! - y[2]! ||
        Date.parse(b.created_at) - Date.parse(a.created_at) ||
        a.id.localeCompare(b.id)
      )
    })
}

export type Selection = {
  kind: Task['kind']
  paper: string | undefined
  snapshot: string
  model: string
  provider: string
  version: number
  engine: string | undefined
  outputs: Output[]
  pages: Range | null
  source: 'paper' | 'text' | 'upload'
  summaryHash: string | undefined
  upload: Upload | undefined
}

// The catalog pins a locator, not the bytes at that URL. For it we only
// offer the last verified copy from that snapshot, with its digest visible.
// The user can always request a fresh fetch.
export function existingResult(jobs: Task[], q: Selection, now = Date.now()) {
  if (!q.engine || !q.outputs.length || (q.source !== 'upload' && !q.paper)) return
  const digest =
    q.source === 'upload'
      ? q.upload?.sha256
      : q.source === 'text'
        ? q.summaryHash
        : jobs.find(
            (j) =>
              j.kind === 'pdf' &&
              j.source.type === 'paper' &&
              paperOf(j) === q.paper &&
              j.source.snapshot === q.snapshot &&
              j.source_pages &&
              j.source_sha256 !== '0'.repeat(64),
          )?.source_sha256
  if (!digest || digest === '0'.repeat(64)) return
  return jobs.find((j) => {
    if (
      j.kind !== q.kind ||
      j.status !== 'succeeded' ||
      j.artifact_state !== 'available' ||
      (j.expires_at && Date.parse(j.expires_at) <= now) ||
      j.engine !== q.engine ||
      j.temporary_key ||
      j.model !== q.model ||
      j.provider_id !== q.provider ||
      j.profile_version !== q.version ||
      j.target_language !== 'zh-CN' ||
      j.source.type !== q.source ||
      j.source_sha256 !== digest ||
      !q.outputs.every((k) => j.available_outputs.includes(k))
    )
      return false
    if (j.source_match === 'unconfirmed' || paperOf(j) !== q.paper) return false
    if (q.source === 'text') return j.pages === null
    if (
      q.source === 'paper' &&
      (j.source.snapshot !== q.snapshot || !j.source_version || j.source_version === 'preprint')
    )
      return false
    if (
      q.source === 'upload' &&
      (!q.upload || j.source.upload_id !== q.upload.upload_id || j.source_pages !== q.upload.pages)
    )
      return false
    if (!j.source_pages) return false
    const a = j.pages,
      b = q.pages
    return a === 'all' || b === 'all' ? a === b : !!a && !!b && a.first === b.first && a.last === b.last
  })
}

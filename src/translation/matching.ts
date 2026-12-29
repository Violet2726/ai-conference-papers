import type { Task, Output, Range, Upload } from './contract.ts'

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
  if (!q.engine || !q.outputs.length) return
  const digest =
    q.source === 'upload'
      ? q.upload?.sha256
      : q.source === 'text'
        ? q.summaryHash
        : jobs.find(
            (j) =>
              j.kind === 'pdf' &&
              j.source.type === 'paper' &&
              j.source.paper_id === q.paper &&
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
    if ((j.source.paper_id ?? j.source.reader_paper_id) !== q.paper) return false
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

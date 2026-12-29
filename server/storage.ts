import { createHash, randomUUID } from 'node:crypto'
import { del, get, issueSignedToken, presignUrl, put, setTtl } from '@vercel/blob'
import { readLimited } from '../src/data/snapshot.ts'
import { isPin } from '../src/data/types.ts'
import type { Task, Upload, Output } from '../src/translation/contract.ts'
import { database, type Tx } from './db.ts'
import { hash, Problem, requireThat } from './http.ts'
import { day, limits, maxCheckpoint, MiB } from './policy.ts'

export type Kind = Output | 'original' | 'checkpoint' | 'upload'
export type FileInfo = { bytes: number; sha256: string }
export type StoredFile = FileInfo & {
  id: string
  job: string | null
  kind: Kind
  owner: string
  path: string
  label: string | null
  origin: string | null
  pages: number | null
  responses: number | null
  expires_at: Date | null
}
export const fileExpiry = () => new Date(Date.now() + 7 * day)
export const uploadPath = (owner: string, id: string) => `papers/${owner}/uploads/${id}.pdf`
export function jobPath(owner: string, id: string, attempt: string, kind: Kind | 'result') {
  const ext = ['text', 'result', 'checkpoint'].includes(kind) ? 'json' : 'pdf'
  return `papers/${owner}/${id}/${attempt}/${kind}.${ext}`
}
export async function grant(
  pathname: string,
  operation: 'put' | 'get',
  lifetime: number,
  max = limits.max_pdf_bytes,
) {
  const validUntil = Date.now() + lifetime
  const constraints =
    operation === 'put'
      ? {
          maximumSizeInBytes: max,
          allowedContentTypes: [pathname.endsWith('.pdf') ? 'application/pdf' : 'application/json'],
        }
      : {}
  const auth = await issueSignedToken({ pathname, operations: [operation], validUntil, ...constraints })
  const { presignedUrl } = await presignUrl(
    auth,
    operation === 'get'
      ? { operation, pathname, access: 'private', useCache: false }
      : {
          operation,
          pathname,
          access: 'private',
          addRandomSuffix: false,
          allowOverwrite: false,
          cacheControlMaxAge: 60,
          // The DB owns visibility. Give cleanup one day of grace. Summary text is retained.
          ...(pathname.endsWith('/text.json')
            ? {}
            : { ttlDays: pathname.endsWith('/result.json') ? 1 : 8 }),
          ...constraints,
        },
  )
  return presignedUrl
}
export async function manifest(path: string) {
  const result = await get(path, { access: 'private', useCache: false })
  if (!result) return
  requireThat(result.statusCode === 200 && result.blob.size <= 2 * MiB, 'INVALID_RESULT', 503)
  try {
    return JSON.parse(
      new TextDecoder('utf-8', { fatal: true }).decode(await readLimited(result.stream, 2 * MiB)),
    ) as unknown
  } catch {
    throw new Problem(503, 'INVALID_RESULT')
  }
}
export async function verifyFile(path: string, info: FileInfo) {
  const result = await get(path, { access: 'private', useCache: false })
  // A streamed JSON GET can omit Content-Length. Only decoded bytes and
  // SHA-256 authenticate the payload, including transparent compression.
  requireThat(result && result.statusCode === 200, 'INVALID_RESULT', 503)
  await verifyBytes(result.stream, info)
}
export async function verifyBytes(input: ReadableStream<Uint8Array>, info: FileInfo) {
  const digest = createHash('sha256')
  const stream = input.getReader()
  let bytes = 0
  for (;;) {
    const { done, value } = await stream.read()
    if (done) break
    bytes += value.byteLength
    if (bytes > info.bytes) {
      await stream.cancel()
      throw new Problem(503, 'INVALID_RESULT')
    }
    digest.update(value)
  }
  requireThat(bytes === info.bytes && digest.digest('hex') === info.sha256, 'INVALID_RESULT', 503)
}
export async function saveProgress(
  owner: string,
  id: string,
  attempt: string,
  data: Uint8Array,
  info: FileInfo,
) {
  if (data.length !== info.bytes || data.length > maxCheckpoint || hash(data) !== info.sha256) return
  const path = jobPath(owner, id, attempt, 'checkpoint').replace(
    'checkpoint.json',
    randomUUID() + '.json',
  )
  await put(path, Buffer.from(data), {
    access: 'private',
    addRandomSuffix: false,
    allowOverwrite: false,
    ttlDays: 8,
    contentType: 'application/json',
  })
  return path
}
export async function persistFile(
  sql: Tx,
  owner: string,
  id: string,
  kind: Exclude<Kind, 'upload'>,
  path: string,
  info: FileInfo,
  expiry: Date | null,
  count?: number,
) {
  requireThat(
    isPin(info.sha256) && Number.isSafeInteger(info.bytes) && info.bytes > 0,
    'INVALID_RESULT',
    503,
  )
  await sql`insert into files(owner,job,kind,path,sha256,bytes,expires_at,responses)
    values(${owner},${id},${kind},${path},${info.sha256},${info.bytes},${expiry},${count ?? null})
    on conflict(owner,job,kind) do update set path=excluded.path,sha256=excluded.sha256,bytes=excluded.bytes,
    expires_at=excluded.expires_at,responses=excluded.responses`
}
export async function filesFor(sql: Tx, owner: string, id: string) {
  return sql<
    StoredFile[]
  >`select * from files where owner=${owner} and job=${id} and (expires_at is null or expires_at>now())`
}
export function publicUpload(item: StoredFile): Upload {
  return {
    upload_id: item.id,
    ...(item.origin ? { origin: item.origin } : {}),
    ...(item.label ? { label: item.label } : {}),
    sha256: item.sha256,
    bytes: item.bytes,
    pages: item.pages!,
    expires_at: item.expires_at?.toISOString() ?? null,
  }
}
export function activeTask(t: Task): Task {
  if (!t.expires_at || Date.parse(t.expires_at) > Date.now()) return t
  if (t.artifact_state === 'available') return { ...t, artifact_state: 'expired', available_outputs: [] }
  if (t.saved_responses) return { ...t, saved_responses: 0 }
  return t
}
export async function uploads(owner: string) {
  const items = await database()<StoredFile[]>`select * from files where owner=${owner} and kind='upload'
    and pages>0 and (expires_at is null or expires_at>now()) order by created_at desc`
  return items.map(publicUpload)
}
export async function findUpload(sql: Tx, owner: string, id: string) {
  const [item] = await sql<StoredFile[]>`select * from files where owner=${owner} and id=${id}
  and kind='upload' and (expires_at is null or expires_at>now()) for share`
  requireThat(item, 'NOT_FOUND', 404)
  return item
}
export async function signedFile(file: StoredFile, lifetime = 90000) {
  const ttl = Math.min(lifetime, file.expires_at ? file.expires_at.getTime() - Date.now() : Infinity)
  requireThat(ttl > 0, 'ARTIFACT_UNAVAILABLE', 410)
  return { sha256: file.sha256, bytes: file.bytes, url: await grant(file.path, 'get', ttl) }
}
export async function keepFiles(sql: Tx, owner: string, files: StoredFile[]) {
  requireThat(files.length, 'ARTIFACT_UNAVAILABLE', 410)
  for (const file of files) {
    if (!file.expires_at) continue
    await setTtl(file.path, { ttlDays: null })
    await sql`update files set expires_at=null where owner=${owner} and id=${file.id}`
  }
}
export async function removeUpload(owner: string, id: string) {
  await database().begin(async (tx) => {
    const [row] =
      await tx`select path from files where owner=${owner} and id=${id} and kind='upload' for update`
    requireThat(row, 'NOT_FOUND', 404)
    const [used] =
      await tx`select 1 from jobs where owner=${owner} and upload_id=${id} and status in ('queued','running','cancelling') limit 1`
    requireThat(!used, 'CLOUD_BUSY', 409)
    await del(row.path)
    await tx`delete from files where owner=${owner} and id=${id}`
  })
}

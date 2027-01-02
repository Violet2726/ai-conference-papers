import { createHash, randomUUID } from 'node:crypto'
import { queueRemovals, removeCommitted } from './removals.ts'
import { get, issueSignedToken, presignUrl, put, setTtl } from '@vercel/blob'
import { readLimited } from '../contracts/bytes.ts'
import { isPin } from '../contracts/catalog.ts'
import { translated, type Task, type Upload, type Output } from '../contracts/translation.ts'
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
  path: string | null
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
          // Every staging object has a deadline, including unfinished summaries.
          // Retained results are made permanent after digest verification.
          ttlDays: pathname.endsWith('/result.json') ? 1 : 8,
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
export async function verifyFile(path: string, info: FileInfo, abortSignal?: AbortSignal) {
  const result = await get(path, {
    access: 'private',
    useCache: false,
    ...(abortSignal ? { abortSignal } : {}),
  })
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
const smallCheckpoint = 512 * 1024
async function writeCheckpoint(owner: string, id: string, attempt: string, data: Uint8Array) {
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

// The checkpoint and its counter commit together. Only larger checkpoints
// use the same signed-file protocol as the source document.
export async function saveProgress(
  sql: Tx,
  owner: string,
  id: string,
  attempt: string,
  data: Uint8Array,
  info: FileInfo & { count: number },
) {
  if (data.length !== info.bytes || data.length > maxCheckpoint || hash(data) !== info.sha256)
    return false
  const location =
    data.length <= smallCheckpoint ? Buffer.from(data) : await writeCheckpoint(owner, id, attempt, data)
  await persistFile(sql, owner, id, 'checkpoint', location, info, fileExpiry(), info.count)
  return true
}

// A small checkpoint stays in PostgreSQL and is passed in the same private
// stdin frame as the order. Neither a resume nor a replay writes a new object.
export async function resumeInput(sql: Tx, owner: string, file: StoredFile) {
  requireThat(file.kind === 'checkpoint' && file.owner === owner && file.job, 'RESUME_UNAVAILABLE', 410)
  if (file.path) return signedFile(file, 300000)
  const [row] = await sql<{ checkpoint_data: Buffer | null }[]>`
    select checkpoint_data from files where owner=${owner} and job=${file.job}
    and id=${file.id} and kind='checkpoint' and sha256=${file.sha256} and responses=${file.responses}
    and expires_at>now() for share`
  const data = row?.checkpoint_data
  requireThat(
    data && data.length === file.bytes && hash(data) === file.sha256,
    'RESUME_UNAVAILABLE',
    410,
  )
  return { bytes: file.bytes, sha256: file.sha256, content: data.toString('base64') }
}

export async function persistFile(
  sql: Tx,
  owner: string,
  id: string,
  kind: Exclude<Kind, 'upload'>,
  location: string | Buffer,
  info: FileInfo,
  expiry: Date | null,
  count?: number,
) {
  requireThat(
    isPin(info.sha256) && Number.isSafeInteger(info.bytes) && info.bytes > 0,
    'INVALID_RESULT',
    503,
  )
  const path = typeof location === 'string' ? location : null
  const data = Buffer.isBuffer(location) ? location : null
  await sql`insert into files(owner,job,kind,path,sha256,bytes,expires_at,responses,checkpoint_data)
    values(${owner},${id},${kind},${path},${info.sha256},${info.bytes},${expiry},${count ?? null},${data})
    on conflict(owner,job,kind) do update set path=excluded.path,sha256=excluded.sha256,bytes=excluded.bytes,
    expires_at=excluded.expires_at,responses=excluded.responses,checkpoint_data=excluded.checkpoint_data`
}
function decodePayload(info: FileInfo, content: unknown) {
  requireThat(
    typeof content === 'string' && content.length === 4 * Math.ceil(info.bytes / 3),
    'INVALID_RESULT',
    503,
  )
  const raw = Buffer.from(content, 'base64')
  requireThat(
    raw.length === info.bytes && raw.toString('base64') === content && hash(raw) === info.sha256,
    'INVALID_RESULT',
    503,
  )
  return raw
}

export function inlineCheckpoint(info: FileInfo & { count: number }, content: unknown) {
  requireThat(info.bytes <= smallCheckpoint, 'INVALID_RESULT', 503)
  const data = decodePayload(info, content)
  try {
    const rows = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(data))
    if (
      !rows ||
      typeof rows !== 'object' ||
      Array.isArray(rows) ||
      Object.keys(rows).length !== info.count ||
      !Object.entries(rows).every(
        ([key, value]) => isPin(key) && typeof value === 'string' && value.length > 0,
      )
    )
      throw new Error()
  } catch {
    throw new Problem(503, 'INVALID_RESULT')
  }
  return data
}

export async function storeText(tx: Tx, owner: string, id: string, info: FileInfo, content: unknown) {
  const raw = decodePayload(info, content)
  try {
    translated(JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(raw)))
  } catch {
    throw new Problem(503, 'INVALID_RESULT')
  }
  await tx`insert into files(owner,job,kind,sha256,bytes,text_data)
    values(${owner},${id},'text',${info.sha256},${info.bytes},${raw})`
}

export async function textResponse(tx: Tx, owner: string, file: StoredFile) {
  requireThat(
    file.owner === owner && file.kind === 'text' && file.bytes <= MiB,
    'ARTIFACT_UNAVAILABLE',
    410,
  )
  let data: Uint8Array
  if (file.path) {
    const blob = await get(file.path, { access: 'private', useCache: false })
    requireThat(blob?.statusCode === 200, 'ARTIFACT_UNAVAILABLE', 410)
    data = await readLimited(blob.stream, file.bytes)
  } else {
    const [row] =
      await tx`select text_data from files where owner=${owner} and id=${file.id} and kind='text'`
    requireThat(row?.text_data, 'ARTIFACT_UNAVAILABLE', 410)
    data = row.text_data
  }
  requireThat(data.byteLength === file.bytes && hash(data) === file.sha256, 'INVALID_RESULT', 503)
  return new Response(new Uint8Array(data), {
    headers: {
      'X-Content-SHA256': file.sha256,
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'private, no-store',
      'X-Content-Type-Options': 'nosniff',
      'Cross-Origin-Resource-Policy': 'same-origin',
    },
  })
}

export async function filesFor(sql: Tx, owner: string, id: string) {
  return sql<
    StoredFile[]
  >`select id,job,kind,owner,path,label,origin,pages,responses,expires_at,bytes,sha256
    from files where owner=${owner} and job=${id} and (expires_at is null or expires_at>now())`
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
  requireThat(ttl > 0 && file.path, 'ARTIFACT_UNAVAILABLE', 410)
  return { sha256: file.sha256, bytes: file.bytes, url: await grant(file.path, 'get', ttl) }
}
export async function keepFiles(sql: Tx, owner: string, files: StoredFile[]) {
  requireThat(files.length, 'ARTIFACT_UNAVAILABLE', 410)
  for (const file of files) {
    if (!file.expires_at) continue
    requireThat(file.path && file.kind !== 'checkpoint', 'ARTIFACT_UNAVAILABLE', 410)
    await setTtl(file.path, { ttlDays: null })
    await sql`update files set expires_at=null where owner=${owner} and id=${file.id}`
  }
}
export async function removeUpload(owner: string, id: string) {
  const paths = await database().begin(async (tx) => {
    const [row] =
      await tx`select path from files where owner=${owner} and id=${id} and kind='upload' for update`
    requireThat(row, 'NOT_FOUND', 404)
    const [used] =
      await tx`select 1 from jobs where owner=${owner} and upload_id=${id} and status in ('queued','running','cancelling') limit 1`
    requireThat(!used, 'CLOUD_BUSY', 409)
    await tx`delete from files where owner=${owner} and id=${id}`
    return queueRemovals(tx, owner, [row.path])
  })
  await removeCommitted(paths)
}

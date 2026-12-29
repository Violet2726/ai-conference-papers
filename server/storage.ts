import { randomUUID } from 'node:crypto'
import { BlobPreconditionFailedError, del, get, issueSignedToken, presignUrl, put } from '@vercel/blob'
import type { Task, Upload, Output } from '../src/translation/contract.ts'
import { day, MiB, limits, Problem, requireThat, type Reader } from './policy.ts'

export type Kind = Output | 'original'
export type Files = Partial<Record<Kind, { bytes: number; sha256: string }>>
export type Job = { task: Task; files: Files; command?: string; deadline: number; reserve: number }
export type Entry = {
  kind: 'translation' | 'upload'
  fingerprint: string
  key: string
  id: string
  until: number
}
export type Store = {
  jobs: Job[]
  uploads: Upload[]
  receipts: Entry[]
  usage: { action: 'check' | 'upload' | 'summary' | 'pdf'; when: number }[]
  check?: { id: string; until: number }
}
export const root = (r: Reader) => 'reader/' + r.id + '/'
export const uploadPath = (r: Reader, id: string) => root(r) + 'uploads/' + id + '.pdf'
export const filePath = (r: Reader, id: string, kind: Kind | 'result') =>
  root(r) + id + '/' + kind + (['result', 'text'].includes(kind) ? '.json' : '.pdf')
export async function readJSON<T>(pathname: string) {
  const data = await get(pathname, { access: 'private', useCache: false })
  if (!data) return
  if (data.statusCode !== 200 || data.blob.size > 4 * MiB) throw new Problem(503, 'STORAGE_UNAVAILABLE')
  return { data: JSON.parse(await new Response(data.stream).text()) as T, etag: data.blob.etag }
}
export async function read(r: Reader) {
  const record = await readJSON<Store>(root(r) + 'index.json')
  const data: Store = record?.data ?? { uploads: [], jobs: [], usage: [], receipts: [] }
  const now = Date.now()
  data.jobs = data.jobs.filter((j) => Date.parse(j.task.expires_at) > now)
  data.uploads = data.uploads.filter((u) => Date.parse(u.expires_at) > now)
  data.usage = data.usage.filter((x) => now - x.when < day)
  data.receipts = data.receipts.filter((x) => x.until > now)
  if (data.check && data.check.until <= now) delete data.check
  // A compressed private GET decorates the object's ETag with W/. Blob's
  // conditional PUT compares the original quoted tag returned by HEAD.
  return { data, etag: record?.etag.replace(/^W\/(?="[0-9a-f]{32}"$)/, '') }
}
// A single private conditional object per reader. Transactions are synchronous;
// callbacks must never start compute, sign URLs, delete files or contact a provider.
export async function change<T>(r: Reader, mutate: (data: Store) => T) {
  for (let attempt = 0; attempt < 5; attempt++) {
    const { data, etag } = await read(r)
    const before = JSON.stringify(data)
    const value = mutate(data)
    if (JSON.stringify(data) === before) return value
    try {
      await put(root(r) + 'index.json', JSON.stringify({ ...data, revision: randomUUID() }), {
        access: 'private',
        contentType: 'application/json',
        cacheControlMaxAge: 60,
        addRandomSuffix: false,
        ttlDays: 3,
        ...(etag ? { ifMatch: etag } : { allowOverwrite: false }),
      })
      return value
    } catch (e) {
      if (!(e instanceof BlobPreconditionFailedError) && (etag || !(await read(r)).etag)) throw e
    }
  }
  throw new Problem(409, 'CONCURRENT_UPDATE')
}
export function admit(data: Store, action: Store['usage'][number]['action'], reserve = 0) {
  const rate = { summary: 24, pdf: 6, upload: 10, check: 24 }
  requireThat(!data.check && !data.jobs.some((j) => j.reserve > 0), 'CLOUD_BUSY', 429)
  requireThat(data.usage.filter((x) => x.action === action).length < rate[action], 'DAILY_LIMIT', 429)
  const stored =
    data.uploads.reduce((n, u) => n + u.bytes, 0) +
    data.jobs.reduce((n, j) => n + Object.values(j.files).reduce((t, f) => t + f.bytes, 0), 0)
  requireThat(stored + reserve <= 240 * MiB, 'CLOUD_STORAGE_FULL', 429)
  data.usage.push({ action, when: Date.now() })
}
export function findJob(data: Store, id: string) {
  const job = data.jobs.find((j) => j.task.id === id)
  requireThat(job, 'NOT_FOUND', 404)
  return job
}
export function findUpload(data: Store, id: string) {
  const upload = data.uploads.find((u) => u.upload_id === id)
  requireThat(upload, 'NOT_FOUND', 404)
  return upload
}
export function receipt(data: Store, key: string, kind: Entry['kind'], fingerprint: string) {
  const prior = data.receipts.find((it) => it.key === key)
  if (prior)
    requireThat(prior.kind === kind && prior.fingerprint === fingerprint, 'IDEMPOTENCY_CONFLICT', 409)
  return prior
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
          ttlDays: 1,
          ...constraints,
        },
  )
  return presignedUrl
}
export async function inputFor(reader: Reader, u: Upload) {
  return {
    sha256: u.sha256,
    bytes: u.bytes,
    url: await grant(uploadPath(reader, u.upload_id), 'get', 5 * 60_000),
  }
}
export async function deleteFiles(reader: Reader, id: string) {
  const kinds = ['text', 'original', 'bilingual', 'monolingual', 'result'] as const
  await del(kinds.map((k) => filePath(reader, id, k)))
}

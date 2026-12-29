/** One same-origin, invitation-only control plane. No PDF bytes enter a Function. */
import { randomUUID } from 'node:crypto'
import { del } from '@vercel/blob'
import { isObject, isPin, isId } from '../src/data/types.ts'
import { ongoing } from '../src/translation/contract.ts'
import {
  authenticate,
  callback,
  clearCookie,
  day,
  retentionDays,
  receiptDays,
  features,
  hash,
  limits,
  login,
  orderFor,
  Problem,
  profile,
  requireThat,
  uuid,
  type Reader,
} from '../server/policy.ts'
import {
  admit,
  change,
  deleteFiles,
  filePath,
  findJob,
  findUpload,
  grant,
  read,
  receipt,
  uploadPath,
  type Kind,
  type Store,
} from '../server/storage.ts'
import { cancel, check, notify, refresh, submit } from '../server/runner.ts'

function reply(data?: unknown, status = 200, cookie?: string) {
  return new Response(data === undefined ? null : JSON.stringify(data), {
    status: data === undefined ? 204 : status,
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'private, no-store',
      'Vercel-CDN-Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
      'Referrer-Policy': 'no-referrer',
      'Cross-Origin-Resource-Policy': 'same-origin',
      ...(cookie ? { 'Set-Cookie': cookie } : {}),
    },
  })
}
async function json(request: Request) {
  const size = Number(request.headers.get('content-length') ?? 0)
  requireThat(size <= 160 * 1024, 'REQUEST_TOO_LARGE', 413)
  requireThat(
    request.headers.get('content-type')?.split(';')[0] === 'application/json',
    'INVALID_REQUEST',
    415,
  )
  const bytes = await request.arrayBuffer()
  requireThat(bytes.byteLength <= 160 * 1024, 'REQUEST_TOO_LARGE', 413)
  try {
    const obj: unknown = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes))
    if (isObject(obj)) return obj
  } catch {
    /* Never return a parser error, request body, provider address or key. */
  }
  throw new Problem(400, 'INVALID_REQUEST')
}
function operationKey(req: Request) {
  const key = req.headers.get('idempotency-key')
  requireThat(uuid(key), 'INVALID_OPERATION', 400)
  return hash(key)
}
async function session(r: Reader, cookie?: string) {
  const { data } = await read(r)
  const active = data.jobs.filter((j) => ongoing(j.task))
  return reply(
    {
      features,
      client_id: r.id,
      retention_hours: retentionDays * 24,
      receipt_hours: receiptDays * 24,
      uploads: data.uploads.filter((u) => u.pages > 0),
      active: await Promise.all(active.map((j) => refresh(r, j))),
      recent: data.jobs
        .filter((j) => !ongoing(j.task))
        .slice(0, 60)
        .map((j) => j.task),
    },
    200,
    cookie,
  )
}
async function authorizeUpload(reader: Reader, key: string, body: Record<string, unknown>) {
  const { bytes, sha256 } = body
  requireThat(body.rights_confirmed === true && isPin(sha256))
  requireThat(
    typeof bytes === 'number' &&
      Number.isSafeInteger(bytes) &&
      bytes > 4 &&
      bytes <= limits.max_pdf_bytes,
    'PDF_TOO_LARGE',
    413,
  )
  const fingerprint = hash(sha256 + ':' + bytes)
  const now = Date.now()
  const item = await change(reader, (d) => {
    const entry = receipt(d, key, 'upload', fingerprint)
    if (entry) return findUpload(d, entry.id)
    const existing = d.uploads.find((u) => u.pages && u.sha256 === sha256 && u.bytes === bytes)
    if (existing) {
      d.receipts.push({
        id: existing.upload_id,
        key,
        kind: 'upload',
        fingerprint,
        until: now + receiptDays * day,
      })
      return existing
    }
    admit(d, 'upload', bytes)
    const id = randomUUID()
    // A reservation expires early if the browser never finishes. Blob TTL is the backstop.
    const upload = {
      upload_id: id,
      bytes,
      sha256,
      pages: 0,
      expires_at: new Date(now + 15 * 60_000).toISOString(),
    }
    d.receipts.push({ id, key, kind: 'upload', fingerprint, until: now + receiptDays * day })
    d.uploads.unshift(upload)
    return upload
  })
  if (item.pages > 0) return reply({ upload: item })
  const ttl = Math.min(10 * 60_000, Date.parse(item.expires_at) - Date.now())
  requireThat(ttl > 0, 'EXPIRED', 410)
  return reply({
    id: item.upload_id,
    url: await grant(uploadPath(reader, item.upload_id), 'put', ttl, bytes),
  })
}
async function handleUpload(reader: Reader, id: string, method: string) {
  const { data } = await read(reader)
  const u = findUpload(data, id)
  if (method === 'POST') {
    if (u.pages) return reply(u)
    try {
      return reply(await check(reader, 'inspect', id))
    } catch (e) {
      // Drop a rejected input immediately. A transport interruption can still be reconciled.
      if (
        e instanceof Problem &&
        ['INVALID_PDF', 'PDF_TOO_LARGE', 'PDF_PAGE_LIMIT_EXCEEDED', 'UNSUPPORTED_SCANNED_PDF'].includes(
          e.message,
        )
      ) {
        await change(reader, (d) => {
          d.uploads = d.uploads.filter((item) => item.upload_id !== id)
        })
        await del(uploadPath(reader, id)).catch(() => {})
      }
      throw e
    }
  }
  if (method === 'GET' && u.pages > 0) return download(uploadPath(reader, id), u, u.expires_at)
  if (method === 'DELETE') {
    await change(reader, (d) => {
      requireThat(
        !d.check && !d.jobs.some((j) => ongoing(j.task) && j.task.source.upload_id === id),
        'CLOUD_BUSY',
        409,
      )
      d.uploads = d.uploads.filter((item) => item.upload_id !== id)
    })
    await del(uploadPath(reader, id))
    return reply()
  }
  throw new Problem(404, 'NOT_FOUND')
}
async function download(path: string, file: { sha256: string; bytes: number }, expires: string) {
  const ttl = Math.min(90_000, Date.parse(expires) - Date.now())
  requireThat(ttl > 0, 'ARTIFACT_UNAVAILABLE', 410)
  return reply({ sha256: file.sha256, bytes: file.bytes, url: await grant(path, 'get', ttl) })
}
async function history(reader: Reader, data: Store, url: URL) {
  const paper = url.searchParams.get('paper_id')
  const cursor = url.searchParams.get('cursor')
  requireThat((!paper || isId(paper)) && (!cursor || uuid(cursor)))
  const jobs = data.jobs.filter(
    ({ task: t }) => !paper || paper === (t.source.reader_paper_id ?? t.source.paper_id),
  )
  const start = cursor ? jobs.findIndex((j) => j.task.id === cursor) + 1 : 0
  requireThat(!cursor || start > 0, 'NOT_FOUND', 404)
  const items = await Promise.all(jobs.slice(start, start + 20).map((j) => refresh(reader, j)))
  return reply({
    items,
    uploads: data.uploads.filter((u) => u.pages > 0),
    next_cursor: jobs.length > start + 20 ? items.at(-1)!.id : null,
  })
}
async function handleJob(reader: Reader, id: string, method: string, tail: string[]) {
  if (method === 'POST' && tail.join('/') === 'cancel') return reply(await cancel(reader, id))
  if (method === 'DELETE' && !tail.length) {
    await change(reader, (d) => {
      const job = findJob(d, id)
      requireThat(!ongoing(job.task), 'CLOUD_BUSY', 409)
      d.jobs = d.jobs.filter((j) => j !== job)
    })
    await deleteFiles(reader, id)
    return reply()
  }
  requireThat(method === 'GET', 'NOT_FOUND', 404)
  const { data } = await read(reader)
  const job = findJob(data, id)
  if (!tail.length) return reply(await refresh(reader, job))
  requireThat(
    tail.length === 2 &&
      tail[0] === 'artifacts' &&
      tail[1] &&
      ['text', 'original', 'monolingual', 'bilingual'].includes(tail[1]),
    'NOT_FOUND',
    404,
  )
  const kind = tail[1] as Kind
  if (kind === 'original' && job.task.source.upload_id) {
    const u = findUpload(data, job.task.source.upload_id)
    return download(uploadPath(reader, u.upload_id), u, u.expires_at)
  }
  const file = job.files[kind]
  requireThat(job.task.status === 'succeeded' && file, 'ARTIFACT_UNAVAILABLE', 410)
  return download(filePath(reader, id, kind), file, job.task.expires_at)
}
async function handle(request: Request) {
  const url = new URL(request.url)
  const path = url.searchParams.get('path')
  const method = request.method
  requireThat(path && path.length < 180, 'NOT_FOUND', 404)
  if (path === 'complete' && method === 'POST') {
    const { reader, id } = callback(await json(request))
    await notify(reader, id)
    return reply()
  }
  const origin = request.headers.get('origin')
  requireThat(
    request.headers.get('x-acp-client') === '1' &&
      (!origin || origin === 'https://' + request.headers.get('host')) &&
      ['same-origin', 'none', null].includes(request.headers.get('sec-fetch-site')),
    'FORBIDDEN',
    403,
  )
  if (path === 'session') {
    if (method === 'POST') {
      const { reader, cookie } = login((await json(request)).invite)
      return session(reader, cookie)
    }
    if (method === 'GET') return session(authenticate(request, true))
    if (method === 'DELETE') {
      authenticate(request)
      return reply(undefined, 204, clearCookie)
    }
  }
  const reader = authenticate(request)
  if ((path === 'test' || path === 'models') && method === 'POST')
    return reply(await check(reader, path, profile(await json(request), path === 'models')))
  if (path === 'uploads' && method === 'POST')
    return authorizeUpload(reader, operationKey(request), await json(request))
  if (path === 'translations') {
    if (method === 'GET') return history(reader, (await read(reader)).data, url)
    if (method === 'POST') {
      const body = await json(request)
      const auth = profile(body)
      const order = orderFor(body.order, auth.profile)
      requireThat(!JSON.stringify(order).includes(auth.key), 'INVALID_PROVIDER_KEY')
      const resume = body.resume_from
      requireThat(resume === undefined || (uuid(resume) && order.kind === 'pdf'), 'RESUME_MISMATCH')
      return reply(await submit(reader, operationKey(request), order, auth, resume), 202)
    }
  }
  const [route, id, ...tail] = path.split('/')
  requireThat(uuid(id), 'NOT_FOUND', 404)
  if (route === 'operations' && method === 'GET' && !tail.length) {
    const { data } = await read(reader)
    const op = data.receipts.find((o) => o.key === hash(id))
    requireThat(op, 'NOT_FOUND', 404)
    if (op.kind === 'upload') {
      const upload = findUpload(data, op.id)
      return reply({ kind: op.kind, id: op.id, upload: upload.pages ? upload : null })
    }
    return reply({ kind: op.kind, id: op.id, task: await refresh(reader, findJob(data, op.id)) })
  }
  if (route === 'uploads' && !tail.length) return handleUpload(reader, id, method)
  if (route === 'translations') return handleJob(reader, id, method, tail)
  throw new Problem(404, 'NOT_FOUND')
}
export default {
  async fetch(request: Request) {
    try {
      return await handle(request)
    } catch (e) {
      // Raw SDK and upstream errors can contain signed URLs or request material.
      if (e instanceof Problem) return reply({ code: e.message }, e.status)
      return reply({ code: 'CLOUD_UNAVAILABLE' }, 503)
    }
  },
}

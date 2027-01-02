import { createHash, randomUUID } from 'node:crypto'
import { CatalogFailure, isObject } from '../contracts/catalog.ts'
import { readLimited } from '../contracts/bytes.ts'

export class Problem extends Error {
  status: number
  constructor(status: number, code: string) {
    super(code)
    this.status = status
  }
}
export function requireThat(ok: unknown, code = 'INVALID_REQUEST', status = 422): asserts ok {
  if (!ok) throw new Problem(status, code)
}
export const hash = (value: string | Uint8Array) => createHash('sha256').update(value).digest('hex')
export const uuid = (id: unknown): id is string =>
  typeof id === 'string' &&
  /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(id)
export function operationKey(req: Request) {
  const key = req.headers.get('idempotency-key')
  requireThat(uuid(key), 'INVALID_OPERATION', 400)
  return key
}

export function reply(data?: unknown, status = 200) {
  return new Response(data === undefined ? null : JSON.stringify(data), {
    status: data === undefined ? 204 : status,
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'private, no-store',
      'Vercel-CDN-Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
      'Referrer-Policy': 'no-referrer',
      'Cross-Origin-Resource-Policy': 'same-origin',
    },
  })
}
export async function json(request: Request, limit = 160 * 1024) {
  requireThat(Number(request.headers.get('content-length') ?? 0) <= limit, 'REQUEST_TOO_LARGE', 413)
  requireThat(
    request.headers.get('content-type')?.split(';')[0] === 'application/json',
    'INVALID_REQUEST',
    415,
  )
  requireThat(request.body, 'INVALID_REQUEST', 400)
  // The transport may not know the size, including for a streamed upload.
  const bytes = await readLimited(request.body, limit).catch((error: unknown) => {
    if (error instanceof CatalogFailure) throw new Problem(413, 'REQUEST_TOO_LARGE')
    throw new Problem(400, 'INVALID_REQUEST')
  })
  try {
    const obj: unknown = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes))
    if (isObject(obj)) return obj
  } catch {
    /* Report no request material. */
  }
  throw new Problem(400, 'INVALID_REQUEST')
}
// Drop exception text, stack traces, URLs, bodies, subjects and SDK payloads.
// Only fixed labels, opaque correlation IDs, status codes and counters belong here.
export function databaseFault(e: unknown) {
  if (!isObject(e) || typeof e.code !== 'string') return
  if (
    /^(CONNECTION_(CLOSED|ENDED|DESTROYED)|CONNECT_TIMEOUT|ECONNRESET|ECONNREFUSED|ETIMEDOUT|EPIPE|EAI_AGAIN|08[A-Z0-9]{3}|40001|40P01|57P0[123]|53300)$/.test(
      e.code,
    )
  )
    return e.code
}
export function fault(e: unknown) {
  if (e instanceof Problem && /^[A-Z][A-Z_0-9]{1,63}$/.test(e.message)) return e.message
  const db = databaseFault(e)
  if (db) return db
  if (isObject(e)) {
    if (typeof e.code === 'string' && /^[A-Z0-9]{5}$/.test(e.code) && 'severity' in e)
      return 'SQL_' + e.code
    if (isObject(e.response) && typeof e.response.status === 'number') return 'HTTP_' + e.response.status
  }
  return 'UNAVAILABLE'
}
export function report(
  event: string,
  data: {
    stage?: string | undefined
    code?: string
    status?: number
    job?: string
    tick?: number
    request?: string
    operation?: string | undefined
    delivery?: number
    attempt?: number
    ms?: number
    calls?: number
  },
  level: 'info' | 'warn' | 'error' = 'info',
) {
  console[level](JSON.stringify({ event, ...data }))
}

export function endpoint(
  handle: (request: Request, path: string, cookies: string[]) => Promise<Response>,
) {
  return {
    async fetch(request: Request) {
      const correlation = randomUUID(),
        start = Date.now()
      const key = request.headers.get('idempotency-key')
      let route = 'request'
      const cookies: string[] = []
      let result: Response
      try {
        const url = new URL(request.url)
        const path = url.searchParams.get('path')
        requireThat(path && path.length < 180, 'NOT_FOUND', 404)
        const part = path.split('/')[0]
        if (
          part &&
          [
            'result',
            'original',
            'translations',
            'uploads',
            'imports',
            'operations',
            'session',
            'library',
            'code',
            'verify',
            'models',
            'test',
            'profile',
            'preferences',
            'export',
            'erase',
            'sessions',
          ].includes(part)
        )
          route = part
        const origin = request.headers.get('origin')
        requireThat(
          request.headers.get('x-acp-client') === '1' &&
            (!origin || origin === url.origin) &&
            ['same-origin', 'none', null].includes(request.headers.get('sec-fetch-site')),
          'FORBIDDEN',
          403,
        )
        result = await handle(request, path, cookies)
      } catch (e) {
        const code =
          e instanceof Problem
            ? e.message
            : databaseFault(e)
              ? 'DATABASE_UNAVAILABLE'
              : 'CLOUD_UNAVAILABLE'
        const status = e instanceof Problem ? e.status : 503
        if (status >= 500 || (route === 'operations' && status === 404))
          report(
            'http.failure',
            {
              request: correlation,
              stage: route,
              operation: uuid(key) ? key : undefined,
              code: fault(e),
              status,
              ms: Date.now() - start,
            },
            status >= 500 ? 'error' : 'warn',
          )
        result = reply({ code, request_id: correlation }, status)
      }
      result.headers.set('X-Request-Id', correlation)
      for (const value of cookies) result.headers.append('set-cookie', value)
      return result
    },
  }
}

import { createHash } from 'node:crypto'
import { isObject } from '../src/data/types.ts'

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
  const bytes = await request.arrayBuffer()
  requireThat(bytes.byteLength <= limit, 'REQUEST_TOO_LARGE', 413)
  try {
    const obj: unknown = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes))
    if (isObject(obj)) return obj
  } catch {
    /* Report no request material. */
  }
  throw new Problem(400, 'INVALID_REQUEST')
}
export function endpoint(
  handle: (request: Request, path: string, cookies: string[]) => Promise<Response>,
) {
  return {
    async fetch(request: Request) {
      const cookies: string[] = []
      let result: Response
      try {
        const url = new URL(request.url)
        const path = url.searchParams.get('path')
        requireThat(path && path.length < 180, 'NOT_FOUND', 404)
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
        // Database, authentication and storage errors can include sensitive material.
        result =
          e instanceof Problem
            ? reply({ code: e.message }, e.status)
            : reply({ code: 'CLOUD_UNAVAILABLE' }, 503)
      }
      for (const value of cookies) result.headers.append('set-cookie', value)
      return result
    },
  }
}

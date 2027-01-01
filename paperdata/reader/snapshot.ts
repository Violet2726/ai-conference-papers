import { CatalogFailure, ensure, fail } from '../../contracts/catalog.ts'
import type { Entry, Manifest, Pack, Pin } from '../../contracts/catalog.ts'
import { checkManifest, checkEntry } from '../../contracts/manifest.ts'
import { digest, readLimited } from '../../contracts/bytes.ts'
export type ReadAsset = {
  (path: string, limit: number, signal?: AbortSignal, pack?: Pack): Promise<Uint8Array<ArrayBuffer>>
  packed?: boolean
}
// Retry an interrupted public GET once, including a dropped response body.
// Both attempts share the 25 s deadline. HTTP errors and bad data remain visible.
export async function readStatic(
  url: URL,
  limit: number,
  signal?: AbortSignal,
  cache: RequestCache = 'default',
  pack?: Pack,
) {
  ensure(url.origin === location.origin, 'origin')
  const span = pack && 'bytes=' + pack.offset + '-' + (pack.offset + limit - 1)
  if (pack)
    ensure(pack.offset >= 0 && pack.bytes <= 1 << 20 && pack.offset + limit <= pack.bytes, 'range')
  signal?.throwIfAborted()
  const first = new AbortController()
  const retry = new AbortController()
  const cancel = () => {
    first.abort()
    retry.abort()
  }
  signal?.addEventListener('abort', cancel, { once: true })
  const deadline = setTimeout(cancel, 25000)
  const waiting = setTimeout(() => first.abort(), 5000)
  async function request(attempt: AbortSignal) {
    const response = await fetch(url, {
      signal: attempt,
      headers: span ? { Range: span } : {},
      cache,
      redirect: 'error',
      credentials: 'omit',
      referrerPolicy: 'no-referrer',
    })
    clearTimeout(waiting)
    if (!response.ok || !response.body) fail('DATA_INCOMPLETE', url.pathname)
    const headers = response.headers
    if (pack && response.status === 206) {
      const expected = 'bytes ' + pack.offset + '-' + (pack.offset + limit - 1) + '/' + pack.bytes
      ensure(headers.get('Content-Range') === expected, 'range')
    } else if (pack) {
      // A static HTTP server may legally ignore Range. Accept only the
      // complete known pack, before verifying the selected member in Rust.
      ensure(response.status === 200, 'status')
      const data = await readLimited(response.body, pack.bytes)
      ensure(data.length === pack.bytes, 'pack')
      return { bytes: data.subarray(pack.offset, pack.offset + limit), headers }
    }
    return { bytes: await readLimited(response.body, limit), headers }
  }
  try {
    return await request(first.signal)
  } catch (e) {
    const interrupted =
      e instanceof TypeError || (e instanceof DOMException && e.name === 'NetworkError')
    if (retry.signal.aborted || (!first.signal.aborted && !interrupted)) throw e
    return await request(retry.signal)
  } finally {
    clearTimeout(waiting)
    clearTimeout(deadline)
    signal?.removeEventListener('abort', cancel)
  }
}
export function sameOriginReader(base: string, packed: boolean): ReadAsset {
  const read: ReadAsset = async (path, limit, signal, location) => {
    try {
      const pack = packed ? location : undefined
      return (await readStatic(new URL(pack?.path ?? path, base), limit, signal, 'default', pack)).bytes
    } catch (e) {
      signal?.throwIfAborted()
      if (e instanceof CatalogFailure) throw e
      return fail('DATA_INCOMPLETE', path)
    }
  }
  read.packed = packed
  return read
}
function json(bytes: Uint8Array) {
  try {
    return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes)) as unknown
  } catch {
    return fail('INTEGRITY_FAILED', 'json')
  }
}
export class Store {
  readonly pin: Pin
  readonly manifest: Manifest
  readonly manifestBytes: Uint8Array<ArrayBuffer>
  private readAsset: ReadAsset
  private loading = new Map<
    string,
    { promise: Promise<Uint8Array<ArrayBuffer>>; controller: AbortController; users: number }
  >()
  private constructor(pin: Pin, reader: ReadAsset, m: Manifest, bytes: Uint8Array<ArrayBuffer>) {
    this.manifestBytes = bytes
    this.pin = pin
    this.manifest = m
    this.readAsset = reader
  }
  static async open(reader: ReadAsset, pin: Pin, signal?: AbortSignal) {
    const bytes = await reader('manifest.json', 4 * 1024 * 1024, signal)
    ensure((await digest(bytes)) === pin.snapshot, 'manifest.json')
    const m = json(bytes)
    checkManifest(m, pin)
    return new Store(pin, reader, m, bytes)
  }
  // The core orders members by block. Join adjacent ranges in the same
  // pack without fetching any gaps. Each member still goes through its
  // own digest, size and decompression checks in the core.
  async feed(
    blocks: Entry[],
    accept: (block: Entry, bytes: Uint8Array<ArrayBuffer>) => void,
    signal?: AbortSignal,
  ) {
    const ranges: { first: Entry; size: number; parts: Entry[] }[] = []
    for (const block of blocks) {
      checkEntry(block)
      const last = ranges.at(-1)
      const start = last?.first.pack
      const pack = block.pack
      if (
        this.readAsset.packed &&
        start &&
        pack &&
        start.path === pack.path &&
        start.bytes === pack.bytes &&
        start.offset + last.size === pack.offset
      ) {
        last.parts.push(block)
        last.size += block.bytes
      } else ranges.push({ first: block, size: block.bytes, parts: [block] })
    }
    await pooled(ranges, 8, async ({ first, size, parts }) => {
      const bytes = await this.share(
        first.path + ':' + size,
        (s) => this.readAsset(first.path, size, s, first.pack),
        signal,
      )
      signal?.throwIfAborted()
      ensure(bytes.length === size, 'range')
      let start = 0
      for (const part of parts) {
        accept(part, bytes.subarray(start, start + part.bytes))
        start += part.bytes
      }
    })
  }

  private share(
    key: string,
    load: (signal: AbortSignal) => Promise<Uint8Array<ArrayBuffer>>,
    signal?: AbortSignal,
  ) {
    signal?.throwIfAborted()
    let shared = this.loading.get(key)
    if (!shared) {
      const controller = new AbortController()
      const promise = load(controller.signal).finally(() => {
        if (this.loading.get(key)?.controller === controller) this.loading.delete(key)
      })
      shared = { promise, controller, users: 0 }
      this.loading.set(key, shared)
    }
    const request = shared
    request.users++
    return new Promise<Uint8Array<ArrayBuffer>>((resolve, reject) => {
      let done = false
      // Several visible rows often need a single directory or paper block.
      // A cancelled row releases its slot without cancelling its neighbours.
      const release = () => {
        if (done) return
        done = true
        signal?.removeEventListener('abort', cancel)
        if (--request.users === 0 && this.loading.get(key) === request) {
          this.loading.delete(key)
          request.controller.abort()
        }
      }
      const cancel = () => {
        release()
        reject(signal?.reason ?? new DOMException('Cancelled', 'AbortError'))
      }
      signal?.addEventListener('abort', cancel, { once: true })
      request.promise.then(
        (value) => {
          release()
          resolve(value)
        },
        (e) => {
          release()
          reject(e)
        },
      )
    })
  }
}
export async function pooled<X, Y>(
  xs: readonly X[],
  max: number,
  run: (x: X, i: number) => Promise<Y>,
): Promise<Y[]> {
  const out: Y[] = new Array(xs.length)
  let next = 0
  await Promise.all(
    Array.from({ length: Math.min(max, xs.length) }, async () => {
      while (next < xs.length) {
        const i = next++
        out[i] = await run(xs[i]!, i)
      }
    }),
  )
  return out
}

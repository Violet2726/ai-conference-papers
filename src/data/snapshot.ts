import {
  CONTRACT,
  CatalogFailure,
  ensure,
  fail,
  isId,
  isObject,
  isPin,
  isWebURL,
  known,
} from './types.ts'
import type { Card, Entry, Manifest, Paper, Pin } from './types.ts'

export type ReadAsset = (
  path: string,
  limit: number,
  signal?: AbortSignal,
) => Promise<Uint8Array<ArrayBuffer>>
export const directoryRoles = ['cards', 'details', 'postings', 'identifiers'] as const
export type Directory = (typeof directoryRoles)[number]
export const webRoles = new Set<string>([...directoryRoles, 'facets', 'lexicon', 'titles'])
const safeInt = (v: unknown): v is number => Number.isSafeInteger(v) && Number(v) >= 0
export const pathSafe = (s: unknown): s is string =>
  typeof s === 'string' && /^(?:[a-zA-Z0-9_-]+\/)+[a-zA-Z0-9_-]+\.json(?:l)?\.gz$/.test(s)
export function checkEntry(v: unknown): asserts v is Entry {
  ensure(isObject(v) && typeof v.role === 'string' && pathSafe(v.path) && isPin(v.sha256), 'entry')
  ensure(
    safeInt(v.records) &&
      safeInt(v.bytes) &&
      v.bytes > 0 &&
      safeInt(v.max_decoded_bytes) &&
      v.max_decoded_bytes > 0,
    'size',
  )
  if (webRoles.has(v.role))
    ensure(v.bytes <= 16 * 1024 * 1024 && v.max_decoded_bytes <= 64 * 1024 * 1024, 'file limit')
}
export function checkManifest(x: unknown, pin: Pin): asserts x is Manifest {
  ensure(isObject(x) && x.release === pin.release && isPin(pin.snapshot), 'manifest')
  if (x.contract !== CONTRACT) fail('CONTRACT_UNSUPPORTED')
  ensure(
    x.page_size === 32 &&
      safeInt(x.records) &&
      x.records > 0 &&
      x.records <= 5_000_000 &&
      typeof x.synthetic === 'boolean' &&
      typeof x.observed_on === 'string',
    'catalog',
  )
  ensure(Array.isArray(x.editions) && Array.isArray(x.files) && x.editions.length > 0, 'editions')
  const ids = new Set<string>(),
    roles = new Set<string>()
  let count = 0
  for (const e of x.editions) {
    ensure(
      isObject(e) &&
        typeof e.key === 'string' &&
        /^[a-z0-9]+\/\d{4}$/.test(e.key) &&
        !ids.has(e.key) &&
        typeof e.venue === 'string' &&
        Number(e.key.split('/')[1]) === e.year,
      'edition',
    )
    ensure(
      isObject(e.coverage) &&
        safeInt(e.coverage.abstract) &&
        safeInt(e.records) &&
        e.coverage.abstract <= e.records &&
        typeof e.observed_on === 'string',
      'coverage',
    )
    count += e.records
    ids.add(e.key)
  }
  ensure(count === x.records, 'count')
  for (const d of x.files) {
    checkEntry(d)
    if (webRoles.has(d.role)) {
      ensure(!roles.has(d.role), 'duplicate role')
      roles.add(d.role)
    }
  }
  for (const role of webRoles) ensure(roles.has(role), role)
}
export function checkDirectory(x: unknown, name: Directory, m: Manifest): asserts x is Entry[] {
  ensure(Array.isArray(x), 'directory')
  if (name === 'cards' || name === 'details')
    ensure(x.length === Math.ceil(m.records / m.page_size), name)
  const buckets = new Set<number>()
  for (const [i, e] of x.entries()) {
    checkEntry(e)
    ensure(e.role === name, 'role')
    if (name === 'cards' || name === 'details') {
      ensure(
        e.path === 'search/' + name + '/' + i + '.json.gz' &&
          e.records === Math.min(m.page_size, m.records - i * m.page_size),
        name,
      )
    } else if (name === 'identifiers') {
      ensure(
        safeInt(e.bucket) &&
          e.bucket < 256 &&
          !buckets.has(e.bucket) &&
          e.path === 'lookup/keys/' + e.bucket + '.json.gz',
        'bucket',
      )
      buckets.add(e.bucket)
    } else
      ensure(
        typeof e.first === 'string' && typeof e.last === 'string' && e.path.startsWith('search/terms/'),
        'postings',
      )
  }
}
export function checkCard(v: unknown): asserts v is Card {
  ensure(
    isObject(v) &&
      isId(v.id) &&
      typeof v.title === 'string' &&
      v.title.trim() &&
      typeof v.venue === 'string' &&
      safeInt(v.year) &&
      Array.isArray(v.authors) &&
      v.authors.every((a) => typeof a === 'string') &&
      typeof v.status === 'string',
    'card',
  )
  for (const k of ['topic', 'track', 'presentation'])
    ensure(v[k] === null || typeof v[k] === 'string', k)
}
export function checkPaper(v: unknown): asserts v is Paper {
  checkCard(v)
  const p = v as Paper
  ensure(isObject(p.evidence) && isObject(p.evidence.missing), 'evidence')
  ensure(isWebURL(p.url) && (p.pdf_url === null || isWebURL(p.pdf_url)), 'invalid_url')
  ensure(p.doi === null || typeof p.doi === 'string', 'doi')
  ensure(
    p.url === p.evidence.locator && (p.evidence.notice === null || isWebURL(p.evidence.notice)),
    'record source',
  )
  if (p.evidence.doi_unresolved_on !== undefined)
    ensure(
      p.doi &&
        p.url.startsWith('https://dblp.org/rec/conf/') &&
        /^\d{4}-\d{2}-\d{2}$/.test(p.evidence.doi_unresolved_on),
      'doi resolution',
    )
  const { abstract: credit, missing, preprint } = p.evidence
  if (p.abstract === null) {
    ensure(
      credit === null &&
        !preprint &&
        ['ambiguous', 'not_provided', 'unverified'].includes(missing.abstract ?? ''),
      'missing abstract',
    )
    return
  }
  ensure(
    typeof p.abstract === 'string' &&
      p.abstract.trim() &&
      !missing.abstract &&
      isObject(credit) &&
      Object.keys(credit).length === 4 &&
      credit.transform === 'normalized_plain_text' &&
      isWebURL(credit.locator) &&
      /^\d{4}-\d{2}-\d{2}$/.test(credit.observed_on),
    'abstract source',
  )
  const arxiv = /^https:\/\/arxiv\.org\/abs\/\d{4}\.\d{4,5}v[1-9]\d*$/
  if (preprint !== undefined) ensure(credit.provider !== 'arxiv' && arxiv.test(preprint), 'preprint')
  if (p.evidence.metadata === 'synthetic') {
    ensure(
      credit.provider === 'synthetic' &&
        credit.locator.startsWith('https://papers.example.invalid/') &&
        !preprint,
      'fixture',
    )
    return
  }
  ensure(!['withdrawn', 'retracted'].includes(p.status), 'inactive abstract')
  switch (credit.provider) {
    case 'proceedings':
    case 'archive':
      ensure(credit.locator === p.url, 'paper')
      break
    case 'publisher_pdf':
      ensure(credit.locator === p.pdf_url, 'first page')
      break
    case 'openreview':
      ensure(
        p.openreview_id && credit.locator === 'https://openreview.net/forum?id=' + p.openreview_id,
        'forum',
      )
      break
    case 'arxiv':
      ensure(arxiv.test(credit.locator), 'preprint')
      break
    case 'openalex':
      ensure(p.doi && /^https:\/\/openalex\.org\/W[0-9]+$/.test(credit.locator), 'OpenAlex')
      break
    case 'semanticscholar':
      ensure(
        p.doi && /^https:\/\/www\.semanticscholar\.org\/paper\/[0-9a-f]{40}$/.test(credit.locator),
        'Semantic Scholar',
      )
      break
    case 'program':
      ensure(
        p.venue === 'ACM MM' &&
          credit.locator === 'https://' + p.year + '.acmmm.org/site/technical-programme.html',
        'program',
      )
      break
    default:
      fail('INTEGRITY_FAILED', 'abstract provider')
  }
}
export async function digest(data: Uint8Array<ArrayBuffer> | string) {
  if (!globalThis.crypto?.subtle) fail('UNSUPPORTED_BROWSER')
  const bytes = typeof data === 'string' ? new TextEncoder().encode(data) : data
  return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)), (v) =>
    v.toString(16).padStart(2, '0'),
  ).join('')
}
export async function readLimited(stream: ReadableStream<Uint8Array>, limit: number) {
  const reader = stream.getReader(),
    parts: Uint8Array[] = []
  let count = 0
  // Consume this single-use stream to EOF or cancel it. Releasing a closed
  // reader can stall WebKit workers after large gzip blocks.
  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    count += value.byteLength
    if (count > limit) {
      await reader.cancel()
      fail('INTEGRITY_FAILED', 'oversize')
    }
    parts.push(value)
  }
  const out = new Uint8Array(count)
  let off = 0
  for (const part of parts) {
    out.set(part, off)
    off += part.length
  }
  return out
}
// Retry an interrupted public GET once, including a dropped response body.
// Both attempts share the 25 s deadline. HTTP errors and bad data remain visible.
export async function readStatic(
  url: URL,
  limit: number,
  signal?: AbortSignal,
  cache: RequestCache = 'default',
) {
  ensure(url.origin === location.origin, 'origin')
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
      cache,
      redirect: 'error',
      credentials: 'omit',
      referrerPolicy: 'no-referrer',
    })
    clearTimeout(waiting)
    if (!response.ok || !response.body) fail('DATA_INCOMPLETE', url.pathname)
    return { bytes: await readLimited(response.body, limit), headers: response.headers }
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
export function sameOriginReader(base: string): ReadAsset {
  return async (path, limit, signal) => {
    try {
      return (await readStatic(new URL(path, base), limit, signal)).bytes
    } catch (e) {
      signal?.throwIfAborted()
      if (e instanceof CatalogFailure) throw e
      return fail('DATA_INCOMPLETE', path)
    }
  }
}
function json(bytes: Uint8Array) {
  try {
    return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes)) as unknown
  } catch {
    return fail('INTEGRITY_FAILED', 'json')
  }
}
async function decode(bytes: Uint8Array<ArrayBuffer>, e: Entry) {
  ensure(bytes.length === e.bytes && (await digest(bytes)) === e.sha256, e.path)
  if (!globalThis.DecompressionStream) fail('UNSUPPORTED_BROWSER')
  try {
    // The bytes have already been read and verified. Passing them directly
    // avoids an extra blob URL request for every block in WebKit workers.
    const compressed = new ReadableStream<Uint8Array<ArrayBuffer>>({
      start(controller) {
        controller.enqueue(bytes)
        controller.close()
      },
    })
    const decoded = await readLimited(
      compressed.pipeThrough(new DecompressionStream('gzip')),
      e.max_decoded_bytes,
    )
    const obj = json(decoded)
    ensure(
      (Array.isArray(obj) ? obj.length : isObject(obj) ? Object.keys(obj).length : -1) === e.records,
      e.path,
    )
    return obj
  } catch {
    return fail('INTEGRITY_FAILED', e.path)
  }
}
export class Store {
  readonly pin: Pin
  readonly manifest: Manifest
  private readAsset: ReadAsset
  private roots = new Map<string, Entry>()
  private cache = new Map<string, { size: number; value: unknown }>()
  private loading = new Map<
    string,
    { promise: Promise<unknown>; controller: AbortController; users: number }
  >()
  private size = 0
  private constructor(pin: Pin, reader: ReadAsset, m: Manifest) {
    this.pin = pin
    this.manifest = m
    this.readAsset = reader
    for (const f of m.files) if (webRoles.has(f.role)) this.roots.set(f.role, f)
  }
  static async open(reader: ReadAsset, pin: Pin, signal?: AbortSignal) {
    const bytes = await reader('manifest.json', 4 * 1024 * 1024, signal)
    ensure((await digest(bytes)) === pin.snapshot, 'manifest.json')
    const m = json(bytes)
    checkManifest(m, pin)
    return new Store(pin, reader, m)
  }
  async read<T>(entry: Entry, signal?: AbortSignal): Promise<T> {
    signal?.throwIfAborted()
    const key = entry.path
    const hit = this.cache.get(key)
    if (hit) {
      this.cache.delete(key)
      this.cache.set(key, hit)
      return hit.value as T
    }
    let shared = this.loading.get(key)
    if (!shared) {
      const controller = new AbortController()
      const promise = this.load(entry, controller.signal).finally(() => {
        if (this.loading.get(key)?.controller === controller) this.loading.delete(key)
      })
      shared = { promise, controller, users: 0 }
      this.loading.set(key, shared)
    }
    const request = shared
    request.users++
    return new Promise<T>((resolve, reject) => {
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
          resolve(value as T)
        },
        (e) => {
          release()
          reject(e)
        },
      )
    })
  }
  private async load(entry: Entry, signal: AbortSignal) {
    const key = entry.path
    const value = await decode(await this.readAsset(key, entry.bytes, signal), entry)
    signal.throwIfAborted()
    const size = entry.max_decoded_bytes
    if (size <= 8 * 1024 * 1024 && !this.cache.has(key)) {
      while (this.size + size > 16 * 1024 * 1024 || this.cache.size >= 160) {
        const stale = this.cache.keys().next().value!
        this.size -= this.cache.get(stale)!.size
        this.cache.delete(stale)
      }
      this.size += size
      this.cache.set(key, { size, value })
    }
    return value
  }
  async root<T>(role: string, signal?: AbortSignal): Promise<T> {
    return this.read<T>(this.roots.get(role)!, signal)
  }
  private indexes = new Map<Directory, Entry[]>()
  async directory(role: Directory, signal?: AbortSignal): Promise<Entry[]> {
    const old = this.indexes.get(role)
    if (old) return old
    const entries = await this.root(role, signal)
    // Concurrent visible rows share the fetch. Only the first to resume
    // needs to walk and validate the directory.
    const indexed = this.indexes.get(role)
    if (indexed) return indexed
    checkDirectory(entries, role, this.manifest)
    this.indexes.set(role, entries)
    return entries
  }
  async rows<T extends 'cards' | 'details'>(
    kind: T,
    ns: number[],
    signal?: AbortSignal,
  ): Promise<(T extends 'cards' ? Card : Paper)[]> {
    if (!ns.length) return []
    const index = await this.directory(kind, signal)
    const { page_size, records } = this.manifest
    const blocks = new Map<number, unknown[]>()
    const chunks = [...new Set(ns.map((n) => Math.floor(n / page_size)))]
    await pooled(chunks, 8, async (k) => {
      const entry = index[k]
      ensure(entry, 'ordinal')
      const data = await this.read(entry, signal)
      ensure(Array.isArray(data), kind)
      blocks.set(k, data)
    })
    return ns.map((n) => {
      ensure(Number.isInteger(n) && n >= 0 && n < records, 'ordinal')
      const v = blocks.get(Math.floor(n / page_size))![n % page_size]
      if (kind === 'cards') checkCard(v)
      else checkPaper(v)
      return v as T extends 'cards' ? Card : Paper
    })
  }
  async find(key: string, signal?: AbortSignal): Promise<number[]> {
    const [hash, entries] = await Promise.all([digest(key), this.directory('identifiers', signal)])
    const e = entries.find((e) => e.bucket === parseInt(hash.slice(0, 2), 16))
    if (!e) return []
    const bucket = await this.read(e, signal)
    ensure(isObject(bucket), 'keys')
    const v = known(bucket, key)
    if (v === undefined) return []
    const ids = Array.isArray(v) ? v : [v]
    ensure(
      ids.every((n) => safeInt(n) && n < this.manifest.records),
      'bucket',
    )
    return ids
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

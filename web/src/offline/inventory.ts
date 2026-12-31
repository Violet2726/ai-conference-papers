import { digest, readLimited } from '../../../contracts/bytes.ts'
import { readStatic } from '../../../paperdata/reader/snapshot.ts'
import { ensure, isObject, isPin } from '../../../contracts/catalog.ts'
import type { Pin } from '../../../contracts/catalog.ts'

export const base = new URL('.', globalThis.location.href).href
export const prefix = 'papers@' + base + '#'
const inventoryURL = base + 'offline.json'
const inventoryLimit = 12 << 20
const safe =
  /^(?:index\.html|catalog\.json|NOTICE\.txt|assets\/[\w.-]+|snapshots\/[a-f0-9]{64}\/(?:manifest\.json|(?:[\w-]+\/)+(?:[\w-]+\.json\.gz|p\d+-\d+\.bin)))$/
export type Asset = [path: string, hash: string, size: number]
export type Inventory = Pin & {
  version: string
  bytes: Uint8Array<ArrayBuffer>
  files: Map<string, Asset>
  size: number
  wasm: string
  packs: number
}

async function parse(bytes: Uint8Array<ArrayBuffer>): Promise<Inventory> {
  const index: unknown = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes))
  ensure(
    isObject(index) &&
      Array.isArray(index.files) &&
      isPin(index.snapshot) &&
      typeof index.release === 'string' &&
      index.release.length > 0 &&
      index.release.length <= 128 &&
      typeof index.packs === 'number' &&
      Number.isSafeInteger(index.packs) &&
      index.packs > 0,
    'offline index',
  )
  const { snapshot, release, packs } = index
  const folder = 'snapshots/' + snapshot + '/'
  const files = new Map<string, Asset>()
  let size = 0,
    wasm = ''
  for (const row of index.files) {
    ensure(Array.isArray(row) && row.length === 3, 'offline entry')
    const [path, hash, length] = row
    ensure(
      typeof path === 'string' &&
        safe.test(path) &&
        !path.includes('..') &&
        isPin(hash) &&
        Number.isSafeInteger(length) &&
        length > 0 &&
        length <= 16 << 20 &&
        !files.has(path),
      'offline entry',
    )
    if (path.startsWith('snapshots/')) ensure(path.startsWith(folder), 'mixed snapshots')
    if (path.endsWith('.wasm')) {
      ensure(!wasm && length <= 4 << 20, 'offline core')
      wasm = path
    }
    size += length
    files.set(path, [path, hash, length])
  }
  ensure(
    files.get(folder + 'manifest.json')?.[1] === snapshot &&
      files.has('index.html') &&
      files.has('catalog.json') &&
      files.has('NOTICE.txt') &&
      wasm,
    'missing files',
  )
  return { snapshot, release, packs, version: await digest(bytes), bytes, files, size, wasm }
}

export function matchesApp(index: Inventory, pin: Pin) {
  const source = document.querySelector<HTMLScriptElement>('script[type=module][src]')?.src
  return (
    pin.snapshot === index.snapshot &&
    pin.release === index.release &&
    !!source?.startsWith(base) &&
    index.files.has(source.slice(base.length))
  )
}

export async function siteInventory(signal: AbortSignal) {
  const { bytes } = await readStatic(new URL(inventoryURL), inventoryLimit, signal, 'no-store')
  return parse(bytes)
}

export async function localInventory(cache: Cache, version: string) {
  const entry = await cache.match(inventoryURL)
  ensure(entry?.body, 'missing offline inventory')
  const local = await parse(await readLimited(entry.body, inventoryLimit))
  ensure(local.version === version, 'offline inventory digest')
  return local
}

export async function remember(cache: Cache, index: Inventory) {
  // Not served by the worker. This is both the commit record and the trusted
  // file list for a completely disconnected integrity check.
  await cache.put(inventoryURL, new Response(index.bytes))
}

export async function savedFile(cache: Cache, [path, hash, size]: Asset) {
  const saved = await cache.match(base + path)
  if (!saved?.ok || !saved.body) return
  try {
    const data = await readLimited(saved.body, size)
    if (data.byteLength === size && (await digest(data)) === hash)
      return new Response(data, { headers: saved.headers })
  } catch {
    // A truncated, oversized or unreadable entry is never reused.
  }
}

export async function downloadFile(asset: Asset, version: string, signal: AbortSignal) {
  const [path, hash, size] = asset
  // An explicit installation bypasses the active worker. Ordinary reads
  // keep using the last committed copy even if this transfer is cancelled.
  const url = new URL(path, base)
  url.searchParams.set('install', version)
  const file = await readStatic(url, size, signal, 'no-store')
  ensure(file.bytes.byteLength === size && (await digest(file.bytes)) === hash, 'offline ' + path)
  const headers = new Headers()
  for (const key of [
    'Content-Type',
    'Content-Security-Policy',
    'Referrer-Policy',
    'X-Content-Type-Options',
  ]) {
    const v = file.headers.get(key)
    if (v) headers.set(key, v)
  }
  return new Response(file.bytes, { headers })
}

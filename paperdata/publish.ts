import { Core } from './reader/core.ts'
import { checkCard, checkPaper } from '../contracts/manifest.ts'
import { Store } from './reader/snapshot.ts'
import {
  readFile,
  realpath,
  stat,
  copyFile,
  mkdir,
  writeFile,
  mkdtemp,
  rename,
  rm,
} from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { dirname, join, relative, isAbsolute, resolve } from 'node:path'
import { createHash } from 'node:crypto'
import { gunzipSync } from 'node:zlib'

import { webRoles, checkManifest, directoryRoles } from '../contracts/manifest.ts'
import { pooled } from './reader/snapshot.ts'
import { ensure, isPin, isObject } from '../contracts/catalog.ts'
import type { Entry, Pin } from '../contracts/catalog.ts'
const readJSON = async (path: string): Promise<unknown> => JSON.parse(await readFile(path, 'utf8'))
export const hash = (buf: Buffer) => createHash('sha256').update(buf).digest('hex')
export function inside(root: string, p: string) {
  const rel = relative(root, p)
  ensure(!isAbsolute(rel) && rel !== '..' && !rel.startsWith('../') && !rel.startsWith('..\\'), 'anchor')
  return p
}
export const releaseRoot = join(import.meta.dirname, 'release')
export const releasePin = join(import.meta.dirname, 'pin.json')
export const wasm = join(
  import.meta.dirname,
  '../core/target/wasm32-unknown-unknown/release/confpapers_core.wasm',
)
export async function collect(source = releaseRoot, pinPath = releasePin) {
  const root = await realpath(source)
  const pin = await readJSON(pinPath)
  ensure(
    isObject(pin) && isPin(pin.snapshot) && typeof pin.release === 'string' && pin.release.length <= 128,
    'Invalid data pin',
  )
  const id: Pin = { release: pin.release, snapshot: pin.snapshot }
  const pathOf = async (name: string) => inside(root, await realpath(join(root, name)))
  const primary = await pathOf('manifest.json')
  const raw = await readFile(primary)
  ensure(raw.length < 4 * 1024 * 1024 && hash(raw) === id.snapshot, 'Pin does not match manifest')
  const m: unknown = JSON.parse(raw.toString('utf-8'))
  checkManifest(m, id)
  const files = new Map<string, { source: string; hash: string; size: number }>()
  files.set('manifest.json', { source: primary, hash: id.snapshot, size: raw.byteLength })
  const incoming = m.files.filter((f) => webRoles.has(f.role))
  const readEntry = async (e: Entry) => {
    ensure(!files.has(e.path), 'duplicate')
    const safe = await pathOf(e.path)
    ensure((await stat(safe)).size === e.bytes, 'Length ' + e.path)
    const buf = await readFile(safe)
    ensure(hash(buf) === e.sha256, 'Digest ' + e.path)
    const item: unknown = JSON.parse(
      gunzipSync(buf, { maxOutputLength: e.max_decoded_bytes }).toString('utf-8'),
    )
    ensure(
      (Array.isArray(item) ? item.length : isObject(item) ? Object.keys(item).length : -1) === e.records,
      e.path,
    )
    files.set(e.path, { source: safe, hash: e.sha256, size: e.bytes })
    return item
  }
  const parts: Entry[] = []
  const store = await Store.open(async (name) => new Uint8Array(await readFile(await pathOf(name))), id)
  const module = await WebAssembly.compile(new Uint8Array(await readFile(wasm)))
  const core = await Core.open(store, module)
  const packs = new Map<string, Entry[]>()
  for (const entry of incoming) {
    await readEntry(entry)
    const role = directoryRoles.find((k) => k === entry.role)
    if (role) {
      const rows = await core.request<Entry[]>({ op: 'directory', role })
      for (const part of rows) {
        ensure(part.pack && part.role === role, 'directory')
        const key = part.pack.path
        if (!packs.has(key)) packs.set(key, [])
        packs.get(key)!.push(part)
        parts.push(part)
      }
    }
  }
  ensure(new Set(parts.map((p) => p.path)).size === parts.length, 'overlapping blocks')
  await pooled(parts, 12, async (e) => {
    const block = await readEntry(e)
    if (e.role === 'cards' || e.role === 'details') {
      ensure(Array.isArray(block), e.path)
      for (const record of block) {
        if (e.role === 'cards') checkCard(record)
        else checkPaper(record)
      }
    }
  })
  return {
    files,
    packs,
    packVersion: core.packs,
    id,
    manifest: m,
    prefix: 'snapshots/' + id.snapshot + '/',
  }
}

async function copyCatalog(files: Awaited<ReturnType<typeof collect>>['files'], root: string) {
  const dirs = new Set([...files.keys()].map((k) => dirname(join(root, k))))
  for (const path of dirs) await mkdir(path, { recursive: true })
  await pooled([...files], 16, async ([name, f]) => {
    const dest = inside(root, resolve(root, name))
    await copyFile(f.source, dest)
    ensure(hash(await readFile(dest)) === f.hash, 'Stale build input: ' + name)
  })
}

// Publication contains each member once. Browser ranges and native offline
// installation address the same bytes and the same signed-off directory.
export async function publish(catalog: Awaited<ReturnType<typeof collect>>, output: string) {
  const root = inside(output, resolve(output, catalog.prefix))
  const { files, packs, prefix } = catalog
  const roots = new Map(files)
  for (const group of packs.values()) for (const item of group) roots.delete(item.path)
  await copyCatalog(roots, root)
  const list = [...roots].map(([name, f]) => [prefix + name, f.hash, f.size] as [string, string, number])
  const packed = await pooled(
    [...packs],
    5,
    async ([name, group]): Promise<[string, string, number]> => {
      const output = inside(root, resolve(root, name))
      await mkdir(dirname(output), { recursive: true })
      const bytes = Buffer.alloc(group[0]!.pack!.bytes)
      let pos = 0
      for (const block of group) {
        const part = await readFile(files.get(block.path)!.source)
        ensure(
          block.pack!.offset === pos && part.length === block.bytes && hash(part) === block.sha256,
          'member',
        )
        pos += part.copy(bytes, pos)
      }
      ensure(pos === bytes.length, 'incomplete pack')
      await writeFile(output, bytes)
      return [prefix + name, hash(bytes), bytes.length]
    },
  )
  await writeFile(
    join(output, 'catalog.json'),
    JSON.stringify({ ...catalog.id, packs: catalog.packVersion }) + '\n',
  )
  return [...list, ...packed]
}

// Build and verify before exposing either the pointer or its referenced bytes.
if (import.meta.main) {
  const destination = resolve(process.argv[2] || 'dist/catalog')
  if (existsSync(destination)) throw Error('Choose a new output directory: ' + destination)
  await mkdir(dirname(destination), { recursive: true })
  const temp = await mkdtemp(join(dirname(destination), '.catalog-'))
  try {
    const source = await collect()
    const files = await publish(source, temp)
    await rename(temp, destination)
    console.log(
      source.id.snapshot,
      source.manifest.records,
      'records',
      files.length,
      'files',
      destination,
    )
  } finally {
    await rm(temp, { recursive: true, force: true })
  }
}

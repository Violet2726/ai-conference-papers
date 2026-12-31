import { directoryRoles, webRoles } from '../../../contracts/manifest.ts'
import { Store } from '../../../paperdata/reader/snapshot.ts'
import { Engine } from '../data/engine.ts'
import { emptyQuery } from '../../../contracts/query.ts'
import { ensure, isObject } from '../../../contracts/catalog.ts'
import type { Entry } from '../../../contracts/catalog.ts'
import { base, type Inventory } from './inventory.ts'

// Exercise the candidate's own Wasm and data before making it visible. The
// currently open tab can have an older core, bundle and catalog.
export async function probe(cache: Cache, index: Inventory, signal: AbortSignal) {
  const { files, snapshot, release, packs } = index
  const folder = 'snapshots/' + snapshot + '/'
  async function resource(path: string) {
    const file = await cache.match(base + path)
    ensure(file?.ok && files.has(path), 'cached verification')
    return file
  }
  const pin: unknown = await (await resource('catalog.json')).json()
  ensure(
    isObject(pin) && pin.snapshot === snapshot && pin.release === release && pin.packs === packs,
    'offline data version',
  )
  const html = await (await resource('index.html')).text()
  const script = /<script\b[^>]*\bsrc="\.\/(assets\/[\w.-]+\.js)"/.exec(html)?.[1]
  ensure(script && files.has(script), 'offline entry script')
  const module = await WebAssembly.compile(await (await resource(index.wasm)).arrayBuffer())
  const store = await Store.open(
    async (path, limit, _signal, pack) => {
      const response = await resource(folder + (pack?.path ?? path))
      if (!pack) return new Uint8Array(await response.arrayBuffer())
      const blob = await response.blob()
      ensure(blob.size === pack.bytes, 'cached pack')
      return new Uint8Array(await blob.slice(pack.offset, pack.offset + limit).arrayBuffer())
    },
    { snapshot, release },
    signal,
  )
  const engine = new Engine(store, module)
  const core = await engine.core
  ensure(core.packs === packs, 'offline pack format')
  // A first search alone cannot reveal an omitted pack for another edition.
  for (const entry of store.manifest.files) {
    if (!webRoles.has(entry.role)) continue
    const item = files.get(folder + entry.path)
    ensure(item && item[1] === entry.sha256 && item[2] === entry.bytes, 'offline directory')
  }
  for (const role of directoryRoles) {
    const rows = await core.request<Entry[]>({ op: 'directory', role }, signal)
    for (const { pack } of rows)
      ensure(pack && files.get(folder + pack.path)?.[2] === pack.bytes, 'missing offline pack')
  }
  const page = await engine.search(
    { q: { ...emptyQuery(), include_inactive: true }, limit: 1, offset: 0 },
    signal,
  )
  ensure(page.total === store.manifest.records && page.hits[0], 'offline search')
  const hit = await engine.detail(page.hits[0].card.id, undefined, signal)
  ensure(hit.paper.title === page.hits[0].card.title, 'offline detail')
}

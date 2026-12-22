import { Store } from '../data/snapshot.ts'
import { Engine } from '../data/engine.ts'
import { emptyQuery } from '../data/query.ts'
import { ensure } from '../data/types.ts'
import type { CatalogInfo } from '../data/types.ts'

// A missing table or a bad decompression bound must stop installation before
// the service worker can see the new catalog.
export async function probe(cache: Cache, base: string, info: CatalogInfo, signal: AbortSignal) {
  const store = await Store.open(
    async (path) => {
      const response = await cache.match(base + 'snapshots/' + info.snapshot + '/' + path)
      ensure(response?.ok, 'cached verification')
      return new Uint8Array(await response.arrayBuffer())
    },
    info,
    signal,
  )
  const engine = new Engine(store)
  const page = await engine.search(
    { q: { ...emptyQuery(), include_inactive: true }, limit: 1, offset: 0 },
    signal,
  )
  ensure(page.total === info.records && page.hits[0], 'offline search')
  const hit = await engine.detail(page.hits[0].card.id, undefined, signal)
  ensure(hit.paper.title === page.hits[0].card.title, 'offline detail')
}

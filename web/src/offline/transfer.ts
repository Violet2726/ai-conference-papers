import { pooled } from '../../../paperdata/reader/snapshot.ts'
import { ensure, fail } from '../../../contracts/catalog.ts'
import { base, downloadFile, savedFile, type Asset, type Inventory } from './inventory.ts'

export type Existing = { index: Inventory; cache: Cache }
type Report = (bytes: number) => void

// Complete all pending cache writes before releasing the cross-tab lock.
// Cancelling a pool with Promise.all alone leaves writers running after a
// user has paused, removed, or already resumed the same release.
export async function transfer(
  index: Inventory,
  cache: Cache,
  signal: AbortSignal,
  report: Report,
  install?: { previous?: Existing },
) {
  const files = [...index.files.values()]
  const saved = new Set((await cache.keys()).map((k) => k.url))
  const reuse = new Map<string, Asset>()
  const previous = install?.previous
  if (install) {
    const size = await navigator.storage?.estimate?.()
    const needed = files.reduce(
      (n, e) => n + (saved.has(base + e[0]) ? 0 : e[2]),
      index.bytes.byteLength,
    )
    if (size?.quota && size.quota - (size.usage ?? 0) < needed) fail('NO_SPACE')
    // The same pack may live under a new snapshot path. Never reuse by
    // filename alone, even for a content-addressed asset.
    if (previous) {
      for (const file of previous.index.files.values())
        if (file[0].startsWith('snapshots/')) reuse.set(file[1], file)
    }
  }
  let completed = 0,
    done = 0
  const batch = new AbortController()
  const stop = () => batch.abort(signal.reason)
  signal.throwIfAborted()
  signal.addEventListener('abort', stop, { once: true })
  try {
    await pooled(files, 8, async (file) => {
      if (batch.signal.aborted) return
      try {
        const [path, hash, bytes] = file
        const url = base + path
        if (!saved.has(url) || !(await savedFile(cache, file))) {
          ensure(install, 'damaged offline file')
          let response: Response | undefined
          if (previous) {
            const old = path.startsWith('snapshots/') ? reuse.get(hash) : previous.index.files.get(path)
            if (old && old[1] === hash && old[2] === bytes)
              response = await savedFile(previous.cache, old)
          }
          response ??= await downloadFile(file, index.version, batch.signal)
          batch.signal.throwIfAborted()
          await cache.put(url, response)
        }
        done += bytes
        if (++completed % 4 === 0 || completed === files.length) report(done)
      } catch (error) {
        batch.abort(error)
      }
    })
    batch.signal.throwIfAborted()
  } finally {
    signal.removeEventListener('abort', stop)
  }
  const keys = new Set((await cache.keys()).map((k) => k.url))
  ensure(
    files.every(([p]) => keys.has(base + p)),
    'incomplete installation',
  )
}

import { ref, shallowRef } from 'vue'
import { digest, readStatic, pooled } from '../data/snapshot.ts'
import { isObject, isPin, ensure, fail, CatalogFailure } from '../data/types.ts'
import type { CatalogInfo } from '../data/types.ts'
import { t, issue } from '../ui/preferences.ts'

declare const __OFFLINE_BYTES__: number
const base = new URL('.', document.baseURI).href
const prefix = 'papers@' + base + '#'
const worker = base + 'offline.js'
export const downloadSize = __OFFLINE_BYTES__
export const supported =
  import.meta.env.PROD && 'serviceWorker' in navigator && 'caches' in window && !!navigator.locks
export const state = ref<'fresh' | 'downloading' | 'checking' | 'ready' | 'partial' | 'deleting'>(
  'fresh',
)
export const current = ref(0),
  total = ref(0)
export const progress = ref(0)
export const failure = shallowRef<unknown>()
let running: AbortController | undefined
let inspection = 0
const executable = (url: string) => url.split('?')[0] === worker
async function localCaches() {
  return (await caches.keys()).filter((k) => k.startsWith(prefix) && isPin(k.slice(prefix.length)))
}
export async function inspectLocal() {
  if (!supported || running || state.value === 'deleting') return
  const id = ++inspection
  try {
    const registration = await navigator.serviceWorker.getRegistration(base)
    const active = registration?.active?.scriptURL
    const available = await localCaches()
    if (id !== inspection) return
    state.value =
      active &&
      executable(active) &&
      available.includes(prefix + new URL(active).searchParams.get('release'))
        ? 'ready'
        : available.length
          ? 'partial'
          : 'fresh'
  } catch (e) {
    if (id === inspection) failure.value = e
  }
}
export function failureText(e: unknown) {
  if (e instanceof CatalogFailure) {
    if (e.code === 'NO_SPACE')
      return t('可用容量不足。请先腾出浏览器空间。', 'Insufficient space in this browser.')
    if (e.code === 'BUSY')
      return t('另一标签页正在管理离线资料。', 'Another tab is managing this installation.')
    if (e.code === 'OTHER_WORKER')
      return t(
        '此地址已由其他应用控制。请换用独立站点。',
        'Another app controls this address. Use a separate site.',
      )
    if (e.code === 'SNAPSHOT_MISMATCH')
      return t(
        '站点已有新版本，请刷新后再下载。',
        'A newer version is available. Reload before downloading.',
      )
    return issue(e)
  }
  return t(
    '本机空间、网络或浏览器权限不足。已完成部分可续传。',
    'Check space, connectivity and browser permissions. The partial download can be resumed.',
  )
}
type Asset = [string, string, number]
const safe =
  /^(?:index\.html|catalog\.json|NOTICE\.txt|assets\/[\w.-]+|snapshots\/[a-f0-9]{64}\/(?:manifest\.json|(?:[\w-]+\/)+[\w-]+\.json\.gz))$/
function resource(path: string, signal: AbortSignal, max: number) {
  return readStatic(new URL(path, base), max, signal, 'no-store')
}
async function inventory(info: CatalogInfo, signal: AbortSignal) {
  const { bytes } = await resource('offline.json', signal, 12 * 1024 * 1024)
  const index: unknown = JSON.parse(new TextDecoder().decode(bytes))
  ensure(
    isObject(index) &&
      Array.isArray(index.files) &&
      index.files.length > 0 &&
      isPin(index.snapshot) &&
      typeof index.release === 'string',
    'index',
  )
  if (index.snapshot !== info.snapshot || index.release !== info.release) fail('SNAPSHOT_MISMATCH')
  const names = new Set<string>()
  const files: Asset[] = index.files
  for (const row of files) {
    ensure(Array.isArray(row) && row.length === 3, 'offline entry')
    const [path, hash, size] = row
    ensure(
      typeof path === 'string' &&
        safe.test(path) &&
        !path.includes('..') &&
        isPin(hash) &&
        Number.isSafeInteger(size) &&
        size > 0 &&
        size <= 16 * 1024 * 1024 &&
        !names.has(path),
      'offline entry',
    )
    if (path.startsWith('snapshots/'))
      ensure(path.startsWith('snapshots/' + info.snapshot + '/'), 'wrong snapshot')
    names.add(path)
  }
  const source = document.querySelector<HTMLScriptElement>('script[type=module][src]')?.src
  if (!source || !source.startsWith(base) || !names.has(source.slice(base.length)))
    fail('SNAPSHOT_MISMATCH')
  ensure(
    names.has('index.html') && names.has('snapshots/' + info.snapshot + '/manifest.json'),
    'missing files',
  )
  return { files, version: await digest(bytes) }
}
// Only an explicit user action asks the serving origin for its inventory.
// The offline worker does not intercept offline.json. A match covers the
// application as well as the paper snapshot, and never modifies the cache.
export async function sameSiteVersion(info: CatalogInfo, signal: AbortSignal) {
  const active = (await navigator.serviceWorker.getRegistration(base))?.active?.scriptURL
  const installed = active && executable(active) && new URL(active).searchParams.get('release')
  ensure(isPin(installed), 'installation')
  try {
    return (await inventory(info, signal)).version === installed
  } catch (e) {
    if (e instanceof CatalogFailure && e.code === 'SNAPSHOT_MISMATCH') return false
    throw e
  }
}

async function exclusive(fn: () => Promise<void>) {
  await navigator.locks.request(prefix, { ifAvailable: true }, async (lock) => {
    if (!lock) fail('BUSY')
    const existing = await navigator.serviceWorker.getRegistration(base)
    const entry = existing?.active ?? existing?.waiting ?? existing?.installing
    if (entry && !executable(entry.scriptURL)) fail('OTHER_WORKER')
    await fn()
  })
}
async function activate(version: string) {
  const url = worker + '?release=' + version
  const sw = await navigator.serviceWorker.register(url, {
    scope: base,
    type: 'module',
    updateViaCache: 'none',
  })
  const item = sw.installing ?? sw.waiting ?? sw.active
  if (item?.scriptURL !== url) fail('DATA_INCOMPLETE', 'offline script')
  if (item.state !== 'activated')
    await new Promise<void>((resolve, reject) => {
      const finish = (error?: Error) => {
        clearTimeout(timer)
        item.removeEventListener('statechange', check)
        if (error) reject(error)
        else resolve()
      }
      const check = () => {
        if (item.state === 'activated') finish()
        else if (item.state === 'redundant') finish(new Error('Activation failed'))
      }
      const timer = setTimeout(() => finish(new Error('Activation timeout')), 18000)
      item.addEventListener('statechange', check)
      check()
    })
}
export async function install(info: CatalogInfo) {
  if (running || !supported || state.value === 'deleting') return
  inspection++
  running = new AbortController()
  const c = running
  failure.value = undefined
  current.value = total.value = progress.value = 0
  state.value = 'downloading'
  try {
    await exclusive(async () => {
      const { version, files } = await inventory(info, c.signal)
      const name = prefix + version
      total.value = files.reduce((n, e) => n + e[2], 0)
      const cache = await caches.open(name)
      const saved = new Set((await cache.keys()).map((k) => k.url))
      const size = await navigator.storage?.estimate?.()
      const needed = files.reduce((n, e) => n + (saved.has(base + e[0]) ? 0 : e[2]), 0)
      if (size?.quota && size.quota - (size.usage || 0) < needed) fail('NO_SPACE')
      let completed = 0,
        done = 0
      await pooled(files, 8, async ([path, hash, bytes]) => {
        c.signal.throwIfAborted()
        const url = base + path
        const old = saved.has(url) ? await cache.match(url) : undefined
        if (!old || (await digest(new Uint8Array(await old.arrayBuffer()))) !== hash) {
          let ok = false
          for (let i = 0; i < 2; i++) {
            try {
              const file = await resource(path, c.signal, bytes)
              ensure(
                file.bytes.byteLength === bytes && (await digest(file.bytes)) === hash,
                'offline ' + path,
              )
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
              c.signal.throwIfAborted()
              await cache.put(url, new Response(file.bytes, { headers }))
              ok = true
              break
            } catch (e) {
              if (i || c.signal.aborted || e instanceof DOMException) throw e
            }
          }
          ensure(ok, path)
        }
        done += bytes
        if (++completed % 10 === 0 || completed === files.length) {
          current.value = done
          progress.value = Math.floor((done * 100) / total.value)
        }
      })
      state.value = 'checking'
      const keys = new Set((await cache.keys()).map((k) => k.url))
      ensure(
        files.every(([p]) => keys.has(base + p)),
        'incomplete installation',
      )
      const { probe } = await import('./probe.ts')
      await probe(cache, base, info, c.signal)
      c.signal.throwIfAborted()
      await activate(version)
      state.value = 'ready'
    })
  } catch (e) {
    if (!c.signal.aborted) failure.value = e
    c.abort()
    state.value = 'partial'
  } finally {
    running = undefined
    await inspectLocal()
  }
}
export function stop() {
  running?.abort()
}
export async function clearOffline() {
  if (running || !supported || state.value === 'deleting') return
  inspection++
  state.value = 'deleting'
  failure.value = undefined
  try {
    await exclusive(async () => {
      const sw = await navigator.serviceWorker.getRegistration(base)
      if (sw && sw.scope === base && sw.active && executable(sw.active.scriptURL)) await sw.unregister()
      await Promise.all((await localCaches()).map((name) => caches.delete(name)))
    })
  } catch (e) {
    failure.value = e
  } finally {
    state.value = 'fresh'
    await inspectLocal()
  }
}

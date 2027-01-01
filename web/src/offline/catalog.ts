import { ref, shallowRef } from 'vue'
import { isPin, ensure, fail, CatalogFailure } from '../../../contracts/catalog.ts'
import type { Pin } from '../../../contracts/catalog.ts'
import { t, issue } from '../ui/preferences.ts'
import { base, prefix, localInventory, siteInventory, matchesApp, remember } from './inventory.ts'
import { transfer, type Existing } from './transfer.ts'

declare const __OFFLINE_BYTES__: number
declare const __CATALOG__: Pin
const worker = base + 'offline.js'
export const downloadSize = __OFFLINE_BYTES__
export const supported =
  import.meta.env.PROD && 'serviceWorker' in navigator && 'caches' in window && !!navigator.locks
export const state = ref<
  'fresh' | 'downloading' | 'checking' | 'ready' | 'damaged' | 'partial' | 'deleting'
>('fresh')
export const current = ref(0),
  total = ref(0),
  progress = ref(0)
export const failure = shallowRef<unknown>()
export const pending = ref(false),
  reload = ref(false),
  verified = ref(false)
let running: AbortController | undefined
let inspection = 0
let damaged: string | undefined, checked: string | undefined
const executable = (url: string) => url.split('?')[0] === worker
const controller = supported && navigator.serviceWorker.controller
if (controller && executable(controller.scriptURL)) {
  const script = document.querySelector<HTMLScriptElement>('script[type=module][src]')?.src
  controller.postMessage({ kind: 'papers-open', script })
}
async function localCaches() {
  return (await caches.keys()).filter((k) => k.startsWith(prefix) && isPin(k.slice(prefix.length)))
}
function releaseOf(script?: string) {
  if (!script || !executable(script)) return
  const params = new URL(script).searchParams
  const version = params.get('release')
  const prior = params.get('previous')
  if (isPin(version)) return { version, prior: isPin(prior) ? prior : undefined }
}
function occupant(sw?: ServiceWorkerRegistration) {
  return sw?.active ?? sw?.waiting ?? sw?.installing
}
async function activeCopy(activated?: ServiceWorkerRegistration) {
  // The registration that just fired "activated" is live. A fresh scope
  // lookup can still reflect the gap after unregister(). Never cache it
  // across operations or treat an old tab's controller as registration.
  const registration =
    activated?.active?.state === 'activated'
      ? activated
      : await navigator.serviceWorker.getRegistration(base)
  return registration?.scope === base ? releaseOf(registration.active?.scriptURL) : undefined
}
async function local(version: string): Promise<Existing> {
  ensure(await caches.has(prefix + version), 'missing installation')
  const cache = await caches.open(prefix + version)
  return { cache, index: await localInventory(cache, version) }
}
export async function inspectLocal(activated?: ServiceWorkerRegistration) {
  if (!supported || running || state.value === 'deleting') return
  const id = ++inspection
  try {
    const active = await activeCopy(activated)
    const available = await localCaches()
    let copy: Existing | undefined
    let complete = false
    if (active && available.includes(prefix + active.version)) {
      copy = await local(active.version).catch(() => undefined)
      if (copy) {
        const files = new Set((await copy.cache.keys()).map((k) => k.url))
        complete = [...copy.index.files.keys()].every((path) => files.has(base + path))
      }
    }
    if (id !== inspection) return
    pending.value =
      !!active &&
      available.some((key) => key !== prefix + active.version && key !== prefix + active.prior)
    reload.value = !!copy && !matchesApp(copy.index, __CATALOG__)
    verified.value = !!active && active.version === checked && complete
    state.value = active
      ? complete && damaged !== active.version
        ? 'ready'
        : 'damaged'
      : available.length
        ? 'partial'
        : 'fresh'
  } catch (e) {
    if (id === inspection) {
      failure.value = e
      if (state.value === 'downloading' || state.value === 'checking') state.value = 'partial'
    }
  }
}

// Only an explicit comparison contacts the origin. A disconnected file
// check below uses the committed inventory and the candidate module itself.
export async function sameSiteVersion(signal: AbortSignal) {
  const active = await activeCopy()
  ensure(active, 'installation')
  return (await siteInventory(signal)).version === active.version
}

export function failureText(e: unknown) {
  if (e instanceof DOMException && e.name === 'QuotaExceededError')
    return t('浏览器空间不足。请腾出空间后继续。', 'Free space in this browser before resuming.')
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
    if (e.code === 'UPDATE_NOT_ACTIVE')
      return t(
        '新版本未能启用。请稍后继续更新，已下载的文件会重新核验。',
        'The update could not be activated. Resume later to recheck the downloaded files.',
      )
    return issue(e)
  }
  return t(
    '本机空间、网络或浏览器权限不足。已完成部分可续传。',
    'Check space, connectivity and browser permissions. The partial download can be resumed.',
  )
}
async function exclusive(fn: () => Promise<void>) {
  await navigator.locks.request(prefix, { ifAvailable: true }, async (lock) => {
    if (!lock) fail('BUSY')
    const entry = occupant(await navigator.serviceWorker.getRegistration(base))
    if (entry && !executable(entry.scriptURL)) fail('OTHER_WORKER')
    await fn()
  })
}
async function activate(version: string, previous?: string) {
  const url =
    worker + '?release=' + version + (previous && previous !== version ? '&previous=' + previous : '')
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
  return sw
}

export async function install() {
  return run(false)
}
export async function verify() {
  return run(true)
}
async function run(checkOnly: boolean) {
  if (running || !supported || state.value === 'deleting') return
  inspection++
  const c = new AbortController()
  running = c
  const { signal } = c
  failure.value = undefined
  current.value = total.value = progress.value = 0
  verified.value = false
  checked = undefined
  state.value = checkOnly ? 'checking' : 'downloading'
  let checkingVersion: string | undefined
  let activated: ServiceWorkerRegistration | undefined
  try {
    await exclusive(async () => {
      const active = await activeCopy()
      // A tab can still have a controller after its registration disappears.
      // Its verified inventory can supply the user's explicit update, but
      // cannot prove that a future navigation will work offline.
      const tab = navigator.serviceWorker.controller
      const previous =
        active ?? (!checkOnly && tab?.state === 'activated' ? releaseOf(tab.scriptURL) : undefined)
      const old = previous ? await local(previous.version).catch(() => undefined) : undefined
      if (checkOnly) {
        if (old && !matchesApp(old.index, __CATALOG__)) fail('SNAPSHOT_MISMATCH')
        checkingVersion = active?.version
        ensure(old, 'offline inventory')
      }
      const index = checkOnly ? old!.index : await siteInventory(signal)
      if (!active && !matchesApp(index, __CATALOG__) && !(old && matchesApp(old.index, __CATALOG__)))
        fail('SNAPSHOT_MISMATCH')
      const { version } = index
      const cache = await caches.open(prefix + version)
      if (!checkOnly) {
        // Obsolete partial transfers never supersede a committed copy.
        for (const name of await localCaches())
          if (
            name !== prefix + version &&
            name !== prefix + previous?.version &&
            name !== prefix + previous?.prior
          )
            await caches.delete(name)
      }
      total.value = index.size
      await transfer(
        index,
        cache,
        signal,
        (bytes) => {
          current.value = bytes
          progress.value = Math.floor((bytes * 100) / index.size)
        },
        checkOnly ? undefined : old && old.index.version !== version ? { previous: old } : {},
      )
      state.value = 'checking'
      signal.throwIfAborted()
      if (checkOnly || version === active?.version) {
        // A local audit or in-place repair must work disconnected. A new
        // installation instead runs this same probe inside its own worker.
        const { probe } = await import('./probe.ts')
        await probe(cache, index, signal)
        signal.throwIfAborted()
        if (!checkOnly) await remember(cache, index)
      } else {
        await remember(cache, index)
        signal.throwIfAborted()
        try {
          activated = await activate(version, active?.version ?? old?.index.version)
        } catch (error) {
          // An activated tab or a registration identified the installed
          // release before transfer. A second scope lookup may now see a
          // different registration, and reading its inventory can fail
          // independently. Neither changes which operation just failed.
          if (!previous || previous.version === version) throw error
          // A rolling release can still serve the previous script. If
          // registration was lost, let that script validate and reclaim
          // its own copy. Never count this as a successful update.
          if (!active && old && !occupant(await navigator.serviceWorker.getRegistration(base)))
            activated = await activate(old.index.version, previous.prior)
          fail('UPDATE_NOT_ACTIVE')
        }
      }
      checked = version
      damaged = undefined
    })
  } catch (e) {
    if (!signal.aborted) {
      if (checkingVersion) damaged = checkingVersion
      failure.value = e
    }
  } finally {
    running = undefined
    await inspectLocal(activated)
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
    damaged = checked = undefined
    state.value = 'fresh'
    await inspectLocal()
  }
}

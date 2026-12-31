/// <reference lib="webworker" />
import { localInventory } from './inventory.ts'
import { probe } from './probe.ts'
import { ensure, isPin, type Pin } from '../../../contracts/catalog.ts'

declare const __CATALOG__: Pin
declare const __CORE_SHA__: string

// The installing worker belongs to the incoming release. It alone can
// validate a new engine protocol without involving the old tab's adapter.
// This worker never populates its cache from visits, credentials or responses.
const scope = self as unknown as ServiceWorkerGlobalScope
const root = scope.registration.scope
const params = new URL(scope.location.href).searchParams
const version = params.get('release')
const prior = params.get('previous')
const previous =
  prior && prior !== version && /^[0-9a-f]{64}$/.test(prior) ? 'papers@' + root + '#' + prior : undefined
const name = 'papers@' + root + '#' + version
const allowed =
  /^(?:index\.html|catalog\.json|NOTICE\.txt|assets\/[\w.-]+|snapshots\/[a-f0-9]{64}\/(?:manifest\.json|(?:[\w-]+\/)+(?:[\w-]+\.json\.gz|p\d+-\d+\.bin)))$/
scope.addEventListener('install', (event) => {
  event.waitUntil(
    (async () => {
      ensure(isPin(version) && (await caches.has(name)), 'missing installation')
      const cache = await caches.open(name)
      const index = await localInventory(cache, version)
      // A second publication can overtake a large or resumed download.
      // Never replace the active worker with one from another build.
      ensure(
        index.snapshot === __CATALOG__.snapshot &&
          index.release === __CATALOG__.release &&
          index.files.get(index.wasm)?.[1] === __CORE_SHA__,
        'offline release',
      )
      await probe(cache, index, new AbortController().signal)
      await scope.skipWaiting()
    })(),
  )
})
scope.addEventListener('activate', (event) => event.waitUntil(scope.clients.claim()))
// Old tabs may still import a fingerprinted chunk or open a paper from
// their original snapshot. Retire that copy only after a fresh app boot,
// with no other windows using the installation.
scope.addEventListener('message', (event) => {
  if (
    !previous ||
    event.data?.kind !== 'papers-open' ||
    !event.source ||
    !('id' in event.source) ||
    typeof event.data.script !== 'string'
  )
    return
  const clientID = event.source.id
  const script = event.data.script
  event.waitUntil(
    navigator.locks.request('papers@' + root + '#', async () => {
      if (
        scope.registration.active?.scriptURL !== scope.location.href ||
        !script.startsWith(root + 'assets/') ||
        !(await caches.match(script, { cacheName: name }))
      )
        return
      const tabs = await scope.clients.matchAll({ type: 'window', includeUncontrolled: true })
      if (tabs.some((tab) => tab.id !== clientID && tab.url.startsWith(root))) return
      await caches.delete(previous)
    }),
  )
})
scope.addEventListener('fetch', (event) => {
  const req = event.request
  if (
    req.method !== 'GET' ||
    !req.url.startsWith(root) ||
    req.headers.has('authorization') ||
    req.headers.has('x-provider-key')
  )
    return
  // Navigation requests may carry a fragment with the query. Never use it
  // as a cache key or let it affect the route to the static entry document.
  const url = new URL(req.url)
  if (url.search) return
  url.hash = ''
  const path = url.href.slice(root.length) || 'index.html'
  if (!allowed.test(path)) return
  const range = req.headers.get('range')
  if (range && !path.endsWith('.bin')) return
  event.respondWith(
    (async () => {
      let cached = await caches.match(root + path, { cacheName: name })
      if (!cached && previous && (path.startsWith('assets/') || path.startsWith('snapshots/')))
        cached = await caches.match(root + path, { cacheName: previous })
      if (cached && range) {
        const match = /^bytes=(\d+)-(\d+)$/.exec(range)
        const data = await cached.blob()
        const start = Number(match?.[1]),
          end = Number(match?.[2])
        if (!match || start > end || end >= data.size)
          return new Response(null, {
            status: 416,
            headers: { 'Content-Range': 'bytes */' + data.size },
          })
        return new Response(data.slice(start, end + 1), {
          status: 206,
          headers: {
            'Content-Type': 'application/octet-stream',
            'Content-Length': String(end - start + 1),
            'Content-Range': 'bytes ' + start + '-' + end + '/' + data.size,
          },
        })
      }
      if (cached) return cached
      // Removing the installation re-enables regular requests from already open tabs.
      if (!(await caches.has(name))) return fetch(req)
      return new Response('Offline file unavailable', {
        status: 503,
        headers: { 'content-type': 'text/plain' },
      })
    })(),
  )
})
export {}

/// <reference lib="webworker" />
// Registration is explicit and only follows a verified, complete local copy.
// This worker never populates its cache from visits, credentials or responses.
const scope = self as unknown as ServiceWorkerGlobalScope
const root = scope.registration.scope
const version = new URL(scope.location.href).searchParams.get('release')
const name = 'papers@' + root + '#' + version
const allowed =
  /^(?:index\.html|catalog\.json|NOTICE\.txt|assets\/[\w.-]+|snapshots\/[a-f0-9]{64}\/(?:manifest\.json|(?:[\w-]+\/)+[\w-]+\.json\.gz))$/
scope.addEventListener('install', (event) => {
  event.waitUntil(
    (async () => {
      if (
        !version ||
        !/^[0-9a-f]{64}$/.test(version) ||
        !(await caches.match(root + 'index.html', { cacheName: name }))
      )
        throw Error('Missing installation')
      await scope.skipWaiting()
    })(),
  )
})
scope.addEventListener('activate', (event) => event.waitUntil(scope.clients.claim()))
scope.addEventListener('fetch', (event) => {
  const req = event.request
  if (
    req.method !== 'GET' ||
    !req.url.startsWith(root) ||
    req.headers.has('authorization') ||
    req.headers.has('x-provider-key') ||
    req.headers.has('range')
  )
    return
  // Navigation requests may carry a fragment with the query. Never use it
  // as a cache key or let it affect the route to the static entry document.
  const url = new URL(req.url)
  url.hash = ''
  const path = url.href.slice(root.length) || 'index.html'
  if (!allowed.test(path)) return
  event.respondWith(
    (async () => {
      const cached = await caches.match(root + path, { cacheName: name })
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

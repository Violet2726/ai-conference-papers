import type { Pin } from '../../../contracts/catalog.ts'
import { CatalogFailure, fail } from '../../../contracts/catalog.ts'
import { Store, sameOriginReader } from '../../../paperdata/reader/snapshot.ts'
import { Engine } from './engine.ts'
import { Core } from '../../../paperdata/reader/core.ts'
import { dispatch } from './dispatch.ts'
import type { Request, Response } from './rpc.ts'

declare const __CATALOG__: Pin
let engine: Engine | undefined
const live = new Map<number, AbortController>()
const send = (msg: Response) => self.postMessage(msg)
self.onmessage = async ({ data: msg }: MessageEvent<Request>) => {
  const { id } = msg
  if (msg.method === 'cancel') {
    live.get(id)?.abort()
    return
  }
  const ctrl = new AbortController()
  live.set(id, ctrl)
  try {
    if (msg.method === 'init') {
      const base = new URL('snapshots/' + __CATALOG__.snapshot + '/', msg.data.base)
      const store = await Store.open(
        sameOriginReader(base.href, import.meta.env.PROD),
        __CATALOG__,
        ctrl.signal,
      )
      engine = new Engine(store)
    }
    if (!engine) fail('DATA_INCOMPLETE', 'worker not ready')
    const data = await dispatch(engine, msg, ctrl.signal, (progress, total) =>
      send({ id, progress, total }),
    )
    if (ctrl.signal.aborted) return
    if (msg.method === 'init') {
      try {
        send({ id, ok: true, data, module: await Core.module() })
      } catch (error) {
        if (!(error instanceof DOMException && error.name === 'DataCloneError')) throw error
        // Some browser contexts cannot clone modules between realms.
        send({ id, ok: true, data, module: null })
      }
    } else send({ id, ok: true, data })
  } catch (e) {
    if (ctrl.signal.aborted) return
    // The failed operation no longer needs its other in-flight blocks.
    ctrl.abort()
    send({
      id,
      ok: false,
      code: e instanceof CatalogFailure ? e.code : 'DATA_INCOMPLETE',
      error: e instanceof CatalogFailure ? e.message : 'unexpected',
    })
  } finally {
    live.delete(id)
  }
}

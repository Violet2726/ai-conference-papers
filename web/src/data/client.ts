import { CatalogFailure } from '../../../contracts/catalog.ts'
import { prepareLocal } from './local.ts'
import type { CatalogInfo } from '../../../contracts/catalog.ts'
import type { Task, Input, Output, Response } from './rpc.ts'

export type Options = {
  channel?: string
  signal?: AbortSignal
  progress?: (done: number, total: number) => void
}
type Pending = {
  channel: string
  resolve: (value: unknown) => void
  reject: (e: Error) => void
  dispose: () => void
  progress: Options['progress']
}
const cancelled = () => new DOMException('Superseded', 'AbortError')

/** One catalog worker. A failed request is never retried on the UI thread. */
export class BrowserCatalog {
  private worker?: Worker
  private ready?: Promise<CatalogInfo>
  private failed = false
  private seq = 0
  private pending = new Map<number, Pending>()
  private channels = new Map<string, number>()
  open(): Promise<CatalogInfo> {
    if (this.ready) return this.ready
    const w = new Worker(new URL('./worker.ts', import.meta.url), {
      type: 'module',
      name: 'paper-catalog',
    })
    this.worker = w
    w.onmessage = ({ data: msg }: MessageEvent<Response>) => {
      const req = this.pending.get(msg.id)
      if (!req) return
      if ('progress' in msg) {
        req.progress?.(msg.progress, msg.total)
        return
      }
      this.remove(msg.id)
      if (!msg.ok) req.reject(new CatalogFailure(msg.code, msg.error))
      else if (msg.module !== undefined) {
        const ready = () => req.resolve(msg.data)
        // The catalog stays usable with literal TeX if a second local read
        // is unavailable in a browser without module cloning.
        void prepareLocal(msg.module ?? undefined).then(ready, ready)
      } else req.resolve(msg.data)
    }
    const stop = () => {
      if (this.worker !== w) return
      w.terminate()
      delete this.worker
      delete this.ready
      for (const [id, r] of this.pending) {
        this.remove(id)
        r.reject(new CatalogFailure('WORKER_STOPPED'))
      }
      if (!this.failed) {
        this.failed = true
        this.open().catch(() => {})
      }
    }
    w.onerror = stop
    w.onmessageerror = stop
    this.ready = this.send('init', { base: document.baseURI }, {}).catch((e) => {
      if (this.worker === w) {
        delete this.ready
        delete this.worker
        w.terminate()
      }
      throw e
    })
    return this.ready
  }
  private remove(id: number) {
    const x = this.pending.get(id)
    if (!x) return
    if (this.channels.get(x.channel) === id) this.channels.delete(x.channel)
    this.pending.delete(id)
    x.dispose()
  }
  cancel(channel: string) {
    const id = this.channels.get(channel)
    if (id === undefined) return
    const r = this.pending.get(id)
    this.worker?.postMessage({ id, method: 'cancel' })
    this.remove(id)
    r?.reject(cancelled())
  }
  private send<K extends Task>(method: K, data: Input<K>, opts: Options): Promise<Output<K>> {
    const id = ++this.seq
    const channel = opts.channel ?? String(id)
    this.cancel(channel)
    return new Promise((resolve, reject) => {
      const abort = () => this.cancel(channel)
      if (opts.signal?.aborted) {
        reject(cancelled())
        return
      }
      this.channels.set(channel, id)
      this.pending.set(id, {
        channel,
        resolve: (v) => resolve(v as Output<K>),
        reject,
        dispose: () => opts.signal?.removeEventListener('abort', abort),
        progress: opts.progress,
      })
      opts.signal?.addEventListener('abort', abort, { once: true })
      try {
        if (!this.worker) throw new CatalogFailure('WORKER_STOPPED')
        // Worker inputs contain plain public JSON only, including when a view passed a reactive object.
        this.worker.postMessage({ method, id, data: JSON.parse(JSON.stringify(data)) })
      } catch (e) {
        this.remove(id)
        reject(e)
      }
    })
  }
  async call<K extends Exclude<Task, 'init'>>(
    method: K,
    data: Input<K>,
    opts: Options = {},
  ): Promise<Output<K>> {
    await this.open()
    return this.send(method, data, opts)
  }
}
export const catalog = new BrowserCatalog()

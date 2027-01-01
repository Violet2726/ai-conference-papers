import { digest } from '../../contracts/bytes.ts'
import { pooled, readStatic } from './snapshot.ts'
import type { Store } from './snapshot.ts'
import { CONTRACT, ensure, fail } from '../../contracts/catalog.ts'
import type { Entry, Paper } from '../../contracts/catalog.ts'
import type { Format } from '../../contracts/formats.ts'

declare const __CORE_SHA__: string

type ABI = {
  memory: WebAssembly.Memory
  acp_abi(): number
  acp_new(): number
  acp_reserve(session: number, size: number): number
  acp_run(session: number, commandSize: number): number
  acp_output(session: number): number
  acp_free(session: number): void
}
type Result<T> =
  | { result: T }
  | { need: Entry[] }
  | { code: string; details: { reason?: string; field?: string; role?: string } }

const encode = new TextEncoder()
const decode = new TextDecoder('utf-8', { fatal: true })
const json = (value: unknown) => encode.encode(JSON.stringify(value))
const empty = new Uint8Array(0)

let compiled: Promise<WebAssembly.Module> | undefined
async function compile() {
  const url = new URL(
    '../../core/target/wasm32-unknown-unknown/release/confpapers_core.wasm',
    import.meta.url,
  )
  if (url.protocol === 'file:' && typeof process !== 'undefined') {
    const fs = process.getBuiltinModule('node:fs')
    return WebAssembly.compile(new Uint8Array(await fs.promises.readFile(url)))
  }
  const { bytes } = await readStatic(url, 4 << 20)
  ensure((await digest(bytes)) === __CORE_SHA__, 'core')
  return WebAssembly.compile(bytes)
}

// One instance per catalog. Only catalog blocks named by verified directories
// cross the network. The WebAssembly module has no host imports or I/O.
export class Core {
  private readonly api: ABI
  readonly packs: number
  private readonly handle: number
  private readonly store: Store | undefined

  private constructor(module: WebAssembly.Module, store?: Store) {
    const api = new WebAssembly.Instance(module).exports as ABI
    if (api.acp_abi() !== 2) fail('CONTRACT_UNSUPPORTED')
    this.api = api
    this.store = store
    this.handle = api.acp_new()
    const version = this.scalar<{ contract: number; packs: number }>({ op: 'version' })
    this.packs = version.packs
    if (version.contract !== CONTRACT) fail('CONTRACT_UNSUPPORTED')
    if (store)
      this.scalar(
        { op: 'open', snapshot: store.pin.snapshot, synthetic: store.manifest.synthetic },
        store.manifestBytes,
      )
  }

  // A same-origin worker can structured-clone a verified module. Its linear
  // memory and paper data remain in the worker. Offline probes with their own
  // version pass a module to open() directly and never replace this binding.
  static module(verified?: WebAssembly.Module) {
    if (verified) compiled ??= Promise.resolve(verified)
    compiled ??= compile().catch((error) => {
      compiled = undefined
      throw error
    })
    return compiled
  }

  static local(module: WebAssembly.Module) {
    return new Core(module)
  }

  static async open(store?: Store, module?: WebAssembly.Module) {
    return new Core(module ?? (await Core.module()), store)
  }

  private invoke<T>(request: Uint8Array, body: Uint8Array): Result<T> {
    const { api, handle } = this
    const p = api.acp_reserve(handle, request.length + body.length)
    if (!p) fail('INVALID_ARGUMENT', 'payload')
    // Any allocation can grow memory and detach an existing view.
    const input = new Uint8Array(api.memory.buffer, p, request.length + body.length)
    input.set(request)
    input.set(body, request.length)
    const length = api.acp_run(handle, request.length)
    ensure(length > 0, 'response')
    const output = new Uint8Array(api.memory.buffer, api.acp_output(handle), length)
    const reply: Result<T> = JSON.parse(decode.decode(output))
    if ('code' in reply) {
      const { reason, field, role } = reply.details
      fail(reply.code, [reason ?? role, field].filter(Boolean).join(':'))
    }
    return reply
  }

  scalar<T>(command: object, body: Uint8Array = empty): T {
    const reply = this.invoke<T>(json(command), body)
    if ('result' in reply) return reply.result
    return fail('DATA_INCOMPLETE')
  }

  async request<T>(command: object, signal?: AbortSignal, payload?: unknown): Promise<T> {
    const request = json(command)
    const body = payload === undefined ? empty : json(payload)
    const store = this.store
    for (;;) {
      signal?.throwIfAborted()
      const reply = this.invoke<T>(request, body)
      if ('result' in reply) return reply.result
      if (!store || !('need' in reply) || !reply.need.length) fail('DATA_INCOMPLETE')
      await pooled(reply.need, 8, async (block) => {
        const bytes = await store.raw(block, signal)
        signal?.throwIfAborted()
        this.scalar({ op: 'feed', path: block.path }, bytes)
      })
    }
  }

  format(records: Paper[], format: Format | 'plain', offset = 0, end = true) {
    return this.scalar<string>({ op: 'format', format, offset, start: offset === 0, end }, json(records))
  }
}

import { Core } from '../../../paperdata/reader/core.ts'

// The worker owns the catalog. Share its verified module, but allocate
// a separate instance lazily for synchronous, network-free operations.
let module: WebAssembly.Module | undefined
let session: Core | undefined

export async function prepareLocal(verified?: WebAssembly.Module) {
  module ??= await Core.module(verified)
}

export function localCore() {
  if (module) return (session ??= Core.local(module))
}

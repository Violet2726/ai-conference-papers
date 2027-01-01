import { Core } from '../../../paperdata/reader/core.ts'

// Only the verified compiled module is shared with the catalog worker.
// Allocate a separate instance lazily, without a catalog or any network I/O.
let module: WebAssembly.Module | undefined
let session: Core | undefined
export async function prepareMath(verified?: WebAssembly.Module) {
  module ??= await Core.module(verified)
}

type Range = { start_utf16: number; end_utf16: number; display: boolean; latex: string }
export type Formula = { index: number; end: number; display: boolean; body: string; latex: string }

export function* mathSpans(text: string): Generator<Formula> {
  if (!module || text.length > 100000 || !/\$|\\[[(]/.test(text)) return
  // A JS slice can end between a surrogate pair. Never replace its bytes
  // or attempt to deserialize an invalid Unicode scalar in the renderer.
  if (/[\ud800-\udfff]/u.test(text)) return
  const core = (session ??= Core.local(module))
  const spans = core.scalar<Range[]>({ op: 'math_spans', text })
  for (const { start_utf16: index, end_utf16: end, display, latex } of spans) {
    const delimiter = !display && text[index] === '$' ? 1 : 2
    yield { index, end, display, body: text.slice(index + delimiter, end - delimiter), latex }
  }
}

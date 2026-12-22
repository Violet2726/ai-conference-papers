import type { Engine } from './engine.ts'
import type { Request, Output, Task } from './rpc.ts'
import { pooled } from './snapshot.ts'
import { startOutput, endOutput, formatRows } from './formats.ts'
import { fail } from './types.ts'

export async function dispatch(
  engine: Engine,
  msg: Exclude<Request, { method: 'cancel' }>,
  signal: AbortSignal,
  progress: (n: number, total: number) => void,
): Promise<Output<Task>> {
  switch (msg.method) {
    case 'init': {
      const { manifest: m, pin } = engine.store
      return {
        release: m.release,
        contract: m.contract,
        editions: m.editions,
        observed_on: m.observed_on,
        page_size: m.page_size,
        records: m.records,
        synthetic: m.synthetic,
        snapshot: pin.snapshot,
      }
    }
    case 'page':
      return engine.search(msg.data, signal)
    case 'detail':
      return engine.detail(msg.data.id, msg.data.q, signal)
    case 'reviewHits':
      return engine.reviewHits(msg.data.ids, msg.data.q, signal)
    case 'papers':
      return pooled(msg.data.ids, 6, async (id) => (await engine.detail(id, undefined, signal)).paper)
    case 'review':
      return engine.review(msg.data, signal)
    case 'export': {
      const { format, q, ids } = msg.data
      const parts: BlobPart[] = [startOutput(format)]
      let count = 0,
        total = 0
      do {
        signal.throwIfAborted()
        const chunk = ids
          ? {
              total: ids.length,
              items: await pooled(
                ids.slice(count, count + 64),
                6,
                async (id) => (await engine.detail(id, undefined, signal)).paper,
              ),
            }
          : await engine.exportPage(q, count, 128, signal)
        total = chunk.total
        if (total > count && !chunk.items.length) fail('DATA_INCOMPLETE')
        parts.push(new Blob([formatRows(chunk.items, format, count)]))
        count += chunk.items.length
        progress(count, total)
      } while (count < total)
      signal.throwIfAborted()
      parts.push(endOutput(format))
      return {
        count,
        file: new Blob(parts, {
          type:
            format === 'csv'
              ? 'text/csv;charset=utf-8'
              : format === 'csl-json'
                ? 'application/json'
                : 'text/plain;charset=utf-8',
        }),
      }
    }
  }
}

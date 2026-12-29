import { handleCallback } from '@vercel/queue'
import { advance } from '../server/runner.ts'
import type { Wake } from '../server/queue.ts'

export default {
  fetch: handleCallback<Wake>(
    async (message, meta) => {
      try {
        await advance(message, meta.deliveryCount)
      } catch {
        // Never attach SDK exceptions, signed URLs or task bodies to queue traces.
        throw new Error('JOB_OBSERVATION_FAILED')
      }
    },
    { retry: (_error, meta) => ({ afterSeconds: Math.min(120, 2 ** Math.min(7, meta.deliveryCount)) }) },
  ),
}

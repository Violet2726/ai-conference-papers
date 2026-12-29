import { handleCallback } from '@vercel/queue'
import { advance } from '../server/runner.ts'
import { fault, report } from '../server/http.ts'
import { recoverOverdue, type Wake } from '../server/queue.ts'

type Sweep = { name: 'recover-paper-jobs'; executionId: string }
export default {
  fetch: handleCallback<Wake | Sweep>(
    async (message, meta) => {
      try {
        if ('name' in message) {
          if (message.name === 'recover-paper-jobs' && message.executionId) await recoverOverdue()
          return
        }
        await advance(message, meta.deliveryCount)
      } catch (e) {
        report('worker.retry', { code: fault(e), delivery: meta.deliveryCount }, 'warn')
        throw new Error('JOB_OBSERVATION_FAILED')
      }
    },
    { retry: (_error, meta) => ({ afterSeconds: Math.min(120, 2 ** Math.min(7, meta.deliveryCount)) }) },
  ),
}

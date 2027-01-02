import { send } from '@vercel/queue'
import { waitUntil } from '@vercel/functions'
import { setTimeout as delay } from 'node:timers/promises'
import { database } from './db.ts'
import { expireOriginals } from './originals.ts'
import { retryRemovals } from './removals.ts'
import { fault, report } from './http.ts'

export type Wake = { id: string; tick: number }
export type Publish = (message: Wake, delay: number) => Promise<void>
export const publish: Publish = async (message, seconds) => {
  await send('paper-jobs', message, { delaySeconds: seconds, retentionSeconds: 604800 })
}

// Wake-ups are hints. The committed job row owns the deadline and the generation.
// Retrying an uncertain send is safe because the worker locks and compares the tick.
async function deliver(message: Wake, seconds: number, enqueue: Publish, attempt: number) {
  try {
    await enqueue(message, seconds)
    if (attempt > 1) report('queue.recovered', { job: message.id, tick: message.tick, attempt })
    return true
  } catch (e) {
    report('queue.deferred', { job: message.id, tick: message.tick, code: fault(e), attempt }, 'warn')
    return false
  }
}
export async function notify(message: Wake, seconds: number, enqueue: Publish = publish) {
  const start = Date.now()
  if (await deliver(message, seconds, enqueue, 1)) return
  if (enqueue !== publish) return
  waitUntil(
    (async () => {
      let attempt = 1
      for (const ms of [1000, 3000, 10000, 30000]) {
        await delay(ms)
        const remaining = Math.max(0, seconds - Math.floor((Date.now() - start) / 1000))
        if (await deliver(message, remaining, enqueue, ++attempt)) return
      }
    })(),
  )
}

// The same queue receives an independent scheduled wake. This covers a crash
// between commit and send, expired deliveries and a prolonged queue outage.
export async function recoverOverdue(enqueue: Publish = publish) {
  const due = await database()<Wake[]>`with expired as (
    delete from files where kind='checkpoint' and path is null and expires_at<=now()
  ) update jobs set wake_at=now() where id in (
    select id from jobs where wake_at < now()-interval '90 seconds'
     and status in ('queued','running','cancelling')
    order by wake_at for update skip locked limit 50
  ) returning id,tick`
  let failed = 0
  for (let i = 0; i < due.length; i += 5) {
    const result = await Promise.all(due.slice(i, i + 5).map((m) => deliver(m, 0, enqueue, 1)))
    for (const [offset, ok] of result.entries()) {
      if (ok) continue
      failed++
      const m = due[i + offset]!
      await database()`update jobs set wake_at=now()-interval '2 minutes'
        where id=${m.id} and tick=${m.tick} and wake_at is not null`
    }
  }
  if (due.length) report('queue.reconciled', { calls: due.length })
  await retryRemovals()
  await expireOriginals()
  if (failed) throw Error('QUEUE_DEFERRED')
  return due.length
}

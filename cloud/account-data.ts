import { queueRemovals, removeCommitted } from './removals.ts'
import { database, lockAccount } from './db.ts'
import { requireThat, report, fault } from './http.ts'
import type { Account } from './auth.ts'

// Export a consistent account snapshot without provider secrets, storage
// capabilities, outbox keys or private execution state. Binary files use the
// authenticated Downloads actions and never pass through a Function body.
export function exportRecords(account: Account, request?: AbortSignal) {
  const owner = account.id
  const encoder = new TextEncoder()
  // Await the consumer before advancing the database cursor. An unread
  // download must neither buffer the whole library nor hold a pool slot
  // indefinitely. Match the download deadline used by the client.
  const timeout = AbortSignal.timeout(180_000)
  const signal = request ? AbortSignal.any([request, timeout]) : timeout
  let controller!: TransformStreamDefaultController<Uint8Array>
  const { readable, writable } = new TransformStream<Uint8Array, Uint8Array>({
    start(c) {
      controller = c
    },
  })
  const writer = writable.getWriter()
  const send = (s: string) => writer.write(encoder.encode(s))
  // Aborting the writer alone can wait on a stalled transform. Error both
  // ends so a pending write also unwinds the transaction on disconnect.
  const stop = () => controller.error(new Error('EXPORT_FAILED'))
  async function write() {
    if (signal.aborted) return stop()
    signal.addEventListener('abort', stop, { once: true })
    try {
      await database().begin('isolation level repeatable read read only', async (tx) => {
        const [user] = await tx`select email,name,preferences,created_at from accounts where id=${owner}`
        requireThat(user, 'CLOUD_SIGN_IN', 401)
        await send('{"account":' + JSON.stringify(user))
        const sections = [
          [
            'library',
            tx`select collection,key,value from library where owner=${owner} and value is not null order by revision`,
          ],
          [
            'models',
            tx`select label,profile,version,is_default,secret is not null as has_key from models where owner=${owner} order by id`,
          ],
          ['tasks', tx`select task from jobs where owner=${owner} order by created_at,id`],
          [
            'files',
            tx`select id,job,kind,bytes,sha256,pages,label,origin,expires_at from files where owner=${owner} and kind<>'checkpoint' order by created_at,id`,
          ],
        ] as const
        for (const [key, rows] of sections) {
          await send(',"' + key + '":[')
          let first = true
          for await (const batch of rows.cursor(8)) {
            for (const row of batch) {
              await send((first ? '' : ',') + JSON.stringify(key === 'tasks' ? row.task : row))
              first = false
            }
          }
          await send(']')
        }
      })
      await send('}')
      await writer.close()
    } catch (e) {
      if (!signal.aborted && writer.desiredSize !== null)
        report('export.failed', { code: fault(e) }, 'error')
      stop()
    } finally {
      signal.removeEventListener('abort', stop)
    }
  }
  void write()
  return new Response(readable, {
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'private, no-store',
      'Content-Disposition': 'attachment; filename="papers-account.json"',
      'X-Content-Type-Options': 'nosniff',
      'Referrer-Policy': 'no-referrer',
      'Cross-Origin-Resource-Policy': 'same-origin',
    },
  })
}

export async function eraseRecords(owner: string, revision: number, revoke: () => Promise<void>) {
  const paths = await database().begin(async (tx) => {
    // A device may commit an edit after the last browser sync. Check
    // the same revision protected by the library's write lock.
    requireThat((await lockAccount(tx, owner)) === revision, 'LIBRARY_CHANGED', 409)
    const [busy] =
      await tx`select 1 from jobs where owner=${owner} and status in ('queued','running','cancelling') limit 1`
    requireThat(!busy, 'CLOUD_BUSY', 409)
    const files = await tx`select path from files where owner=${owner} and path is not null for update`
    await revoke()
    await tx`delete from accounts where id=${owner}`
    return queueRemovals(
      tx,
      owner,
      files.map((f) => f.path),
    )
  })
  await removeCommitted(paths)
}

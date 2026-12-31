import { del } from '@vercel/blob'
import { database, lockAccount } from './db.ts'
import { requireThat, report, fault } from './http.ts'
import type { Account } from './auth.ts'

// Export a consistent account snapshot without provider secrets, storage
// capabilities, outbox keys or private execution state. Binary files use the
// authenticated Downloads actions and never pass through a Function body.
export function exportRecords(account: Account) {
  const owner = account.id
  const encoder = new TextEncoder()
  const stream = new ReadableStream<Uint8Array>({
    async start(controller) {
      const send = (s: string) => controller.enqueue(encoder.encode(s))
      try {
        await database().begin('isolation level repeatable read read only', async (tx) => {
          const [user] =
            await tx`select email,name,preferences,created_at from accounts where id=${owner}`
          requireThat(user, 'CLOUD_SIGN_IN', 401)
          send('{"account":' + JSON.stringify(user))
          const sections = [
            [
              'library',
              tx`select collection,key,value from library where owner=${owner} and value is not null order by revision`,
            ],
            [
              'models',
              tx`select label,profile,version,is_default,secret is not null as has_key from models where owner=${owner}`,
            ],
            ['tasks', tx`select task from jobs where owner=${owner} order by created_at`],
            [
              'files',
              tx`select id,job,kind,bytes,sha256,pages,label,origin,expires_at from files where owner=${owner} and kind<>'checkpoint' order by created_at`,
            ],
          ] as const
          for (const [key, rows] of sections) {
            send(',"' + key + '":[')
            let first = true
            for await (const batch of rows.cursor(32)) {
              for (const row of batch) {
                send((first ? '' : ',') + JSON.stringify(key === 'tasks' ? row.task : row))
                first = false
              }
            }
            send(']')
          }
        })
        send('}')
        controller.close()
      } catch (e) {
        report('export.failed', { code: fault(e) }, 'error')
        controller.error(new Error('EXPORT_FAILED'))
      }
    },
  })
  return new Response(stream, {
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'private, no-store',
      'Content-Disposition': 'attachment; filename="papers-account.json"',
      'X-Content-Type-Options': 'nosniff',
    },
  })
}

export async function eraseRecords(owner: string, revoke: () => Promise<void>) {
  await database().begin(async (tx) => {
    await lockAccount(tx, owner)
    const [busy] =
      await tx`select 1 from jobs where owner=${owner} and status in ('queued','running','cancelling') limit 1`
    requireThat(!busy, 'CLOUD_BUSY', 409)
    const files = await tx`select path from files where owner=${owner} and path is not null for update`
    const paths = [...new Set<string>(files.map((f) => f.path))]
    for (let i = 0; i < paths.length; i += 100) await del(paths.slice(i, i + 100))
    await revoke()
    await tx`delete from accounts where id=${owner}`
  })
}

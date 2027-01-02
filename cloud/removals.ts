import { del } from '@vercel/blob'
import { database, type Tx } from './db.ts'
import { fault, report, requireThat } from './http.ts'

// Call after detaching references, in the same transaction. Object names
// belong to one immutable upload or attempt. Changes to original leases
// are serialized by lockSources. A surviving lease always wins.
export async function queueRemovals(tx: Tx, owner: string, candidates: string[]) {
  if (!candidates.length) return []
  requireThat(
    candidates.every((path) => path.startsWith(`papers/${owner}/`)),
    'INVALID_RESULT',
    503,
  )
  const rows = await tx<{ path: string }[]>`insert into pending_file_deletions(path)
    select distinct candidate from unnest(${candidates}::text[]) candidate
    where not exists(select from files f where f.owner=${owner} and f.path=candidate)
    on conflict do nothing returning path`
  return rows.map((row) => row.path)
}

// Only run after COMMIT. A lost acknowledgement, partial Blob deletion or
// process exit leaves the receipt for the next scheduled reconciliation.
// No account locks or database connections are held across storage I/O.
export async function removeCommitted(paths: string[]) {
  if (!paths.length) return
  const abortSignal = AbortSignal.timeout(15000)
  try {
    for (let i = 0; i < paths.length; i += 100) {
      abortSignal.throwIfAborted()
      const batch = paths.slice(i, i + 100)
      await del(batch, { abortSignal })
      await database()`delete from pending_file_deletions where path=any(${batch}::text[])`
    }
  } catch (e) {
    report('file.cleanup_deferred', { code: fault(e) }, 'warn')
  }
}

export async function retryRemovals() {
  const rows = await database()<{ path: string }[]>`update pending_file_deletions
    set retry_at=now()+interval '5 minutes' where path in (
      select path from pending_file_deletions where retry_at<=now()
      order by retry_at,path limit 100 for update skip locked
    ) returning path`
  await removeCommitted(rows.map((row) => row.path))
}

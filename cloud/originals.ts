import { del, head } from '@vercel/blob'
import { database, type Tx } from './db.ts'
import { fault, report } from './http.ts'
import { fileExpiry, verifyFile, type FileInfo } from './storage.ts'

// An immutable object can outlive the job that first acquired it. Serialize
// changes to its references, including the last-reference deletion. This lock
// is independent of account/profile locks; workers already own their job row.
async function lockSources(tx: Tx, owner: string) {
  await tx`select pg_advisory_xact_lock(hashtextextended(${owner}::text, 7241))`
}

type SourceJob = { id: string; owner: string; paper: string; snapshot: string }

// A hint only. The publisher is still fetched and hashed on a fresh request.
export async function canShare(tx: Tx, owner: string, paper: string) {
  const rows = await tx`select 1 from files f join jobs j on (j.owner,j.id)=(f.owner,f.job)
    where j.owner=${owner} and j.paper=${paper} and j.status in ('succeeded','failed')
      and f.kind='original' and f.sha256=j.task->>'source_sha256' and (f.expires_at is null or f.expires_at>now()) limit 1`
  return !!rows.length
}

// Return the proposed logical expiry only after confirming both physical
// lifetime and content. A retained object has no storage deadline.
export async function verifiedLease(file: { path: string; expires_at: Date | null }, info: FileInfo) {
  const signal = AbortSignal.timeout(8000)
  const until = file.expires_at ? (await head(file.path, { abortSignal: signal })).expiresAt : null
  if (file.expires_at && (!until || !Number.isFinite(until.getTime()) || until < fileExpiry())) return
  await verifyFile(file.path, info, signal)
  const expiry = fileExpiry()
  if (until && until < expiry) return
  return expiry
}

export async function attachOriginal(tx: Tx, job: SourceJob, info: FileInfo) {
  const { owner, id, paper, snapshot } = job
  const [own] =
    await tx`select sha256,bytes from files where owner=${owner} and job=${id} and kind='original'`
  if (own) return own.sha256 === info.sha256 && own.bytes === info.bytes
  const [file] = await tx`select f.path,f.id,f.pages,f.expires_at from files f join jobs j
    on (j.owner,j.id)=(f.owner,f.job)
    where f.owner=${owner} and f.kind='original' and j.paper=${paper} and j.status in ('succeeded','failed')
      and j.request#>>'{source,snapshot}'=${snapshot} and j.task->>'source_sha256'=f.sha256
      and f.sha256=${info.sha256} and f.bytes=${info.bytes}
      and (f.expires_at is null or f.expires_at>now())
    order by f.expires_at desc nulls first, f.created_at desc limit 1`
  if (!file) return false

  const expiry = await verifiedLease({ path: file.path, expires_at: file.expires_at }, info)
  if (!expiry) return false
  await lockSources(tx, owner)
  // A concurrent deletion or expiry while checking the object is a miss.
  const hit = await tx`insert into files(owner,job,kind,path,sha256,bytes,pages,expires_at)
    select owner,${id},'original',path,sha256,bytes,pages,${expiry}
      from files where owner=${owner} and id=${file.id} and kind='original' and path=${file.path}
        and sha256=${info.sha256} and bytes=${info.bytes}
        and (expires_at is null or expires_at>clock_timestamp()) returning id`
  return hit.length === 1
}

// The caller removes the job in this same transaction. Never hand a shared
// pathname to del(), even when both jobs are deleted concurrently.
export async function deletablePaths(tx: Tx, owner: string, id: string) {
  await lockSources(tx, owner)
  const rows = await tx<{ path: string }[]>`select f.path from files f
    where owner=${owner} and job=${id} and path is not null and
      (kind<>'original' or not exists(select from files s where s.owner=f.owner
        and s.kind='original' and s.path=f.path and s.job<>f.job))`
  return rows.map((f) => f.path)
}

// A permanent copy may still be on loan when its last saved job is removed.
// Its remaining leases expire independently. Retain the cleanup record if
// storage is unavailable. No listing or scan of the object store is needed.
export async function expireOriginals() {
  const candidates = await database()<{ owner: string }[]>`select distinct owner from files
    where kind='original' and expires_at<=now() limit 32`
  for (const { owner } of candidates) {
    try {
      await database().begin(async (tx) => {
        await lockSources(tx, owner)
        const removed = await tx<{ path: string }[]>`delete from files f where f.id in
          (select s.id from files s join jobs j on j.id=s.job
            where s.owner=${owner} and s.kind='original' and s.expires_at<=now()
              and j.status not in ('queued','running','cancelling')
            order by s.expires_at limit 100 for update of j skip locked) returning path`
        if (!removed.length) return
        const paths = [...new Set(removed.map((f) => f.path))]
        const held = await tx`select path from files where owner=${owner} and kind='original'
          and path=any(${paths}::text[])`
        const unused = paths.filter((path) => !held.some((f) => f.path === path))
        if (unused.length) await del(unused)
      })
    } catch (e) {
      report('original.cleanup', { code: fault(e) }, 'warn')
    }
  }
}

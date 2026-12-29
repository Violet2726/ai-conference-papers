import { isDeepStrictEqual } from 'node:util'
import { validateRecord } from '../src/library/backup.ts'
import { isId, isPin, isObject } from '../src/data/types.ts'
import type { Edit, Remote, SyncResult } from '../src/library/sync-types.ts'
import { database, lockAccount } from './db.ts'
import { Problem, requireThat, uuid } from './http.ts'

const revision = (v: unknown): v is number => Number.isSafeInteger(v) && Number(v) >= 0
async function changes(raw: unknown) {
  requireThat(Array.isArray(raw) && raw.length <= 100)
  const keys = new Set<string>(),
    mutations = new Set<string>()
  const edits: Edit[] = []
  for (const row of raw) {
    requireThat(isObject(row))
    const { table, key, base, mutation } = row
    requireThat(
      (table === 'papers' || table === 'queries' || table === 'translations') &&
        typeof key === 'string' &&
        (table === 'papers' ? isId(key) : isPin(key)) &&
        revision(base) &&
        uuid(mutation),
    )
    requireThat(!keys.has(table + '/' + key) && !mutations.has(mutation))
    keys.add(table + '/' + key)
    mutations.add(mutation)
    let value = null
    if (row.value !== null) {
      const item = await validateRecord(table, row.value).catch(() => {
        throw new Problem(422, 'INVALID_RECORD')
      })
      requireThat(item.key === key, 'INVALID_RECORD')
      value = item.value as Record<string, unknown>
      requireThat(Buffer.byteLength(JSON.stringify(value)) <= 1024 * 1024, 'RECORD_TOO_LARGE', 413)
    }
    edits.push({ table, key, base, mutation, value })
  }
  return edits
}

export async function sync(owner: string, body: Record<string, unknown>): Promise<SyncResult> {
  const cursor = body.cursor
  requireThat(revision(cursor))
  const edits = await changes(body.edits)
  return database().begin(async (sql) => {
    const accepted: SyncResult['accepted'] = [],
      conflicts: Remote[] = []
    if (edits.length) {
      let next = await lockAccount(sql, owner)
      const current = await sql<
        Remote[]
      >`select collection as "table",key,value,revision::float8,mutation
        from library where owner=${owner} and (collection,key) in
        (select "table",key from jsonb_to_recordset(${JSON.stringify(edits)}::text::jsonb) as req("table" text,key text))`
      const updates: Remote[] = []
      let conflictBytes = 0
      for (const edit of edits) {
        const { table, key, mutation, value } = edit
        const prior = current.find((r) => r.table === table && r.key === key)
        if (prior?.mutation === mutation) {
          requireThat(isDeepStrictEqual(prior.value, value), 'IDEMPOTENCY_CONFLICT', 409)
        } else {
          if (edit.base !== (prior?.revision ?? 0)) {
            requireThat(prior, 'SYNC_RESET', 409)
            conflictBytes += Buffer.byteLength(JSON.stringify(prior))
            if (conflicts.length && conflictBytes > 1500000) break
            conflicts.push(prior)
            continue
          }
          updates.push({ table, key, mutation, value, revision: ++next })
        }
        accepted.push({ mutation, revision: prior?.mutation === mutation ? prior.revision : next })
      }
      if (updates.length) {
        await sql`insert into library(owner,collection,key,value,revision,mutation)
          select ${owner},"table",key,value,revision,mutation from jsonb_to_recordset(${JSON.stringify(updates)}::text::jsonb)
          as req("table" text,key text,value jsonb,revision bigint,mutation uuid)
          on conflict(owner,collection,key) do update set value=excluded.value,revision=excluded.revision,mutation=excluded.mutation`
        await sql`update accounts set revision=${next} where id=${owner}`
      }
    }
    // Bound each page by bytes as well as count so long notes and translated
    // abstracts fit through Functions. Never skip an unseen revision.
    const rows = await sql<Remote[]>`select collection as "table",key,value,revision::float8,mutation
        from library where owner=${owner} and revision>${cursor} order by revision limit 101`
    const page: Remote[] = []
    let size = 0
    for (const row of rows) {
      size += Buffer.byteLength(JSON.stringify(row))
      if (page.length && (size > 1500000 || page.length === 100)) break
      page.push(row)
    }
    return {
      cursor: page.at(-1)?.revision ?? cursor,
      more: page.length < rows.length,
      changes: page,
      accepted,
      conflicts,
    }
  })
}

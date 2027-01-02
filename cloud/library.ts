import type { Fragment } from 'postgres'
import { isDeepStrictEqual } from 'node:util'
import { validateRecord } from '../contracts/backup.ts'
import { isId, isPin, isObject } from '../contracts/catalog.ts'
import type { Edit, Remote, SyncResult } from '../contracts/library.ts'
import { database, lockAccount, type Tx } from './db.ts'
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

const pageBytes = 1_500_000

// A hundred one-megabyte records must not cross the database connection
// just to fill a single page. Bound the ordered prefix before detoasting.
// Count only conflicts on upload. A retry still needs its old value checked.
// JSONB and wire sizes differ, so include the first crossing row and check
// the actual response below. This also guarantees progress for a large row.
async function prefix(sql: Tx, source: Fragment) {
  const rows = await sql<(Remote & { total: number })[]>`
    select "table",key,value,revision::float8,mutation,total from (
      select *,count(*) over ()::int as total,
        sum(bytes) over (order by ord rows between unbounded preceding and 1 preceding) as used
      from (${source}) records
    ) page where used is null or used < ${pageBytes} order by ord limit 100`
  return {
    records: rows.map(({ total, ...row }) => row),
    more: rows.length < (rows[0]?.total ?? 0),
  }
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
      // An older server restore must not acknowledge fresh writes below
      // the client's durable cursor. Leave its outbox intact for recovery.
      requireThat(cursor <= next, 'SYNC_RESET', 409)
      const headers = edits.map(({ table, key, base, mutation }, ord) => ({
        table,
        key,
        base,
        mutation,
        ord,
      }))
      const { records } = await prefix(
        sql,
        sql`
        select req.ord,req."table",req.key,l.revision,l.mutation,
          case when req.base <> l.revision or req.mutation = l.mutation then l.value end as value,
          case when req.base <> l.revision and req.mutation <> l.mutation then l.payload_bytes end as bytes
        from jsonb_to_recordset(${JSON.stringify(headers)}::text::jsonb)
          as req("table" text,key text,base bigint,mutation uuid,ord int)
        left join library l on l.owner=${owner} and req."table"=l.collection and req.key=l.key`,
      )
      // ON CONFLICT can replace a row before inserting the next one, freeing
      // its old UUID. Check the locked pre-write page as well as the unique
      // index, so reversing a batch cannot transfer a receipt to another key.
      const previous = new Set(records.map((row) => row.mutation))
      const updates: Remote[] = []
      let conflictBytes = 0
      for (const [index, row] of records.entries()) {
        const edit = edits[index]!
        const { table, key, mutation, value } = edit
        const prior = row.revision ? row : undefined
        requireThat(edit.base <= (prior?.revision ?? 0), 'SYNC_RESET', 409)
        if (prior?.mutation === mutation) {
          requireThat(
            edit.base < prior.revision && isDeepStrictEqual(prior.value, value),
            'IDEMPOTENCY_CONFLICT',
            409,
          )
        } else {
          requireThat(!previous.has(mutation), 'IDEMPOTENCY_CONFLICT', 409)
          if (edit.base !== (prior?.revision ?? 0)) {
            requireThat(prior, 'SYNC_RESET', 409)
            conflictBytes += Buffer.byteLength(JSON.stringify(prior))
            if (conflicts.length && conflictBytes > pageBytes) break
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
          on conflict(owner,collection,key) do update set value=excluded.value,revision=excluded.revision,mutation=excluded.mutation`.catch(
          (error: unknown) => {
            if (
              isObject(error) &&
              error.code === '23505' &&
              error.constraint_name === 'library_owner_mutation'
            )
              throw new Problem(409, 'IDEMPOTENCY_CONFLICT')
            throw error
          },
        )
        await sql`update accounts set revision=${next} where id=${owner}`
      }
    }
    const feed = prefix(
      sql,
      sql`
        select revision as ord,collection as "table",key,value,revision,mutation,payload_bytes as bytes
        from library where owner=${owner} and revision>${cursor} order by revision limit 101`,
    )
    // Pipeline the watermark check with the read-only page. Writers already
    // checked it under lock before allocating revisions.
    const [{ records, more }, known] = await Promise.all([
      feed,
      !edits.length && cursor
        ? sql`select 1 from accounts where id=${owner} and revision>=${cursor}`
        : undefined,
    ])
    requireThat(!known || known.length, 'SYNC_RESET', 409)
    const page: Remote[] = []
    let size = 0
    for (const row of records) {
      size += Buffer.byteLength(JSON.stringify(row))
      if (page.length && size > pageBytes) break
      page.push(row)
    }
    return {
      cursor: page.at(-1)?.revision ?? cursor,
      more: more || page.length < records.length,
      changes: page,
      accepted,
      conflicts,
    }
  })
}

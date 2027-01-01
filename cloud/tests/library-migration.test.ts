import test from 'node:test'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'
import postgres from 'postgres'

// Never borrow the application's DATABASE_URL. The two connections must see
// one another's table locks, so use a private schema rather than TEMP tables.
const url = process.env.ACP_TEST_DATABASE_URL
test(
  'the library upgrade fails fast on a busy table and rolls back its entire rewrite',
  { skip: !url },
  async () => {
    const db = postgres(url!, { max: 2, prepare: false, onnotice: () => {} })
    const name = 'rehearsal_' + randomUUID().replaceAll('-', '')
    const schema = readFileSync(new URL('../db/schema.sql', import.meta.url), 'utf8')
    // Keep the transaction under test control for the cancellation check.
    const migration = schema.match(/^BEGIN;([\s\S]+)COMMIT;\s*$/)![1]!
    const before = schema.slice(
      schema.indexOf('CREATE TABLE IF NOT EXISTS accounts'),
      schema.indexOf('CREATE TABLE IF NOT EXISTS models'),
    )
    const isolated = (work: (sql: postgres.TransactionSql) => Promise<void>) =>
      db.begin(async (sql) => {
        await sql`set local search_path to ${sql(name)},pg_catalog`
        await sql`set local lock_timeout='2s'`
        await work(sql)
      })
    const node = async (sql: postgres.TransactionSql) =>
      (await sql`select pg_relation_filenode('library'::regclass) node`)[0]!.node
    let created = false
    try {
      await db`create schema ${db(name)}`
      created = true
      let original = 0
      await isolated(async (sql) => {
        await sql.unsafe(before).simple()
        await sql`insert into accounts(subject,email) values ('test','test@example.invalid')`
        await sql`insert into library(owner,collection,key,value,revision,mutation)
        select id,'papers','icml-2025-case-'||n,
               case when n>1 then jsonb_build_object('note',repeat('研究',32000)) end,
               n,gen_random_uuid()
        from accounts cross join generate_series(1,20) n`
        original = await node(sql)
      })
      const upgrade = async (sql: postgres.TransactionSql) => {
        await sql.unsafe(migration).simple()
      }
      await isolated(async (reader) => {
        await reader`select revision from library limit 1`
        await assert.rejects(isolated(upgrade), { code: '55P03' })
      })
      await assert.rejects(
        isolated(async (sql) => {
          await upgrade(sql)
          assert.notEqual(await node(sql), original)
          throw Error('cancel before commit')
        }),
        /cancel before commit/,
      )
      await isolated(async (sql) => {
        assert.equal(await node(sql), original)
        await upgrade(sql)
        const rows =
          await sql`select revision,payload_bytes,octet_length(value::text) actual from library order by revision`
        assert.equal(rows.length, 20)
        assert.equal(rows[0]?.payload_bytes, null)
        assert.ok(rows[1]!.payload_bytes >= 192000)
        assert.ok(rows.every((r) => r.actual === r.payload_bytes))
        await sql`update library set value=null where revision=2`
      })
      await isolated(async (reader) => {
        const [entry] = await reader`select payload_bytes from library where revision=2`
        assert.equal(entry!.payload_bytes, null)
        // Re-applying the current schema must succeed under the same reader.
        await isolated(upgrade)
      })
      await isolated(async (sql) => {
        await sql`drop index library_owner_mutation`
      })
      await isolated(async (writer) => {
        await writer`update library set value=null where revision=3`
        await assert.rejects(isolated(upgrade), { code: '55P03' })
      })
      await isolated(async (sql) => {
        await sql`update library set mutation=(select mutation from library where revision=1) where revision=2`
      })
      // A previous duplicate needs explicit reconciliation, never a silent rewrite.
      await assert.rejects(isolated(upgrade), { code: '23505' })
      await isolated(async (sql) => {
        const [duplicate] =
          await sql`select count(*) as n from library group by owner,mutation having count(*)>1`
        assert.equal(Number(duplicate!.n), 2)
        await sql`update library set mutation=gen_random_uuid() where revision=2`
        await sql`create index library_owner_mutation on library(owner,mutation)`
      })
      await assert.rejects(isolated(upgrade), /Unexpected library_owner_mutation/)
      await isolated(async (sql) => {
        await sql`drop index library_owner_mutation`
        const previous = await node(sql)
        await upgrade(sql)
        assert.equal(await node(sql), previous)
      })
      await isolated(async (writer) => {
        await writer`update library set value=null where revision=4`
        await isolated(upgrade)
      })
      await isolated(async (sql) => {
        await sql`alter table library drop column payload_bytes`
        await sql`alter table library add column payload_bytes integer generated always as (0) stored`
      })
      await assert.rejects(isolated(upgrade), /Unexpected library.payload_bytes/)
    } finally {
      if (created) await db`drop schema ${db(name)} cascade`
      await db.end()
    }
  },
)

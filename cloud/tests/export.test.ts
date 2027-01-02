import { test } from 'node:test'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { database } from '../db.ts'
import { exportRecords } from '../account-data.ts'
import type { Account } from '../auth.ts'

test(
  'account exports use a consistent private snapshot and release the cursor when interrupted',
  { skip: !process.env.ACP_TEST_DATABASE_URL, timeout: 30_000 },
  async () => {
    process.env.DATABASE_URL = process.env.ACP_TEST_DATABASE_URL
    const sql = database()
    const [first, other] = await sql<Account[]>`insert into accounts(subject,email) values
        (${randomUUID()},'export@example.org'),(${randomUUID()},'other@example.org')
        returning id,email,name,preferences,preference_revision`
    assert(first && other)
    try {
      // Cross several cursor fetches, including a deleted and a foreign row.
      await sql`insert into library(owner,collection,key,value,revision,mutation)
        select case when n=36 then ${other.id}::uuid else ${first.id}::uuid end,'papers',
          'icml-2025-'||n,case when n<>35 then jsonb_build_object('note', '资料 '||n) end,
          n,gen_random_uuid() from generate_series(1,36) n`
      const download = exportRecords(first)
      assert.equal(download.headers.get('cache-control'), 'private, no-store')
      const reader = download.body!.getReader()
      const decoder = new TextDecoder()
      const head = await reader.read()
      assert(!head.done)
      let text = decoder.decode(head.value)
      await sql`update library set value='{"note":"updated"}' where owner=${first.id} and revision=34`
      for (;;) {
        const next = await reader.read()
        if (next.done) break
        text += decoder.decode(next.value)
      }
      const snapshot = JSON.parse(text)
      assert.equal(snapshot.account.email, first.email)
      assert.equal(snapshot.library.length, 34)
      assert.equal(snapshot.library.at(-1).value.note, '资料 34')
      assert.equal((await exportRecords(first).json()).library.at(-1).value.note, 'updated')

      // Reserve the other two connections so the verification query must
      // use the very slot returned by the interrupted transaction.
      const a = await sql.reserve(),
        b = await sql.reserve()
      try {
        for (const mode of ['cancel', 'disconnect']) {
          const request = new AbortController()
          const response = exportRecords(first, request.signal)
          const stream = response.body!.getReader()
          // Enter a library batch. Stop asking the stream for further rows.
          for (let i = 0; i < 3; i++) assert(!(await stream.read()).done)
          if (mode === 'cancel') await stream.cancel()
          else {
            request.abort()
            await assert.rejects(stream.read(), /EXPORT_FAILED/)
          }
          const [available] = await sql`select 1 as ready`
          assert.equal(available?.ready, 1)
        }
      } finally {
        a.release()
        b.release()
      }
    } finally {
      await sql`delete from accounts where id in (${first.id},${other.id})`
      await sql.end()
    }
  },
)

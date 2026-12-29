import assert from 'node:assert/strict'
import { test } from 'node:test'
import { randomUUID } from 'node:crypto'
import { database } from '../server/db.ts'
import { history } from '../server/jobs.ts'

test(
  'ready PDF pages are bound to the account and exclude stale metadata and expired files',
  { skip: !process.env.ACP_TEST_DATABASE_URL },
  async () => {
    process.env.DATABASE_URL = process.env.ACP_TEST_DATABASE_URL
    const sql = database()
    const [a, b] =
      await sql`insert into accounts(subject,email) values(${randomUUID()},'archive@example.org'),(${randomUUID()},'reader@example.org') returning id`
    const owner = a!.id,
      other = b!.id
    try {
      const ids = [] as string[]
      for (let i = 0; i < 24; i++) {
        const id = randomUUID()
        const job = {
          id,
          status: 'succeeded',
          kind: i === 23 ? 'summary' : 'pdf',
          artifact_state: 'available',
        }
        await sql`insert into jobs(id, owner, signature, request, profile, task, created_at)
      values (${id},${owner},${id},'{}','{}',${sql.json(job)},now()+${i}*interval '1 day')`
        if (i === 22) continue
        const ends = i === 21 ? new Date(10) : null
        await sql`insert into files(owner,job,kind,path,sha256,bytes,expires_at)
      values(${owner},${id},${i === 23 ? 'text' : 'monolingual'},${id},${'b'.repeat(64)},500,${ends})`
        if (i < 21) ids.unshift(id)
      }
      const url = new URL('https://example.org/?ready=pdf')
      const one = await history(owner, url)
      assert.deepEqual(
        one.items.map((x) => x.id),
        ids.slice(0, 20),
      )
      assert.equal(one.next_cursor, ids[19])
      url.searchParams.set('cursor', one.next_cursor!)
      const two = await history(owner, url)
      assert.equal(two.next_cursor, null)
      assert.deepEqual(
        two.items.map((x) => x.id),
        ids.slice(20),
      )
      assert.equal((await history(other, url)).items.length, 0)
      url.searchParams.delete('cursor')
      assert.equal((await history(other, url)).items.length, 0)
    } finally {
      await sql`delete from accounts where id in (${owner},${other})`
      await sql.end()
    }
  },
)

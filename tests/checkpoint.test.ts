import { strict as assert } from 'node:assert'
import { randomUUID } from 'node:crypto'
import { test } from 'node:test'
import { database } from '../server/db.ts'
import { hash } from '../server/http.ts'
import { recoverOverdue } from '../server/queue.ts'
import {
  filesFor,
  fileExpiry,
  persistFile,
  resumeFile,
  saveProgress,
  signedFile,
} from '../server/storage.ts'

test(
  'a small recovery point follows transaction, ownership, publication and expiry boundaries',
  { skip: !process.env.ACP_TEST_DATABASE_URL },
  async () => {
    process.env.DATABASE_URL = process.env.ACP_TEST_DATABASE_URL
    const sql = database(),
      id = randomUUID(),
      attempt = randomUUID()
    const [a] =
      await sql`insert into accounts(subject,email) values(${randomUUID()},'checkpoint@example.org') returning id`
    const owner = a!.id
    const body = Buffer.from(JSON.stringify({ [hash('input')]: '译文' }))
    const info = { bytes: body.byteLength, sha256: hash(body), count: 8 }
    const load = () => sql.begin(async (tx) => (await filesFor(tx, owner, id))[0])
    try {
      await sql`insert into jobs(id,owner,request,profile,signature,task) values(${id},${owner},'{}','{}','test',${sql.json({ id, status: 'running' })})`
      assert.equal(
        await sql.begin((tx) => saveProgress(tx, owner, id, attempt, body, { ...info, bytes: 1 })),
        false,
      )
      assert.equal(
        await sql.begin((tx) =>
          saveProgress(tx, owner, id, attempt, body, { ...info, sha256: hash('raced') }),
        ),
        false,
      )
      assert.equal(await load(), undefined)
      await assert.rejects(
        sql.begin(async (tx) => {
          await saveProgress(tx, owner, id, attempt, body, info)
          throw Error('rollback')
        }),
        /rollback/,
      )
      assert.equal(await load(), undefined)
      const capture = () => sql.begin((tx) => saveProgress(tx, owner, id, attempt, body, info))
      assert.equal(await capture(), true)
      const file = (await load())!
      assert.equal(file.responses, 8)
      assert.equal(file.path, null)
      assert(!Object.hasOwn(file, 'checkpoint_data'))
      await assert.rejects(signedFile(file), /ARTIFACT_UNAVAILABLE/)
      await assert.rejects(
        sql.begin((tx) => resumeFile(tx, randomUUID(), file)),
        /RESUME_UNAVAILABLE/,
      )
      await assert.rejects(
        sql.begin((tx) => resumeFile(tx, owner, { ...file, sha256: hash('stale') })),
        /RESUME_UNAVAILABLE/,
      )
      let writes = 0
      const move = () =>
        sql.begin((tx) =>
          resumeFile(tx, owner, file, async (account, job, _attempt, b) => {
            assert.equal(account, owner)
            assert.equal(job, id)
            assert.deepEqual(Buffer.from(b), body)
            writes++
            return 'private/one.json'
          }),
        )
      const both = await Promise.all([move(), move()])
      assert.equal(writes, 1)
      assert(both.every((x) => x.path === 'private/one.json'))
      await capture()
      await sql.begin((tx) =>
        persistFile(tx, owner, id, 'checkpoint', 'private/final.json', info, fileExpiry(), 12),
      )
      const [final] = await sql`select path,checkpoint_data,responses from files where job=${id}`
      assert.equal(final!.path, 'private/final.json')
      assert.equal(final!.checkpoint_data, null)
      assert.equal(final!.responses, 12)
      await assert.rejects(
        sql.begin((tx) => persistFile(tx, owner, id, 'text', body, info, fileExpiry(), 8)),
        { code: '23514' },
      )
      await capture()
      await sql`update files set expires_at=now()-interval '1 second' where job=${id}`
      await recoverOverdue(async () => {})
      assert.equal((await sql`select id from files where job=${id}`).length, 0)
    } finally {
      await sql`delete from accounts where id=${owner}`
      await sql.end()
    }
  },
)

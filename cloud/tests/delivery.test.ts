import assert from 'node:assert/strict'
import { registerHooks } from 'node:module'
import { randomBytes, randomUUID } from 'node:crypto'
import { test } from 'node:test'
import { boxes, objects, removed, transport } from './transfer-fixture.ts'
import { hash } from '../http.ts'
import { features, initial, orderFor } from '../policy.ts'
import { deliveryScope, deliveryToken } from '../vault.ts'

const host = 'private-preview.vercel.app'
const profile = {
  id: 'm' + randomUUID().replaceAll('-', ''),
  model: 'test',
  base_url: 'https://model.example.org/v1',
  reasoning: false,
}
const paper = 'icml-2025-abc'
const sample = (data: Buffer) => ({ bytes: data.length, sha256: hash(data) })
const original = Buffer.from('%PDF-verified original')
const text = Buffer.from(
  JSON.stringify({ title: '译文', abstract: '含α与换行\n原样核验。', target_language: 'zh-CN' }),
)

test('delivery capabilities are specific to one signed attempt on one deployment', () => {
  process.env.ACP_KEY_VERSION = '1'
  process.env.ACP_KEY_V1 = randomBytes(32).toString('base64')
  const id = randomUUID(),
    attempt = randomUUID()
  const secret = 'Bearer ' + deliveryToken(id, attempt, host)
  assert.deepEqual(deliveryScope(secret, host), { id, attempt })
  assert.throws(() => deliveryScope(secret, 'other.vercel.app'), /FORBIDDEN/)
  assert.throws(() => deliveryScope(secret.replace(attempt, randomUUID()), host), /FORBIDDEN/)
  assert.throws(() => deliveryScope(null, host), /FORBIDDEN/)
})

test(
  'durable receipts and account-scoped original leases',
  { skip: !process.env.ACP_TEST_DATABASE_URL },
  async (t) => {
    process.env.DATABASE_URL = process.env.ACP_TEST_DATABASE_URL
    process.env.VERCEL_URL = host
    process.env.ACP_KEY_VERSION = '1'
    process.env.ACP_KEY_V1 = randomBytes(32).toString('base64')
    const stub = new URL('./transfer-fixture.ts', import.meta.url).href
    const hooks = registerHooks({
      resolve(spec, context, next) {
        if (
          spec === '@vercel/blob' ||
          (spec === './sandbox.ts' &&
            context.parentURL?.startsWith(new URL('../', import.meta.url).href))
        )
          return { url: stub, shortCircuit: true }
        return next(spec, context)
      },
    })
    const { default: delivery } = await import('../../api/delivery.ts')
    const { database } = await import('../db.ts')
    const { advance } = await import('../runner.ts')
    const { artifact, taskFor, removeJob, cancel, keep, submit } = await import('../jobs.ts')
    const { jobPath, uploadPath, removeUpload } = await import('../storage.ts')
    const { eraseRecords } = await import('../account-data.ts')
    const { queueRemovals, retryRemovals } = await import('../removals.ts')
    const { importUrl } = await import('../uploads.ts')
    const { expireOriginals } = await import('../originals.ts')
    const sql = database()
    const owner = randomUUID(),
      other = randomUUID()
    await sql`insert into accounts(id,subject,email) values(${owner},${owner},'one@example.org'),(${other},${other},'two@example.org')`
    const tick = async (id: string, n = 0) => advance({ id, tick: n }, 1, async () => {})
    async function running(account: string = owner, summary = false) {
      const id = randomUUID(),
        attempt = randomUUID()
      const order = orderFor(
        {
          provider_id: profile.id,
          model: profile.model,
          rights_confirmed: true,
          target_language: 'zh-CN',
          limits: { requests: 3, input_tokens: 4096, output_tokens: 4096, seconds: 120 },
          ...(summary
            ? {
                kind: 'summary',
                source: { type: 'text', reader_paper_id: paper, title: 'Title', abstract: 'Text' },
                outputs: ['text'],
              }
            : {
                kind: 'pdf',
                source: { type: 'paper', paper_id: paper, snapshot: features.snapshot },
                outputs: ['monolingual'],
                pages: 'all',
              }),
        },
        profile,
      )
      const task = initial(id, order, Date.now())
      task.status = 'running'
      task.segments = 1
      await sql`insert into jobs(owner,id,paper,signature,request,profile,task,attempt,command,deadline)
      values(${account},${id},${paper},${id},${sql.json(order)},${sql.json(profile)},${sql.json(task)},${attempt},'start',now()+interval '5 minutes')`
      const send = async (path: string, body: unknown, token = deliveryToken(id, attempt, host)) => {
        const raw = JSON.stringify(body)
        const response = await delivery.fetch(
          new Request('https://' + host + '/api/delivery?path=' + path, {
            method: 'POST',
            headers: {
              'x-acp-client': '1',
              'content-type': 'application/json',
              authorization: 'Bearer ' + token,
            },
            body: raw,
          }),
        )
        if (response.ok) assert.equal(response.headers.get('X-ACP-Received'), hash(raw))
        return response.status
      }
      const data = summary ? text : Buffer.from('%PDF-output')
      if (!summary) objects.set(jobPath(account, id, attempt, 'monolingual'), data)
      const record = {
        task: {
          ...task,
          status: 'succeeded',
          artifact_state: 'available',
          available_outputs: task.outputs,
          source_sha256: summary ? task.source_sha256 : hash(original),
          source_pages: summary ? null : 5,
          progress: { stage: 'done', percent: 100 },
        },
        files: summary
          ? { text: { ...sample(text), content: text.toString('base64') } }
          : { monolingual: sample(data) },
        ...(summary ? {} : { original: sample(original) }),
      }
      return { id, attempt, send, record, order }
    }
    async function privateUpload(account: string) {
      const id = randomUUID(),
        path = uploadPath(account, id)
      await sql`insert into files(owner,id,kind,path,bytes,sha256,pages)
        values(${account},${id},'upload',${path},${original.length},${hash(original)},1)`
      objects.set(path, original)
      return { id, path }
    }
    async function donor() {
      const job = await running()
      const path = jobPath(owner, job.id, job.attempt, 'original')
      objects.set(path, original)
      assert.equal(await job.send('result', job.record), 204)
      await tick(job.id)
      await keep(owner, job.id)
      return { ...job, path }
    }
    try {
      await t.test(
        'a byte-identical repeat is safe; conflicting, cancelled and stale receipts cannot publish',
        async () => {
          const { id, send, record } = await running(owner, true)
          assert.equal(await send('result', record, 'invalid'), 403)
          assert.equal(
            await send('result', { ...record, task: { ...record.task, id: randomUUID() } }),
            422,
          )
          assert.deepEqual(
            await Promise.all([send('result', record), send('result', record)]),
            [204, 204],
          )
          assert.equal(await send('result', { ...record, elapsed: 2 }), 409)
          await assert.rejects(artifact(owner, id, 'text'), /ARTIFACT_UNAVAILABLE/)
          await tick(id)
          await tick(id)
          assert.equal(await send('result', record), 409)
          const response = await artifact(owner, id, 'text')
          assert(response instanceof Response)
          assert.equal(response.headers.get('X-Content-SHA256'), hash(text))
          assert.deepEqual(Buffer.from(await response.arrayBuffer()), text)
          await assert.rejects(artifact(other, id, 'text'), /NOT_FOUND/)
          const [row] = await sql`select result,command,task from jobs where id=${id}`
          assert.equal(row!.result, null)
          assert.equal(row!.command, null)
          assert(!JSON.stringify(row!.task).includes(text.toString('base64')))
          await removeJob(owner, id)
          const c = await running(owner, true)
          await cancel(owner, c.id, async () => {})
          assert.equal(await c.send('result', c.record), 409)
          await tick(c.id, 1)
          assert.equal((await taskFor(owner, c.id)).status, 'cancelled')
        },
      )
      await t.test(
        'a private stored summary uses the same verified response and account boundary',
        async () => {
          const { id, send, record, attempt } = await running(owner, true)
          assert.equal(await send('result', record), 204)
          await tick(id)
          const path = jobPath(owner, id, attempt, 'text')
          objects.set(path, text)
          await sql`update files set path=${path},text_data=null where owner=${owner} and job=${id} and kind='text'`
          await assert.rejects(artifact(other, id, 'text'), /NOT_FOUND/)
          const response = await artifact(owner, id, 'text')
          assert(response instanceof Response)
          assert.equal(response.headers.get('X-Content-SHA256'), hash(text))
          assert.deepEqual(Buffer.from(await response.arrayBuffer()), text)
          objects.set(path, Buffer.alloc(text.length))
          await assert.rejects(artifact(owner, id, 'text'), /INVALID_RESULT/)
          await removeJob(owner, id)
        },
      )
      await t.test(
        'the local fallback survives loss of the VM and rollback of final publication',
        async () => {
          const { id, attempt, record } = await running(owner, true)
          const box = {
            status: 'running',
            row: { terminal: record },
            async stop() {
              this.status = 'stopped'
              throw Error('lost stop response')
            },
          }
          boxes.set(attempt, box)
          await tick(id)
          assert.equal(box.status, 'running')
          assert.equal((await taskFor(owner, id)).status, 'running')
          await assert.rejects(tick(id, 1), /lost stop response/)
          await assert.rejects(artifact(owner, id, 'text'), /ARTIFACT_UNAVAILABLE/)
          boxes.delete(attempt)
          await tick(id, 1)
          assert.equal((await taskFor(owner, id)).status, 'succeeded')
        },
      )
      await t.test(
        'a missing callback can settle from a private manifest; wrong bytes never publish',
        async () => {
          const good = await running(owner, true)
          objects.set(
            jobPath(owner, good.id, good.attempt, 'result'),
            Buffer.from(JSON.stringify(good.record)),
          )
          await tick(good.id)
          assert.equal((await taskFor(owner, good.id)).status, 'succeeded')
          const bad = await running(owner, true)
          const damaged = {
            ...bad.record,
            files: { text: { ...sample(text), content: Buffer.alloc(text.length).toString('base64') } },
          }
          assert.equal(await bad.send('result', damaged), 204)
          await assert.rejects(tick(bad.id), /INVALID_RESULT/)
          assert.equal((await sql`select 1 from files where job=${bad.id}`).length, 0)
          await cancel(owner, bad.id, async () => {})
          await tick(bad.id, 1)
        },
      )
      await t.test(
        'only verified bytes match; deleting the first job preserves both independent copies',
        async () => {
          const parent = await donor(),
            a = await running(),
            b = await running(),
            foreign = await running(other)
          assert.equal(await foreign.send('original', sample(original)), 404)
          assert.equal(await a.send('original', sample(Buffer.from('other bytes'))), 404)
          objects.set(parent.path, Buffer.from('bad'))
          assert.equal(await a.send('original', sample(original)), 503)
          objects.set(parent.path, original)
          for (const child of [a, b]) {
            assert.equal(await child.send('original', sample(original)), 204)
            assert.equal(await child.send('original', sample(original)), 204)
            assert.equal(await child.send('result', child.record), 204)
            await tick(child.id)
          }
          await removeJob(owner, parent.id)
          assert.ok(objects.has(parent.path))
          assert.equal((await sql`select 1 from files where path=${parent.path}`).length, 2)
          await Promise.all([removeJob(owner, a.id), removeJob(owner, b.id)])
          assert.equal(removed.filter((p) => p === parent.path).length, 1)
        },
      )
      await t.test(
        'revocation failure rolls back account erasure without deleting any object',
        async () => {
          const account = randomUUID()
          await sql`insert into accounts(id,subject,email) values(${account},${account},'delete@example.org')`
          try {
            const file = await privateUpload(account)
            await assert.rejects(
              eraseRecords(account, 0, async () => {
                throw Error('logout unavailable')
              }),
              /logout unavailable/,
            )
            assert.equal(
              (await sql`select 1 from files where owner=${account} and id=${file.id}`).length,
              1,
            )
            assert.deepEqual(objects.get(file.path), original)
            assert.ok(!removed.includes(file.path))
            await assert.rejects(removeUpload(other, file.id), /NOT_FOUND/)
            await sql`update accounts set revision=1 where id=${account}`
            let revoked = false
            await assert.rejects(
              eraseRecords(account, 0, async () => {
                revoked = true
              }),
              /LIBRARY_CHANGED/,
            )
            assert.equal(revoked, false)
            assert.deepEqual(objects.get(file.path), original)
            await eraseRecords(account, 1, async () => {})
            assert.equal((await sql`select 1 from accounts where id=${account}`).length, 0)
            assert.equal(removed.filter((p) => p === file.path).length, 1)
          } finally {
            await sql`delete from accounts where id=${account}`
          }
        },
      )
      await t.test(
        'a lost commit acknowledgement cannot lose cleanup or remove a live file',
        async () => {
          const kept = await privateUpload(owner),
            lost = await privateUpload(owner)
          await assert.rejects(
            sql.begin((tx) => queueRemovals(tx, other, [kept.path])),
            /INVALID_RESULT/,
          )
          const detach = async (rollback: boolean) =>
            sql.begin(async (tx) => {
              await tx`delete from files where id=${lost.id}`
              const scheduled = await queueRemovals(tx, owner, [kept.path, lost.path, lost.path])
              assert.deepEqual(scheduled, [lost.path])
              if (rollback) throw Error('rollback')
            })
          await assert.rejects(detach(true), /rollback/)
          assert.equal((await sql`select 1 from files where id=${lost.id}`).length, 1)
          assert.equal(
            (await sql`select 1 from pending_file_deletions where path=${lost.path}`).length,
            0,
          )
          // Commit and exit before the submitter can call the object store.
          await detach(false)
          assert.ok(objects.has(lost.path))
          await sql`update pending_file_deletions set retry_at=now() where path=${lost.path}`
          await Promise.all([retryRemovals(), retryRemovals()])
          assert.equal(removed.filter((p) => p === lost.path).length, 1)
          assert.deepEqual(objects.get(kept.path), original)
          await removeUpload(owner, kept.id)
          assert.ok(!objects.has(kept.path))
        },
      )
      await t.test(
        'partial storage failure after account deletion leaves only unconfirmed paths',
        async () => {
          const account = randomUUID()
          const ids = Array.from({ length: 103 }, () => randomUUID())
          const paths = ids.map((id) => uploadPath(account, id))
          const batches: string[][] = []
          await sql`insert into accounts(id,subject,email) values(${account},${account},'deferred@example.org')`
          try {
            await sql`insert into files(owner,id,kind,path,bytes,sha256,pages)
            select ${account},id,'upload',path,${original.length},${hash(original)},1
            from unnest(${ids}::uuid[],${paths}::text[]) f(id,path)`
            for (const path of paths) objects.set(path, original)
            let visible = false
            transport.beforeDelete = async (batch) => {
              batches.push(batch)
              visible ||= (await sql`select 1 from accounts where id=${account}`).length !== 0
              if (batches.length === 2) {
                objects.delete(batch[0]!)
                throw Error('partial response lost')
              }
            }
            await eraseRecords(account, 0, async () => {})
            assert.equal(visible, false)
            assert.deepEqual(
              batches.map((batch) => batch.length),
              [100, 3],
            )
            assert.equal(paths.filter((path) => objects.has(path)).length, 2)
            const deferred = await sql`update pending_file_deletions set retry_at=now()
            where path=any(${paths}::text[]) returning path`
            assert.deepEqual(new Set(deferred.map((row) => row.path)), new Set(batches[1]))
            await retryRemovals()
            assert.equal(paths.filter((path) => objects.has(path)).length, 0)
            assert.equal(
              (await sql`select 1 from pending_file_deletions where path=any(${paths}::text[])`).length,
              0,
            )
          } finally {
            delete transport.beforeDelete
            await sql`delete from accounts where id=${account}`
            await sql`delete from pending_file_deletions where path=any(${paths}::text[])`
          }
        },
      )
      await t.test('an expired, too-short or concurrently removed source is a miss', async () => {
        const parent = await donor(),
          child = await running()
        await sql`update files set expires_at=now()+interval '1 hour' where job=${parent.id} and kind='original'`
        transport.expires = new Date(Date.now() + 3600000)
        assert.equal(await child.send('original', sample(original)), 404)
        transport.expires = new Date(Date.now() + 8 * 86400000)
        transport.beforeRead = async () => {
          await removeJob(owner, parent.id)
        }
        assert.equal(await child.send('original', sample(original)), 404)
        delete transport.beforeRead
        assert.equal((await sql`select 1 from files where job=${child.id}`).length, 0)
      })
      await t.test(
        'a repeat import checks the current URL contents, account and full remaining lifetime',
        async () => {
          const load = (account: string, version = 'v1') =>
            importUrl(account, randomUUID(), {
              rights_confirmed: true,
              url: 'https://arxiv.org/pdf/2311.10000' + version,
            })
          transport.remote = original
          transport.expires = new Date(Date.now() + 8 * 86400000)
          const first = await load(owner)
          assert.equal(first.origin, 'arxiv.org/pdf/2311.10000v1')
          assert.equal((await load(owner)).upload_id, first.upload_id)
          assert.equal(transport.uploads, 1)
          assert.notEqual((await load(other)).upload_id, first.upload_id)
          assert.notEqual((await load(owner, 'v2')).upload_id, first.upload_id)
          transport.remote = Buffer.from('%PDF-version changed')
          const changed = await load(owner)
          assert.notEqual(changed.upload_id, first.upload_id)
          assert.equal(changed.sha256, hash(transport.remote))
          transport.expires = new Date(Date.now() + 1000)
          assert.notEqual((await load(owner)).upload_id, changed.upload_id)
          assert.equal(transport.uploads, 5)
        },
      )
      await t.test(
        'cancellation and expiry never delete a sibling; a failed final delete can retry',
        async () => {
          const parent = await donor(),
            a = await running(),
            b = await running()
          for (const job of [a, b]) assert.equal(await job.send('original', sample(original)), 204)
          await cancel(owner, a.id, async () => {})
          await tick(a.id, 1)
          await expireOriginals()
          assert.ok(objects.has(parent.path))
          await removeJob(owner, parent.id)
          assert.ok(objects.has(parent.path))
          assert.equal(await b.send('result', b.record), 204)
          await tick(b.id)
          await sql`update files set expires_at=now()-interval '10 seconds' where job=${b.id} and kind='original'`
          transport.unavailable = true
          await expireOriginals()
          assert.ok(objects.has(parent.path))
          transport.unavailable = false
          assert.equal((await sql`select 1 from files where path=${parent.path}`).length, 0)
          assert.equal(
            (
              await sql`update pending_file_deletions set retry_at=now()
            where path=${parent.path} returning path`
            ).length,
            1,
          )
          await retryRemovals()
          assert.equal(removed.filter((p) => p === parent.path).length, 1)
        },
      )
      await t.test('a matching file alone cannot confirm a paper or recover its bookmark', async () => {
        const parent = await donor()
        const pdfPosition = { sha256: hash(original), page: 3, at: 12345 }
        await sql`insert into library(owner,collection,key,value,revision,mutation)
          values(${owner},'papers',${paper},${sql.json({ pdfPosition })},1,${randomUUID()})`
        async function grantPosition(kind: 'monolingual' | 'original' = 'monolingual') {
          const result = await artifact(owner, parent.id, kind)
          assert('url' in result && 'sha256' in result)
          assert.equal(
            result.sha256,
            kind === 'original' ? hash(original) : parent.record.files[kind]!.sha256,
          )
          return 'position' in result ? result.position : undefined
        }
        assert.deepEqual(await grantPosition(), pdfPosition)
        assert.deepEqual(await grantPosition('original'), pdfPosition)
        const copy = { id: parent.id, kind: 'monolingual', point: { x: 0.5, y: 0.23 } }
        const otherPosition = { sha256: hash('other'), page: 8, at: 42 }
        await sql`update library set value=${sql.json({ pdfPosition: { ...pdfPosition, copy, others: [otherPosition] } })} where owner=${owner} and key=${paper}`
        assert.deepEqual(await grantPosition(), { ...pdfPosition, copy })
        assert.deepEqual(await grantPosition('original'), pdfPosition)
        await assert.rejects(artifact(other, parent.id, 'original'), /NOT_FOUND/)
        await sql`update jobs set task=jsonb_set(task,'{source_sha256}',to_jsonb(${hash('other')}::text)) where id=${parent.id}`
        await assert.rejects(artifact(owner, parent.id, 'original'), /ARTIFACT_UNAVAILABLE/)
        await sql`update jobs set task=jsonb_set(task,'{source_sha256}',to_jsonb(${hash(original)}::text)) where id=${parent.id}`
        await sql`update jobs set task=jsonb_set(task,'{source,paper_id}','"icml-2025-other"') where id=${parent.id}`
        assert.equal(await grantPosition(), undefined)
        assert.equal(await grantPosition('original'), undefined)
        const prior = {
          ...(await taskFor(owner, parent.id)),
          source: parent.record.task.source,
          source_match: 'unconfirmed',
        }
        await sql`update jobs set task=${sql.json(prior)} where id=${parent.id}`
        assert.equal(await grantPosition(), undefined)
        assert.equal(await grantPosition('original'), undefined)
        const { updateModel } = await import('../models.ts')
        await updateModel(owner, {
          action: 'save',
          id: profile.id,
          version: 0,
          label: 'demo',
          profile,
          store: true,
          key: randomBytes(26).toString('base64url'),
        })
        const child = await submit(
          owner,
          randomUUID(),
          {
            order: { ...parent.order, pages: { first: 3, last: 3 } },
            model_id: profile.id,
            version: 1,
            repair_from: parent.id,
          },
          async () => {},
        )
        assert.equal(child.source_sha256, pdfPosition.sha256)
        assert.equal(child.source_match, 'unconfirmed')
      })
    } finally {
      await sql`delete from accounts where id in (${owner},${other})`
      await sql.end()
      hooks.deregister()
    }
  },
)

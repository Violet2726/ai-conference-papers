import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { identity, root, files } from '../tools/identity.ts'
import { strict as assert } from 'node:assert'
import { randomUUID, randomBytes } from 'node:crypto'
import { test } from 'node:test'
import api from '../../api/translation.ts'
import { existingResult, type Selection } from '../../contracts/editions.ts'
import { retention } from '../auth.ts'
import { exportRecords, eraseRecords } from '../account-data.ts'
import { verifyImage } from '../sandbox.ts'
import { apiBase } from '../../contracts/model.ts'
import { capabilities, task } from '../../contracts/translation.ts'
import { features, initial, orderFor, pdfUrl } from '../policy.ts'
import { modelProfile, updateModel, jobKey } from '../models.ts'
import { hash } from '../http.ts'
import { remaining, totalUsage, stopped, advance } from '../runner.ts'
import { verifyBytes } from '../storage.ts'
import { database } from '../db.ts'
import { artifact, cancel, history, operation, removeJob, submit, taskFor } from '../jobs.ts'
import { recoverOverdue, type Wake } from '../queue.ts'
import { reconcile } from '../../contracts/merge.ts'
const p = {
  id: 'm' + randomUUID().replaceAll('-', ''),
  base_url: 'https://api.example.org/v1',
  model: 'family/model-2',
  reasoning: false,
}
const example = {
  kind: 'summary',
  source: {
    type: 'text',
    title: 'A private title',
    abstract: 'Private prose.',
    reader_paper_id: 'icml-2025-abc',
  },
  outputs: ['text'],
  rights_confirmed: true,
  provider_id: p.id,
  model: p.model,
  target_language: 'zh-CN',
  limits: { requests: 3, input_tokens: 12000, output_tokens: 4096, seconds: 90 },
}
const order = orderFor(example, p)

test('the engine is identified by the exact isolated source and dependency lock', () => {
  assert.equal(features.engine, identity())
  assert(files.includes('src/scisvc/cloud.py') && files.includes('uv.lock'))
  for (const change of ['src/scisvc/cloud.py', 'uv.lock']) {
    const modified = identity((name) =>
      name === change ? Buffer.from('changed') : readFileSync(join(root, 'translation', name)),
    )
    assert.notEqual(modified, features.engine)
  }
  assert(
    files.every(
      (name) =>
        name === 'pyproject.toml' || name === 'uv.lock' || /^src\/scisvc\/[\w\/]+\.py$/.test(name),
    ),
  )
})

test('only send private input to a worker built for the reserved job', async () => {
  const image = (engine?: string, data?: string) => ({
    async readFileToBuffer({ path }: { path: string }) {
      const pin = path.endsWith('/engine.pin')
        ? engine
        : path.endsWith('/catalog.pin')
          ? data
          : undefined
      return pin ? Buffer.from(pin) : null
    },
  })
  const { engine, snapshot } = features
  const source = {
    type: 'upload',
    upload_id: randomUUID(),
    reader_paper_id: example.source.reader_paper_id,
  }
  const upload = orderFor({ ...example, kind: 'pdf', outputs: ['monolingual'], pages: 'all', source }, p)
  const t = initial(randomUUID(), upload, Date.now())
  assert.equal(t.source.snapshot, snapshot)
  const older = 'c'.repeat(64)
  await verifyImage(image(engine, snapshot), t.engine, t.source.snapshot)
  await verifyImage(image(older), older)
  for (const stale of [image(), image(older, snapshot), image(engine), image(engine, 'd'.repeat(64))])
    await assert.rejects(verifyImage(stale, t.engine, t.source.snapshot), /CLOUD_IMAGE_MISMATCH/)
  await assert.rejects(verifyImage(image(), undefined), /CLOUD_IMAGE_MISMATCH/)
})

test('public projection has no provider URL, source content or expiration on the history record', () => {
  assert.match(features.engine, /^[0-9a-f]{64}$/)
  assert.equal(capabilities(features).pdf, true)
  const t = task(initial(randomUUID(), order, Date.now()))
  assert.equal(
    t.source_sha256,
    hash(JSON.stringify({ abstract: example.source.abstract, title: example.source.title })),
  )
  assert.equal(t.expires_at, null)
  for (const value of [example.source.title, example.source.abstract, p.base_url])
    assert(!JSON.stringify(t).includes(value))
})
test('unauthenticated requests cannot invoke checks, compute or file grants', async () => {
  for (const path of [
    'session',
    'translations',
    'uploads',
    'test',
    'imports',
    'models',
    'operations/' + randomUUID(),
  ]) {
    const response = await api.fetch(
      new Request('https://example.org/api/translation?path=' + path, {
        headers: { 'x-acp-client': '1' },
      }),
    )
    assert.equal(response.status, 401)
    assert.match(response.headers.get('cache-control')!, /no-store/)
  }
})
test('only canonical compatible HTTPS endpoints and selected models can be submitted', () => {
  assert.equal(apiBase('https://API.example.org:443/v1/'), p.base_url)
  for (const base_url of [
    'http://host.org',
    'https://user@host.org',
    'https://localhost',
    'https://localhost.local',
    'https://127.1',
    'https://10.0.0.1',
    'https://[::1]',
    'https://x.org:8080',
    'https://api.example.org/%2f',
    'https://x.org/?k=1',
    'https://x.org#x',
    'https://x.org/../secret',
    'https://x.org/v1/chat/completions',
    'https://a.org\\@b.org',
  ]) {
    assert.equal(apiBase(base_url), undefined)
    assert.throws(() => modelProfile({ ...p, base_url }))
  }
  assert.throws(() => orderFor({ ...example, rights_confirmed: false }, p))
  assert.throws(() => orderFor({ ...example, model: 'another' }, p))
  assert.throws(() => orderFor({ ...example, limits: { ...example.limits, seconds: -1 } }, p))
  const source = {
    type: 'paper',
    snapshot: features.snapshot,
    paper_id: 'icml-2025-abc',
    url: 'https://not-the-publisher.example',
  }
  const pdf = { ...example, kind: 'pdf', outputs: ['bilingual'], source }
  assert.deepEqual(orderFor({ ...pdf, pages: { first: 2, last: 39 } }, p).pages, { first: 2, last: 39 })
  assert.throws(() => orderFor({ ...pdf, pages: { first: 2, last: 1 } }, p))
  const request = orderFor({ ...pdf, pages: 'all' }, p)
  assert.equal('url' in request.source, false)
  assert.throws(() =>
    orderFor({ ...pdf, pages: 'all', source: { ...source, snapshot: '0'.repeat(64) } }, p),
  )
})

test('public PDF links have a constrained destination and no credentials', () => {
  assert.equal(pdfUrl('https://arxiv.org/abs/2101.12345').pathname, '/pdf/2101.12345')
  assert.equal(pdfUrl('https://openreview.net/forum?id=a').pathname, '/pdf')
  for (const url of [
    'http://example.org/p',
    'https://x@a.example.org',
    'https://127.1/p',
    'https://name.local/p',
    'https://x.example.org/?token=abcd',
    'https://x.example.org/p#q',
  ])
    assert.throws(() => pdfUrl(url))
})
test('accounting spans slices, distinguishes reused replies and preserves unknown usage', () => {
  const before = initial(randomUUID(), order, Date.now())
  const usage = {
    ...before.usage,
    model_requests: 1,
    prompt_tokens: 41,
    completion_tokens: 9,
    total_tokens: 50,
  }
  const next = totalUsage({ ...usage, reused: 1 }, usage)
  assert.equal(next.total_tokens, 100)
  assert.equal(next.model_requests, 2)
  assert.equal(next.reused, 1)
  assert.equal(remaining(order, { reserved: [41, 9], elapsed: 10 }, 1)?.limits.requests, 2)
  assert.equal(remaining(order, { reserved: [41, 9], elapsed: 10 }, 3), undefined)
  assert.equal(stopped(before, 'MODEL_RESULT_UNKNOWN', true).usage_state, 'unknown')
})
test('three-way merge preserves notes, labels, reading and tombstones', () => {
  const base = { note: 'base', version: 1, saved: 0, read: false, opened: 0, tags: ['n'] }
  const local = { ...base, read: true, tags: ['n', 'a'] }
  const remote = { ...base, version: 2, note: 'new', tags: ['n', 'b'] }
  assert.deepEqual(reconcile('papers', base, local, remote), {
    value: { ...remote, read: true, tags: ['n', 'b', 'a'] },
    conflict: false,
  })
  assert.equal(reconcile('papers', base, { ...local, note: 'different' }, remote).conflict, true)
  assert.equal(reconcile('papers', base, local, null).value, null)
})
test(
  'committed outbox, fenced negative receipts, owner isolation, immutable keys and late delivery',
  { skip: !process.env.ACP_TEST_DATABASE_URL },
  async () => {
    process.env.DATABASE_URL = process.env.ACP_TEST_DATABASE_URL
    process.env.ACP_KEY_VERSION = '1'
    process.env.ACP_KEY_V1 = randomBytes(32).toString('base64')
    const sql = database()
    const [a, b] =
      await sql`insert into accounts(subject,email) values(${randomUUID()},'a@example.org'),(${randomUUID()},'b@example.org') returning id`
    const owner = a!.id,
      other = b!.id
    const secret = randomBytes(26).toString('base64url')
    const wake: Wake[] = []
    const enqueue = async (m: Wake) => {
      wake.push(m)
    }
    try {
      await updateModel(owner, {
        action: 'save',
        id: p.id,
        version: 0,
        label: 'demo',
        profile: p,
        store: true,
        key: secret,
      })
      const body = { order, version: 1, model_id: p.id }
      const key = randomUUID()
      const delayed = randomUUID()
      assert.equal((await operation(owner, delayed, 'translation')).state, 'not_accepted')
      await assert.rejects(submit(owner, delayed, body, enqueue), /NOT_ACCEPTED/)
      let visible = false
      const accepted = await submit(owner, key, body, async (m) => {
        visible = (await operation(owner, key)).id === m.id
        throw Error('QUEUE_DOWN')
      })
      assert.equal(visible, true)
      assert.equal((await operation(owner, key, 'translation')).id, accepted.id)
      assert.equal(wake.length, 0)
      await sql`update jobs set wake_at=now()-interval '5 minutes' where id=${accepted.id}`
      await Promise.all([recoverOverdue(enqueue), recoverOverdue(enqueue)])
      assert.equal(wake.length, 1)
      const [one, two, three] = await Promise.all(
        [key, key, randomUUID()].map((k) => submit(owner, k, body, enqueue)),
      )
      assert.equal(one!.id, two!.id)
      assert.equal(one!.id, three!.id)
      assert.equal(wake.length, 1)
      assert.deepEqual(Object.keys(wake[0]!).sort(), ['id', 'tick'])
      await assert.rejects(submit(owner, key, { ...body, version: 2 }, enqueue), /IDEMPOTENCY_CONFLICT/)
      await assert.rejects(
        updateModel(owner, { action: 'delete', id: p.id, version: 1 }),
        /MODEL_IN_USE/,
      )
      const limited = await submit(
        owner,
        randomUUID(),
        { ...body, order: { ...order, limits: { ...order.limits, requests: 1 } } },
        async () => {},
      )
      assert.notEqual(limited.id, accepted.id)
      const id = one!.id
      await Promise.all(
        [
          taskFor(other, id),
          operation(other, key),
          cancel(other, id, enqueue),
          removeJob(other, id),
          artifact(other, id, 'text'),
        ].map((attempt) => assert.rejects(attempt, /NOT_FOUND/)),
      )
      assert.equal((await history(other, new URL('https://example.org'))).items.length, 0)
      await cancel(owner, id, enqueue)
      await advance(wake[0]!, 1, enqueue)
      await advance(wake[1]!, 1, enqueue)
      await advance(wake[1]!, 2, enqueue)
      assert.equal((await taskFor(owner, id)).status, 'cancelled')
      const once = await submit(owner, randomUUID(), { ...body, key: secret }, enqueue)
      const row = async () => (await sql`select * from jobs where id=${once.id}`)[0]!
      assert(!JSON.stringify(await row()).includes(secret))
      assert((await row()).one_time_key)
      await cancel(owner, once.id, enqueue)
      await advance(wake.at(-1)!, 1, enqueue)
      assert.equal((await row()).one_time_key, null)
      const onceKey = randomUUID()
      const nextSecret = randomBytes(22).toString('hex')
      const otherOnce = await submit(owner, onceKey, { ...body, key: secret }, enqueue)
      const distinct = await submit(owner, randomUUID(), { ...body, key: nextSecret }, enqueue)
      assert.notEqual(distinct.id, otherOnce.id)
      await assert.rejects(
        submit(owner, onceKey, { ...body, key: nextSecret }, enqueue),
        /IDEMPOTENCY_CONFLICT/,
      )
      await updateModel(owner, {
        action: 'save',
        profile: { ...p, model: 'new' },
        id: p.id,
        label: 'B',
        version: 1,
        key: nextSecret,
        store: true,
      })
      const after = await submit(
        owner,
        randomUUID(),
        { ...body, version: 2, order: { ...order, model: 'new' } },
        enqueue,
      )
      const old = await sql.begin(async (tx) => {
        const [row] = await tx<import('../jobs.ts').Job[]>`select * from jobs where id=${limited.id}`
        assert.equal(row!.profile.model, p.model)
        return jobKey(tx, row!)
      })
      assert.equal(old, secret)
      assert.equal(after.model, 'new')
      assert.equal(after.profile_version, 2)
      const last = wake.at(-1)!
      const reservation: Wake[] = []
      await Promise.all(
        [1, 2, 3].map((n) =>
          advance(last, n, async (m) => {
            reservation.push(m)
          }),
        ),
      )
      assert.equal(reservation.length, 1)
      assert.equal(reservation[0]?.tick, 1)
      const [bound] = await sql`select attempt,command,wake_at from jobs where id=${after.id}`
      assert(bound!.attempt && bound!.wake_at && !bound!.command)
      await removeJob(owner, id)
      assert.equal((await operation(owner, key, 'translation')).state, 'removed')
      await assert.rejects(submit(owner, key, body, enqueue), /NOT_FOUND/)
      const pref = await retention(owner, { revision: 0, base: false, retain: true })
      assert.equal(pref.preferences.retain, true)
      await assert.rejects(
        retention(owner, { revision: 0, base: false, retain: false }),
        /PREFERENCES_CHANGED/,
      )
      await sql`update accounts set preference_revision=preference_revision+1,preferences=preferences||'{"pages":"all"}'::jsonb where id=${owner}`
      const changed = await retention(owner, { revision: 1, base: true, retain: false })
      assert.equal(changed.preferences.pages, 'all')
      assert.equal(changed.preferences.retain, false)
      const exported = await exportRecords(pref).text()
      for (const hidden of [
        nextSecret,
        secret,
        'one_time_key',
        'ciphertext',
        'subject',
        'command',
        'attempt',
      ])
        assert(!exported.includes(hidden))
      const fields = JSON.parse(exported)
      assert.equal(fields.models[0].has_key, true)
      assert(fields.tasks.some((item: typeof accepted) => item.id === after.id))
      let revoked = false
      await assert.rejects(
        eraseRecords(owner, async () => {
          revoked = true
        }),
        /CLOUD_BUSY/,
      )
      assert.equal(revoked, false)
      await eraseRecords(other, async () => {
        revoked = true
      })
      assert.equal(revoked, true)
      assert.equal((await sql`select id from accounts where id=${other}`).length, 0)
      assert.equal((await taskFor(owner, after.id)).model, 'new')
    } finally {
      await sql`delete from accounts where id in (${owner},${other})`
      await sql.end()
    }
  },
)

test('streamed private results authenticate the decoded bytes without Content-Length', async () => {
  const content = Buffer.from('{"label":"翻译片段"}')
  const info = { sha256: hash(content), bytes: content.length }
  const stream = () =>
    new ReadableStream<Uint8Array>({
      start(c) {
        c.enqueue(content.slice(0, 4))
        c.enqueue(content.slice(4))
        c.close()
      },
    })
  await verifyBytes(stream(), info)
  await assert.rejects(verifyBytes(stream(), { ...info, bytes: info.bytes - 1 }), /INVALID_RESULT/)
  await assert.rejects(verifyBytes(stream(), { ...info, bytes: info.bytes + 1 }), /INVALID_RESULT/)
  await assert.rejects(verifyBytes(stream(), { ...info, sha256: hash('other') }), /INVALID_RESULT/)
})

test('stored translations match only verified source bytes, the current engine, model revision and requested files', () => {
  const task = initial(randomUUID(), order, Date.now())
  const result = {
    ...task,
    status: 'succeeded' as const,
    profile_version: 2,
    artifact_state: 'available' as const,
    available_outputs: task.outputs,
  }
  const q: Selection = {
    source: 'text',
    paper: example.source.reader_paper_id,
    snapshot: features.snapshot,
    kind: 'summary',
    model: p.model,
    provider: p.id,
    version: 2,
    engine: features.engine,
    pages: null,
    upload: undefined,
    summaryHash: result.source_sha256,
    outputs: ['text'],
  }
  assert.equal(existingResult([result], q)?.id, result.id)
  for (const overrides of [
    { version: 3 },
    { provider: 'another' },
    { model: 'other' },
    { engine: 'new' },
    { summaryHash: hash('revised abstract') },
  ])
    assert.equal(existingResult([result], { ...q, ...overrides }), undefined)
  for (const changes of [
    { status: 'failed' as const },
    { temporary_key: true },
    { expires_at: new Date(0).toISOString() },
    { available_outputs: [] },
  ]) {
    assert.equal(existingResult([{ ...result, ...changes }], q), undefined)
  }
  const source = { type: 'paper', paper_id: q.paper!, snapshot: features.snapshot }
  const file = {
    ...result,
    kind: 'pdf' as const,
    source,
    source_version: 'proceedings' as const,
    source_pages: 39,
    pages: { first: 1, last: 4 },
    available_outputs: ['monolingual' as const],
  }
  const pdf: Selection = {
    ...q,
    source: 'paper',
    kind: 'pdf',
    pages: file.pages,
    outputs: ['monolingual'],
  }
  assert.equal(existingResult([file], pdf)?.id, result.id)
  assert.equal(existingResult([file], { ...pdf, outputs: ['bilingual', 'monolingual'] }), undefined)
  assert.equal(existingResult([file], { ...pdf, pages: 'all' }), undefined)
  assert.equal(existingResult([file], { ...pdf, snapshot: hash('other') }), undefined)
  assert.equal(existingResult([{ ...file, source_version: 'preprint' }], pdf), undefined)
  const id = randomUUID()
  const uploaded = { ...file, source: { type: 'upload', reader_paper_id: q.paper!, upload_id: id } }
  const u: Selection = {
    ...pdf,
    source: 'upload',
    upload: { upload_id: id, pages: 39, sha256: result.source_sha256, bytes: 12, expires_at: null },
  }
  assert.equal(existingResult([uploaded], u)?.id, result.id)
  assert.equal(existingResult([file], u), undefined)
  assert.equal(
    existingResult([uploaded], { ...u, upload: { ...u.upload!, sha256: hash('new') } }),
    undefined,
  )
})

test('PDF reading positions merge independently of text scroll and notes, and clear with history', () => {
  const base = { opened: 1, saved: 0, note: '', version: 0 }
  const pdfPosition = { sha256: hash('pdf'), page: 7, at: 23 }
  const remote = { ...base, note: 'newer', position: { at: 25 }, version: 1 }
  assert.deepEqual(reconcile('papers', base, { ...base, pdfPosition }, remote).value, {
    ...remote,
    pdfPosition,
  })
  assert.deepEqual(reconcile('papers', base, { ...base, opened: 0 }, { ...remote, pdfPosition }).value, {
    ...base,
    opened: 0,
    note: 'newer',
    version: 1,
  })
})

test('matched measurements retain failures and missing observations without mixing billing or editions', async () => {
  const { benchmark } = await import('../tools/compare-translations.ts')
  const base = task({
    ...initial(randomUUID(), order, 1000),
    kind: 'pdf',
    pages: 'all',
    status: 'succeeded',
    engine: 'a'.repeat(64),
    source_sha256: 'c'.repeat(64),
    outputs: ['bilingual', 'monolingual'],
    profile_version: 3,
    temporary_key: false,
    updated_at: new Date(999999).toISOString(),
    published_at: new Date(19000).toISOString(),
  })
  const one = {
    ...base,
    usage: {
      ...base.usage,
      metrics: { seconds: { translate: 12, parse: 3, render: 7 }, completed: { paragraph_repair: 1 } },
    },
  }
  const next = { ...one, id: randomUUID(), engine: 'b'.repeat(64), outputs: [...one.outputs].reverse() }
  const other = {
    ...next,
    id: randomUUID(),
    usage: { ...one.usage, metrics: { seconds: { translate: 7 }, completed: { paragraph_repair: 3 } } },
  }
  const result = benchmark([
    one,
    one,
    next,
    other,
    { ...next, id: randomUUID(), status: 'failed' },
    { ...next, id: randomUUID(), source_sha256: 'e'.repeat(64) },
    { ...next, id: randomUUID(), model: 'different' },
    { ...next, id: randomUUID(), profile_version: 4 },
    { ...next, id: randomUUID(), temporary_key: true },
    { ...next, id: randomUUID(), usage: { ...one.usage, reused: 4 } },
    { ...next, id: randomUUID(), limits: { ...next.limits, requests: 1 } },
  ])
  assert.equal(result.comparisons.length, 1)
  assert.equal(result.excluded, 2)
  assert.equal(result.unpaired, 4)
  const comparison = result.comparisons[0]!.engines
  assert.equal(comparison[0]!.attempts, 1)
  const b = comparison[1]!
  assert.equal(b.ready, 2)
  assert.equal(b.attempts, 3)
  assert.equal(b.modelSeconds!.median, 9.5)
  assert.equal(b.acceptedToReadySeconds!.median, 18)
  assert.equal(b.repairs!.median, 2)
  assert.equal(b.tokens, null)
  assert.equal(b.inputTokens, null)
  assert.equal(b.outputTokens, null)
  assert.equal(b.parseSeconds!.n, 1)
  assert.equal(b.renderSeconds!.median, 7)
  assert.equal(b.verifySeconds, null)
  assert(!JSON.stringify(result).includes(one.provider_id))
})

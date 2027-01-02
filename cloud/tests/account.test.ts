import { test } from 'node:test'
import assert from 'node:assert/strict'
import { randomBytes, randomUUID } from 'node:crypto'
import { context, encrypt, decrypt } from '../vault.ts'
import { database } from '../db.ts'
import { sync } from '../library.ts'
import { json } from '../http.ts'
import { listModels, updateModel, bindModel, jobKey, checkInput } from '../models.ts'
import account from '../../api/account.ts'

const key = randomBytes(26).toString('hex')
process.env.ACP_KEY_VERSION = '1'
process.env.ACP_KEY_V1 = randomBytes(32).toString('base64')
process.env.ACP_KEY_V2 = randomBytes(32).toString('base64')
test('authenticated encryption binds the account, endpoint and record revision', () => {
  const aad = context('a', 'm', 'https://example.org', 1)
  const a = encrypt(key, aad),
    b = encrypt(key, aad)
  assert.notEqual(a.nonce, b.nonce)
  assert(!JSON.stringify(a).includes(key))
  assert.equal(decrypt(a, aad), key)
  for (const binding of [
    context('b', 'm', 'https://example.org', 1),
    context('a', 'm', 'https://example.com', 1),
    context('a', 'm', 'https://example.org', 2),
  ]) {
    assert.throws(() => decrypt(a, binding), /KEY_UNAVAILABLE/)
  }
  assert.throws(() => decrypt({ ...a, tag: b.tag }, aad), /KEY_UNAVAILABLE/)
  process.env.ACP_KEY_VERSION = '2'
  const latest = encrypt(decrypt(a, aad), aad)
  assert.equal(latest.version, '2')
  assert.equal(decrypt(latest, aad), key)
})
test('public browser cannot reach account data without a session or from a different origin', async () => {
  const url = 'https://papers.example/api/account?path=session'
  for (const [origin, expected] of [
    ['https://papers.example', 401],
    ['https://other.example', 403],
  ] as const) {
    const response = await account.fetch(new Request(url, { headers: { origin, 'x-acp-client': '1' } }))
    assert.equal(response.status, expected)
    assert.match(response.headers.get('cache-control')!, /no-store/)
  }
})

test(
  'PostgreSQL synchronizes per record, protects provider references, and isolates users',
  { skip: !process.env.ACP_TEST_DATABASE_URL },
  async (t) => {
    process.env.DATABASE_URL = process.env.ACP_TEST_DATABASE_URL
    const sql = database()
    const [a, b] =
      await sql`insert into accounts(subject,email) values (${randomUUID()},'a@example.org'),(${randomUUID()},'b@example.org') returning id`
    const first = a!.id,
      second = b!.id
    try {
      const id = 'icml-2025-testing'
      const value = {
        card: {
          id,
          title: 'A paper',
          authors: ['Test'],
          topic: null,
          track: null,
          presentation: null,
          status: 'accepted',
          venue: 'ICML',
          year: 2025,
        },
        modified: 1,
        version: 1,
        saved: 1,
        opened: 0,
        read: false,
        snapshot: 'f'.repeat(64),
        note: 'line 1',
        tags: ['review'],
      }
      const edit = { table: 'papers', key: id, value, base: 0, mutation: randomUUID() }
      const one = await sync(first, { cursor: 0, edits: [edit] })
      assert.equal(one.cursor, 1)
      assert.deepEqual(one.changes[0]?.value, value)
      await t.test(
        'a local cursor or base ahead of a restored server never authorizes a write',
        async () => {
          const later = { ...edit, base: 1, mutation: randomUUID(), value: null }
          for (const request of [
            { cursor: 2, edits: [] },
            { cursor: 2, edits: [later] },
            { cursor: 0, edits: [{ ...later, base: 2 }] },
          ])
            await assert.rejects(sync(first, request), /SYNC_RESET/)
          assert.deepEqual((await sync(first, { cursor: 0, edits: [] })).changes, one.changes)
        },
      )
      const repeat = await sync(first, { cursor: 1, edits: [edit] })
      assert.equal(repeat.cursor, 1)
      assert.equal(repeat.changes.length, 0)
      await assert.rejects(
        sync(first, { cursor: 1, edits: [{ ...edit, value: { ...value, note: 'reused ID' } }] }),
        /IDEMPOTENCY_CONFLICT/,
      )
      const concurrent = await Promise.all(
        ['A', 'B'].map((note) =>
          sync(first, {
            cursor: 1,
            edits: [{ ...edit, value: { ...value, note }, mutation: randomUUID(), base: 1 }],
          }),
        ),
      )
      assert.equal(concurrent.flatMap((x) => x.conflicts).length, 1)
      assert.equal(concurrent.flatMap((x) => x.accepted).length, 1)
      assert.deepEqual((await sync(second, { cursor: 0, edits: [] })).changes, [])
      const deleted = await sync(first, {
        cursor: 2,
        edits: [{ ...edit, mutation: randomUUID(), base: 2, value: null }],
      })
      assert.equal(deleted.changes[0]?.value, null)
      const stale = await sync(first, { cursor: 0, edits: [edit] })
      assert.equal(stale.conflicts[0]?.value, null)
      assert.equal(stale.cursor, 3)
      const batch = Array.from({ length: 121 }, (_, i) => {
        const key = 'icml-2025-case-' + i
        return {
          ...edit,
          key,
          mutation: randomUUID(),
          value: { ...value, card: { ...value.card, id: key } },
        }
      })
      await sync(first, { cursor: 3, edits: batch.slice(0, 100) })
      await sync(first, { cursor: 3, edits: batch.slice(100) })
      const firstPage = await sync(first, { cursor: 3, edits: [] })
      assert.equal(firstPage.more, true)
      assert.equal(firstPage.cursor, 103)
      const rest = await sync(first, { cursor: firstPage.cursor, edits: [] })
      assert.equal(rest.more, false)
      assert.equal(rest.cursor, 124)
      assert.deepEqual(
        [...firstPage.changes, ...rest.changes].map((r) => r.key),
        batch.map((e) => e.key),
      )
      const firstChange = firstPage.changes[0]!
      const later = await sync(first, {
        cursor: rest.cursor,
        edits: [{ ...batch[0], mutation: randomUUID(), base: firstChange.revision, value: null }],
      })
      assert.equal(later.changes.length, 1)
      assert.equal(later.changes[0]!.value, null)
      assert.equal(later.cursor, 125)
      await t.test('large notes, retries and conflicts share a contiguous prefix', async () => {
        // Compressible in PostgreSQL, still about 190 KB per note on the wire.
        const entries = batch.slice(0, 18).map((e, i) => ({
          ...e,
          value: { ...e.value, note: String(i) + '研究记录'.repeat(15999) },
        }))
        for (let i = 0; i < entries.length; i += 6) {
          const page = await sync(second, { cursor: i, edits: entries.slice(i, i + 6) })
          assert.equal(page.cursor, i + 6)
        }

        const stale = entries
          .slice(1, -1)
          .reverse()
          .map((e) => ({
            ...e,
            value: null,
            mutation: randomUUID(),
          }))
        const remove = { ...entries.at(-1)!, base: 18, mutation: randomUUID(), value: null }
        const edits = [stale[0]!, entries[0]!, remove, ...stale.slice(1)]
        const result = await sync(second, { cursor: 0, edits })
        assert.deepEqual(result.accepted, [
          { mutation: entries[0]!.mutation, revision: 1 },
          { mutation: remove.mutation, revision: 19 },
        ])
        assert.equal(result.more, true)
        assert.ok(result.conflicts.length > 0 && result.conflicts.length < stale.length)
        assert.ok(Buffer.byteLength(JSON.stringify(result)) < 3_100_000)
        assert.deepEqual(await sync(second, { cursor: 0, edits }), result)

        const keys = result.conflicts.map((r) => r.key)
        while (keys.length < stale.length) {
          const next = await sync(second, { cursor: 19, edits: stale.slice(keys.length) })
          assert.equal(next.more, false)
          assert.ok(next.conflicts.length)
          keys.push(...next.conflicts.map((r) => r.key))
        }
        assert.deepEqual(
          keys,
          stale.map((e) => e.key),
        )

        const rows = [...result.changes]
        let page = result
        while (page.more) {
          const cursor = page.cursor
          page = await sync(second, { cursor, edits: [] })
          assert.ok(page.cursor > cursor)
          rows.push(...page.changes)
        }
        assert.equal(page.cursor, 19)
        assert.deepEqual(
          rows.map((r) => r.key),
          entries.map((e) => e.key),
        )
        assert.deepEqual(
          rows.map((r) => r.value),
          [...entries.slice(0, -1).map((e) => e.value), null],
        )
      })

      await t.test(
        'a mutation cannot identify different live rows or tombstones in the same account',
        async () => {
          const mutation = randomUUID()
          const item = { table: 'queries', mutation, key: 'a'.repeat(64), base: 0, value: null }
          const edits = [item, { ...item, key: 'b'.repeat(64) }]
          const outcomes = await Promise.allSettled(
            edits.map((row) => sync(first, { cursor: 125, edits: [row] })),
          )
          assert.equal(outcomes.filter((row) => row.status === 'fulfilled').length, 1)
          const failure = outcomes.find((row) => row.status === 'rejected')
          assert.equal(failure?.reason.message, 'IDEMPOTENCY_CONFLICT')
          assert.equal(failure?.reason.status, 409)
          const page = await sync(first, { cursor: 125, edits: [] })
          assert.equal(page.cursor, 126)
          assert.equal(page.changes.length, 1)
          assert.equal(page.changes[0]?.mutation, mutation)
          const replay = edits.find((row) => row.key === page.changes[0]?.key)!
          assert.deepEqual((await sync(first, { cursor: 126, edits: [replay] })).accepted, [
            { mutation, revision: 126 },
          ])
          // An acknowledgement must advance its base, including a retry.
          const replace = { ...replay, base: 126, mutation: randomUUID() }
          const reassign = { ...replay, key: 'c'.repeat(64) }
          for (const batch of [[{ ...replay, base: 126 }], [replace, reassign], [reassign, replace]]) {
            await assert.rejects(sync(first, { cursor: 126, edits: batch }), /IDEMPOTENCY_CONFLICT/)
            assert.deepEqual(await sync(first, { cursor: 125, edits: [] }), page)
          }
          const another = { ...item, key: 'c'.repeat(64), mutation: randomUUID() }
          await assert.rejects(
            sync(first, { cursor: 126, edits: [another, { ...edit, mutation, base: 3 }] }),
            /IDEMPOTENCY_CONFLICT/,
          )
          assert.equal((await sync(first, { cursor: 126, edits: [] })).changes.length, 0)
          assert.equal((await sync(second, { cursor: 19, edits: [item] })).accepted.length, 1)
        },
      )

      const profile = {
        id: 'm' + randomUUID().replaceAll('-', ''),
        model: 'byok',
        base_url: 'https://api.example.org/v1',
        reasoning: false,
      }
      const data = {
        action: 'save',
        profile,
        id: profile.id,
        label: 'One',
        key,
        store: true,
        version: 0,
      }
      const models = await updateModel(first, data)
      assert.equal(models[0]!.has_key, true)
      assert.equal(models[0]!.is_default, true)
      assert(!JSON.stringify(models).includes(key))
      assert(!JSON.stringify(await sql`select * from models where owner=${first}`).includes(key))
      assert.deepEqual(await listModels(second), [])
      await assert.rejects(checkInput(second, { profile, version: 1 }, false), /NOT_FOUND/)
      await assert.rejects(
        checkInput(
          first,
          { profile: { ...profile, base_url: 'https://other.example.org' }, version: 1 },
          true,
        ),
        /MODEL_CHANGED/,
      )
      assert.equal((await checkInput(first, { profile, version: 1 }, true)).key, key)
      await sql.begin(async (tx) => {
        const jobId = randomUUID()
        for (const once of [false, true]) {
          const bound = await bindModel(
            tx,
            first,
            { model_id: profile.id, version: 1, ...(once ? { key } : {}) },
            jobId,
          )
          assert.equal(bound.version, once ? null : 1)
          assert.equal(
            await jobKey(tx, {
              owner: first,
              id: jobId,
              profile,
              model_version: bound.version,
              one_time_key: bound.once,
            }),
            key,
          )
        }
      })
      const otherKey = randomBytes(24).toString('hex')
      await updateModel(first, { ...data, version: 1, key: otherKey })
      await assert.rejects(updateModel(first, { ...data, version: 1 }), /MODEL_CHANGED/)
      assert.equal((await checkInput(first, { profile, version: 2 }, false)).key, otherKey)
      const cleared = await updateModel(first, { id: profile.id, version: 2, action: 'clear' })
      assert.equal(cleared[0]!.has_key, false)
      assert.deepEqual(await updateModel(first, { id: profile.id, version: 3, action: 'delete' }), [])
    } finally {
      await sql`delete from accounts where id in (${first},${second})`
      await sql.end()
    }
  },
)

test('the account JSON limit applies to streamed bytes even without a trustworthy length', async () => {
  const bytes = new TextEncoder().encode('{"note":"湖"}')
  const init = {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    duplex: 'half' as const,
  }
  for (const length of [undefined, '1']) {
    let stopped = false
    const headers = new Headers(init.headers)
    if (length) headers.set('content-length', length)
    const body = new ReadableStream<Uint8Array>({
      start(c) {
        c.enqueue(bytes.slice(0, -1))
        c.enqueue(bytes.slice(-1))
      },
      cancel() {
        stopped = true
      },
    })
    const request = new Request('https://papers.example', { ...init, body, headers })
    await assert.rejects(json(request, bytes.length - 1), { message: 'REQUEST_TOO_LARGE', status: 413 })
    assert(stopped)
  }
  const exact = new Request('https://papers.example', { ...init, body: bytes })
  assert.deepEqual(await json(exact, bytes.length), { note: '湖' })
  await assert.rejects(
    json(new Request('https://papers.example', { ...init, body: bytes.slice(0, -1) })),
    {
      message: 'INVALID_REQUEST',
      status: 400,
    },
  )
})

import test from 'node:test'
import assert from 'node:assert/strict'
import { createHash, randomUUID } from 'node:crypto'
import { mergePdfPositions } from '../../contracts/position.ts'
import { Core } from '../../paperdata/reader/core.ts'
import { reconcile, prepare } from '../src/library/exchange.ts'
import type { SyncBatch, SyncResult, Remote } from '../../contracts/library.ts'

const hash = (s: string) => createHash('sha256').update(s).digest('hex')
const core = await Core.open()

test('three-way merge preserves notes, labels, reading and tombstones', () => {
  const base = { note: 'base', version: 1, saved: 0, read: false, opened: 0, tags: ['n'] }
  const local = { ...base, read: true, tags: ['n', 'a'] }
  const remote = { ...base, version: 2, note: 'new', tags: ['n', 'b'] }
  assert.deepEqual(reconcile(core, 'papers', base, local, remote), {
    value: { ...remote, read: true, tags: ['n', 'b', 'a'] },
    conflict: false,
    changed: true,
  })
  assert.equal(reconcile(core, 'papers', base, { ...local, note: 'different' }, remote).conflict, true)
  assert.equal(reconcile(core, 'papers', base, local, null).value, null)
})

test('PDF reading positions merge independently of text scroll and notes, and clear with history', () => {
  const base = { opened: 1, saved: 0, note: '', version: 0 }
  const pdfPosition = { sha256: hash('pdf'), page: 7, at: 23 }
  const remote = { ...base, note: 'newer', position: { at: 25 }, version: 1 }
  assert.deepEqual(reconcile(core, 'papers', base, { ...base, pdfPosition }, remote).value, {
    ...remote,
    pdfPosition,
  })
  assert.deepEqual(
    reconcile(core, 'papers', base, { ...base, opened: 0 }, { ...remote, pdfPosition }).value,
    {
      ...base,
      opened: 0,
      note: 'newer',
      version: 1,
    },
  )
})

test('the full copy and excerpts settle on the same scope after simultaneous edits', () => {
  const base = { opened: 12 }
  const whole = { sha256: hash('source'), page: 12, at: 41 }
  const excerpt = { ...whole, first: 2, last: 5, page: 4 }
  const expected = { ...excerpt, others: [whole] }
  for (const [local, remote] of [
    [whole, excerpt],
    [excerpt, whole],
  ] as const) {
    const result = reconcile(
      core,
      'papers',
      base,
      { ...base, pdfPosition: local },
      { ...base, pdfPosition: remote },
    )
    assert.deepEqual(result.value?.pdfPosition, expected)
    assert.deepEqual(mergePdfPositions(local, remote), expected)
  }
})

test('a new revision with the same content cannot silently discard a local deletion', () => {
  const base = { opened: 3, note: 'note', tags: ['a'] }
  assert.deepEqual(reconcile(core, 'papers', base, null, { tags: ['a'], note: 'note', opened: 3 }), {
    value: null,
    conflict: false,
    changed: true,
  })
  const remote = { ...base, note: 'new' }
  assert.deepEqual(reconcile(core, 'papers', base, null, remote), {
    value: remote,
    conflict: true,
    changed: false,
  })
})

test('the response can stop at a conflict but cannot silently skip an edit or a revision', async () => {
  const edit = (key: string) => ({
    table: 'papers' as const,
    key,
    mutation: randomUUID(),
    value: null,
    base: 0,
  })
  const a = edit('acl-2023-short.133'),
    b = edit('aaai-2023-25070')
  const batch: SyncBatch = { edits: [a, b], cursor: 0 }
  const first: Remote = { table: a.table, key: a.key, revision: 1, mutation: randomUUID(), value: null }
  const reply: SyncResult = {
    accepted: [],
    conflicts: [first],
    changes: [first],
    cursor: 1,
    more: false,
  }
  assert.deepEqual((await prepare(batch, reply))?.rows, [first])
  const ack = { mutation: b.mutation, revision: 2 }
  const second = { table: b.table, key: b.key, ...ack, value: null }
  assert.deepEqual(
    (await prepare(batch, { ...reply, accepted: [ack], changes: [first, second], cursor: 2 }))?.rows,
    [second, first],
  )
  for (const bad of [
    { ...reply, conflicts: [{ ...first, key: b.key }] },
    { ...reply, changes: [{ ...first, value: undefined }] },
    { ...reply, changes: [{ ...first, key: b.key }] },
    { ...reply, changes: [{ ...first, mutation: randomUUID() }] },
    { ...reply, changes: [{ ...first, revision: 2, value: { note: 'incomplete' } }], cursor: 2 },
    { ...reply, changes: [first, first] },
    { ...reply, cursor: 2 },
    { ...reply, conflicts: [], accepted: [ack] },
    { ...reply, conflicts: [first, first] },
    { ...reply, changes: [], cursor: 0, more: true },
  ])
    await assert.rejects(prepare(batch, bad as SyncResult))
})

import test from 'node:test'
import assert from 'node:assert/strict'
import { createHash, randomUUID } from 'node:crypto'
import { mergePdfPositions } from '../../contracts/position.ts'
import { Core } from '../../paperdata/reader/core.ts'
import { reconcile, prepare, resolve } from '../src/library/exchange.ts'
import type { SyncBatch, SyncResult, Remote } from '../../contracts/library.ts'

const hash = (s: string) => createHash('sha256').update(s).digest('hex')
const core = await Core.open()

test('a reviewed draft can only replace the note that the reader saw', () => {
  const local = { version: 7, note: 'local', tags: ['old'] }
  const remote = { version: 3, note: 'web' }
  const current = { ...remote, version: 4, opened: 91, tags: ['new'] }
  const choose = resolve.bind(null, core, 'papers', local, remote)
  assert.deepEqual(choose(current, 'combine_notes', 98), {
    value: { ...current, note: 'web\n\nlocal', modified: 98, version: 8 },
    changed: true,
    conflict: false,
  })
  assert.equal(choose(current, 'use_local', 98).value?.version, 8)
  for (const row of [null, { ...current, note: 'third edit' }]) {
    assert.deepEqual(choose(row, 'use_local', 98), { value: row, changed: false, conflict: true })
    assert.equal(choose(row, 'combine_notes', 98).conflict, true)
  }
  assert.equal(resolve(core, 'papers', null, remote, current, 'use_local', 98).conflict, true)
  assert.equal(resolve(core, 'papers', local, null, current, 'use_local', 98).conflict, true)
})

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
  const undo = { ...local, version: 3 }
  assert.deepEqual(reconcile(core, 'papers', base, undo, remote, true), {
    value: { ...remote, read: true, tags: ['n', 'b', 'a'] },
    conflict: true,
    changed: true,
  })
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

test('resuming the whole document after another device clears history leaves old excerpts cleared', () => {
  const sha256 = hash('paper')
  const other = { sha256: hash('prior source'), page: 5, at: 30 }
  const excerpt = { sha256, page: 3, at: 33, first: 2, last: 4 }
  const whole = { sha256, page: 10, at: 31 }
  const pdfPosition = mergePdfPositions(mergePdfPositions(whole, other), excerpt)
  const base = { opened: 33, version: 1, note: 'keep', pdfPosition }
  const next = { ...whole, page: 11, at: 37 }
  const offline = { ...base, opened: 37, pdfPosition: mergePdfPositions(pdfPosition, next) }
  const cleared = { opened: 0, version: 1, note: 'keep' }
  assert.deepEqual(reconcile(core, 'papers', base, offline, cleared), {
    value: { ...cleared, opened: 37, pdfPosition: next },
    changed: true,
    conflict: false,
  })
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

test('a repeated event can reorder fields but cannot change a note or its revision', async () => {
  const key = 'acl-2023-short.133'
  const row = {
    card: {
      id: key,
      title: 'Research note',
      authors: ['Alice'],
      topic: null,
      track: null,
      presentation: null,
      status: 'published',
      venue: 'ACL',
      year: 2023,
    },
    snapshot: hash('release'),
    note: '保存原文',
    tags: ['reading'],
    modified: 70,
    version: 1,
    saved: 70,
    opened: 0,
    read: false,
  }
  const edit = { table: 'papers' as const, key, base: 0, mutation: randomUUID(), value: row }
  const sent = { cursor: 0, edits: [edit] }
  const ack = { mutation: edit.mutation, revision: 3 }
  const change = {
    table: edit.table,
    key,
    ...ack,
    value: Object.fromEntries(Object.entries(row).reverse()),
  }
  const reply = { cursor: 3, accepted: [ack], more: false, changes: [change], conflicts: [] }
  assert.equal((await prepare(sent, reply))?.rows[0]?.value?.note, row.note)
  const altered = { ...change, value: { ...row, note: 'unrelated' } }
  await assert.rejects(prepare(sent, { ...reply, changes: [altered] }), /INVALID_SYNC/)
  await assert.rejects(
    prepare(sent, { ...reply, cursor: 4, changes: [{ ...change, revision: 4 }] }),
    /INVALID_SYNC/,
  )
  // The server ran out of room for conflicts before reaching the
  // second edit. Its earlier upload can still appear in the change feed.
  const other = { ...edit, key: 'acl-2023-short.44', mutation: randomUUID(), value: null }
  const first = { ...other, revision: 1, mutation: randomUUID() }
  const partial = { ...reply, accepted: [], conflicts: [first], changes: [first, change] }
  const attempt = { cursor: 0, edits: [other, edit] }
  assert.equal((await prepare(attempt, partial))?.rows[0]?.value?.note, row.note)
  for (const damaged of [altered, { ...change, value: null }]) {
    await assert.rejects(prepare(attempt, { ...partial, changes: [first, damaged] }), /INVALID_SYNC/)
  }
  const newer = { ...altered, mutation: randomUUID(), revision: 4 }
  assert.equal(
    (await prepare(sent, { ...reply, cursor: 4, changes: [newer] }))?.rows[0]?.value?.note,
    'unrelated',
  )
})

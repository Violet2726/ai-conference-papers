import type {
  RecordValue,
  Remote,
  Restorable,
  SyncBatch,
  SyncResult,
} from '../../../contracts/library.ts'
import { validateRecord } from '../../../contracts/backup.ts'
import { Core } from '../../../paperdata/reader/core.ts'

type Decision = { value: RecordValue; conflict: boolean; changed: boolean }
export type Resolution = 'use_local' | 'combine_notes' | 'keep_current'
const encode = (data: object) => new TextEncoder().encode(JSON.stringify(data))

export function reconcile(
  core: Core,
  table: Restorable,
  base: RecordValue,
  local: RecordValue,
  remote: RecordValue,
  unconfirmed = false,
) {
  return core.scalar<Decision>({ op: 'reconcile' }, encode({ table, base, local, remote, unconfirmed }))
}

export function resolve(
  core: Core,
  table: Restorable,
  local: RecordValue,
  remote: RecordValue,
  current: RecordValue,
  choice: Exclude<Resolution, 'keep_current'>,
  at: number,
) {
  return core.scalar<Decision>(
    { op: 'resolve_conflict' },
    encode({ table, local, remote, current, choice, at }),
  )
}

// Compile and check the entire page before opening an IndexedDB transaction.
// The only work inside a pending edit callback is a synchronous three-way merge.
export async function prepare(sent: SyncBatch, reply: SyncResult) {
  if (
    sent.edits.length === 0 &&
    reply.cursor === sent.cursor &&
    reply.more === false &&
    [reply.accepted, reply.conflicts, reply.changes].every((a) => Array.isArray(a) && !a.length)
  )
    return
  const core = await Core.open()
  const rows = core.scalar<Remote[]>({ op: 'sync_page' }, encode({ sent, reply }))
  for (const row of rows) {
    if (row.value === null) continue
    const record = await validateRecord(row.table, row.value)
    if (record.key !== row.key) throw new Error('INVALID_SYNC')
    row.value = record.value as RecordValue
  }
  return { rows, reconcile: reconcile.bind(null, core) }
}

import { ref, shallowRef } from 'vue'
import { accountCall, account, expired, owner, restoreAccount } from '../account/session.ts'
import { announce, connect, queueEdit, restore, subscribe, type PendingEdit } from './database.ts'
import { type Batch, type Restorable } from '../../../contracts/library.ts'
import type { Edit, Remote, RecordValue, SyncBatch, SyncResult } from '../../../contracts/library.ts'
import { prepare, resolve, type Resolution } from './exchange.ts'
import { Core } from '../../../paperdata/reader/core.ts'
import { validateRecord } from '../../../contracts/backup.ts'
export const syncing = ref(false),
  offline = ref(false),
  syncReset = ref(false),
  syncFailed = ref(false),
  lastSync = ref(0),
  pendingCount = ref(0)
export type Dispute = PendingEdit & { remote: RecordValue }
export const conflicts = shallowRef<Dispute[]>([])
const tables = ['papers', 'queries', 'translations'] as const
const stores = [...tables, 'outbox', 'remote', 'sync', 'disputes']
function done(tx: IDBTransaction) {
  return new Promise<void>((resolve, reject) => {
    tx.oncomplete = () => resolve()
    tx.onabort = () => reject(tx.error ?? new Error('SYNC_STORAGE'))
  })
}
const statusTables = ['outbox', 'sync', 'disputes']
function readStatus(tx: IDBTransaction) {
  const review = tx.objectStore('sync').get('review')
  const count = tx.objectStore('outbox').count()
  const disputes = tx.objectStore('disputes').getAll()
  tx.addEventListener('complete', () => {
    syncReset.value = review.result === true
    pendingCount.value = count.result
    conflicts.value = disputes.result
  })
}
async function localStatus(db: IDBDatabase) {
  const tx = db.transaction(statusTables)
  readStatus(tx)
  await done(tx)
}
async function input(db: IDBDatabase) {
  const tx = db.transaction([...statusTables, 'remote'])
  readStatus(tx)
  const cursor = tx.objectStore('sync').get('cursor')
  const edits: Edit[] = []
  let size = 0
  const req = tx.objectStore('outbox').openCursor()
  req.onsuccess = () => {
    const c = req.result
    if (!c || edits.length === 100) return
    const row: PendingEdit = c.value
    size += new TextEncoder().encode(JSON.stringify(row)).length + 40
    if (size > 1400000 && edits.length) return
    const shadow = tx.objectStore('remote').get(c.key)
    shadow.onsuccess = () => {
      edits.push({ ...row, base: shadow.result?.revision ?? 0 })
      c.continue()
    }
  }
  await done(tx)
  // Match the server's canonical wire record before a change can appear
  // again in the same response. Old drafts may still carry empty tag lists.
  for (const edit of edits) {
    if (edit.value === null) continue
    const record = await validateRecord(edit.table, edit.value)
    if (record.key !== edit.key) throw new Error('INVALID_SYNC')
    edit.value = record.value as RecordValue
  }
  return { edits, cursor: Number(cursor.result ?? 0) }
}

async function apply(db: IDBDatabase, sent: SyncBatch, result: SyncResult) {
  const page = await prepare(sent, result)
  if (!page) return
  const tx = db.transaction(stores, 'readwrite')
  const out = tx.objectStore('outbox'),
    remote = tx.objectStore('remote')
  const sync = tx.objectStore('sync')
  const cursor = sync.get('cursor')
  cursor.onsuccess = () => sync.put(Math.max(cursor.result ?? 0, result.cursor), 'cursor')
  const touched = new Set<Restorable>()
  for (const row of page.rows) {
    const { table, key } = row,
      id = [table, key]
    const shadow = remote.get(id),
      pending = out.get(id)
    pending.onsuccess = () => {
      const prior: Remote | undefined = shadow.result,
        edit: PendingEdit | undefined = pending.result
      if (prior && prior.revision >= row.revision) return
      remote.put(row, id)
      let value = row.value
      if (edit) {
        const submitted = sent.edits.find((e) => e.key === key && e.table === table)
        if (edit.mutation === row.mutation) {
          out.delete(id)
          return
        }
        // A newer local edit may have arrived while the response was in flight.
        if (submitted?.mutation === row.mutation) return
        const merged = page.reconcile(table, prior?.value ?? null, edit.value, row.value)
        value = merged.value
        if (merged.conflict)
          tx.objectStore('disputes').put({ ...edit, remote: row.value }, edit.mutation)
        if (!merged.changed) out.delete(id)
        else queueEdit(tx, table, key, value ?? undefined)
      }
      if (value === null) tx.objectStore(table).delete(key)
      else tx.objectStore(table).put(value, key)
      touched.add(table)
    }
  }
  await done(tx)
  for (const collection of touched) announce({ collection, key: null })
}

let timer: ReturnType<typeof setTimeout> | undefined
let running: Promise<void> | undefined
let dirty = false
function schedule(after = 700) {
  clearTimeout(timer)
  if (syncReset.value) return
  timer = setTimeout(() => void syncNow(), after)
}
async function reviewRequired(db: IDBDatabase, required: boolean) {
  const tx = db.transaction('sync', 'readwrite')
  if (required) tx.objectStore('sync').put(true, 'review')
  else tx.objectStore('sync').delete('review')
  await done(tx)
}
async function run(reviewed: boolean) {
  const db = await connect()
  if (!db) throw new Error('SYNC_STORAGE')
  let more = true
  do {
    dirty = false
    const batch = await input(db)
    // These drafts belong to the cached owner. A failed session check must
    // not hide them, and no batch leaves the device before that check.
    if (!account.value || expired.value) await restoreAccount()
    if (syncReset.value && !reviewed) throw new Error('SYNC_RESET')
    const result = await accountCall<SyncResult>('library', batch).catch(async (error: unknown) => {
      if (error instanceof Error && error.message === 'SYNC_RESET') {
        syncReset.value = true
        await reviewRequired(db, true)
      }
      throw error
    })
    await apply(db, batch, result)
    more = result.more || batch.edits.length > 0
  } while (more || dirty)
  if (syncReset.value) await reviewRequired(db, false)
  lastSync.value = Date.now()
  syncReset.value = false
  offline.value = false
  syncFailed.value = false
}
export function syncNow(reviewed = false) {
  if (!owner) return Promise.resolve()
  if (running) return running
  clearTimeout(timer)
  if (!navigator.onLine) {
    offline.value = true
    syncFailed.value = false
    return connect()
      .then((db) => db && localStatus(db))
      .catch(() => {
        syncFailed.value = true
      })
  }
  syncing.value = true
  const task = navigator.locks
    ? navigator.locks.request('papers.sync.' + owner, () => run(reviewed))
    : run(reviewed)
  running = task
    .catch(() => {
      syncFailed.value = navigator.onLine && !expired.value
      offline.value = true
    })
    .finally(() => {
      syncing.value = false
      running = undefined
      if (!expired.value && document.visibilityState === 'visible' && navigator.onLine) {
        if (dirty && !offline.value) schedule()
        else if (offline.value) schedule(30000)
      }
    })
  return running
}

export function startSync() {
  if (!owner) return
  subscribe(({ collection }) => {
    if (collection === 'operations') return
    pendingCount.value = Math.max(1, pendingCount.value)
    dirty = true
    if (!running) schedule()
  })
  window.addEventListener('offline', () => {
    syncFailed.value = false
    offline.value = true
    clearTimeout(timer)
  })
  window.addEventListener('online', () => {
    if (!syncReset.value) void syncNow()
  })
  window.addEventListener('focus', () => schedule(150))
  window.addEventListener('pageshow', (e) => {
    if (e.persisted) schedule(150)
  })
  setInterval(() => {
    if (
      !document.hidden &&
      navigator.onLine &&
      !expired.value &&
      !running &&
      Date.now() - lastSync.value >= 45000
    )
      schedule(100)
  }, 60000)
  document.addEventListener('visibilitychange', () => {
    if (!syncReset.value && (document.visibilityState === 'visible' || dirty)) void syncNow()
  })
  void syncNow()
}
// A newer value (including a tombstone) is returned for review. Only a
// committed resolution removes the dispute or queues an outgoing mutation.
export async function resolveConflict(
  item: Dispute,
  choice: Resolution,
): Promise<RecordValue | undefined> {
  const reviewed = JSON.stringify(item)
  const db = await connect()
  if (!db || !owner) throw new Error('SYNC_STORAGE')
  const { table, key } = item
  const core = choice === 'keep_current' ? undefined : await Core.open()
  if (core) {
    for (const value of [item.value, item.remote])
      if (value !== null && (await validateRecord(table, value)).key !== key)
        throw new Error('INVALID_SYNC')
  }
  const tx = db.transaction(stores, 'readwrite')
  const disputes = tx.objectStore('disputes')
  const stored = disputes.get(item.mutation)
  const store = tx.objectStore(table)
  const current = store.get(key)
  let obsolete = false,
    changed = false,
    latest: RecordValue | undefined
  current.onsuccess = () => {
    const row: Dispute | undefined = stored.result
    if (!row || JSON.stringify(row) !== reviewed) {
      obsolete = true
      return
    }
    if (core && choice !== 'keep_current') {
      const decision = resolve(
        core,
        table,
        row.value,
        row.remote,
        current.result ?? null,
        choice,
        Date.now(),
      )
      if (decision.conflict) {
        latest = decision.value
        return
      }
      if (decision.changed) {
        const value = decision.value
        if (value === null) store.delete(key)
        else store.put(value, key)
        queueEdit(tx, table, key, value)
        changed = true
      }
    }
    disputes.delete(item.mutation)
  }
  await done(tx)
  if (obsolete) {
    await localStatus(db)
    throw new Error('DISPUTE_CHANGED')
  }
  if (latest !== undefined) return latest
  conflicts.value = conflicts.value.filter((c) => c.mutation !== item.mutation)
  if (changed) {
    announce({ collection: table, key })
    await syncNow()
  }
}

export async function importAnonymous() {
  if (!owner) throw new Error('CLOUD_SIGN_IN')
  await syncNow()
  if (offline.value || expired.value) throw new Error('CLOUD_UNAVAILABLE')
  const rows = await new Promise<{ table: Restorable; value: unknown }[]>((resolve, reject) => {
    const req = indexedDB.open('conference-papers')
    req.onupgradeneeded = () => req.transaction?.abort()
    req.onerror = () => (req.error?.name === 'AbortError' ? resolve([]) : reject(req.error))
    req.onsuccess = () => {
      const db = req.result
      const tx = db.transaction([...tables], 'readonly')
      const groups = tables.map((table) => ({ table, rows: tx.objectStore(table).getAll() }))
      tx.oncomplete = () => {
        db.close()
        resolve(groups.flatMap((g) => g.rows.result.map((value) => ({ table: g.table, value }))))
      }
      tx.onabort = () => {
        db.close()
        reject(tx.error)
      }
    }
  })
  const batch: Batch[] = []
  for (const { table, value } of rows) batch.push(await validateRecord(table, value))
  const kept = await restore(batch)
  await syncNow()
  if (offline.value || expired.value || pendingCount.value || conflicts.value.length)
    throw new Error('IMPORT_PENDING')
  return { added: batch.length - kept.length, skipped: kept.length }
}

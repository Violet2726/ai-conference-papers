import { currentWorkspace, owner } from '../account/session.ts'
import { shallowRef } from 'vue'
import type { Records } from '../../../contracts/backup.ts'
import { fail } from '../../../contracts/catalog.ts'
import { libraryTables } from '../../../contracts/library.ts'
export const collections = [...libraryTables, 'operations'] as const
type Collection = (typeof collections)[number]
type Mutate<T> = (present: T | undefined) => T | undefined
// A sync page carries keys only. Older tabs see key:null and refresh the
// collection. Never broadcast a draft or replay a remote page as a local edit.
export type Change = { collection: Collection; key: string | null; synced?: string[] }
const cacheName = owner ? 'conference-papers:' + owner : 'conference-papers'
const clone = <T>(v: T): T => JSON.parse(JSON.stringify(v))
export const storageMode = shallowRef<'opening' | 'persistent' | 'temporary' | 'closed'>('opening')
let ready: Promise<IDBDatabase | undefined> | undefined
const volatile = new Map(collections.map((name) => [name, new Map<string, unknown>()]))
const observers = new Set<(x: Change) => void>()
let channel: BroadcastChannel | undefined
export function subscribe(fn: (x: Change) => void) {
  observers.add(fn)
  return () => observers.delete(fn)
}
function emit(x: Change) {
  for (const watch of observers) watch(x)
}
export function announce(x: Change) {
  try {
    channel?.postMessage(x)
  } catch {
    /* Other tabs also reload on focus. */
  }
  emit(x)
}
function openDatabase() {
  return new Promise<IDBDatabase | undefined>((resolve) => {
    function temporary() {
      storageMode.value = 'temporary'
      resolve(undefined)
    }
    try {
      const req = indexedDB.open(cacheName, 1)
      req.onblocked = () => {
        // A blocked open can still upgrade and succeed later. Once this tab
        // accepts temporary writes it must never switch stores or join sync.
        req.onupgradeneeded = () => req.transaction?.abort()
        req.onsuccess = () => req.result.close()
        temporary()
      }
      req.onerror = temporary
      req.onupgradeneeded = () => {
        if (owner)
          for (const name of ['outbox', 'remote', 'disputes', 'sync']) req.result.createObjectStore(name)
        for (const table of collections) {
          const store = req.result.createObjectStore(table)
          if (table === 'translations') store.createIndex('paper', 'paperId')
        }
      }
      req.onsuccess = () => {
        const db = req.result
        db.onversionchange = db.onclose = () => {
          db.close()
          channel?.close()
          storageMode.value = 'closed'
        }
        try {
          channel = new BroadcastChannel(cacheName)
          channel.onmessage = ({ data }) => {
            if (
              collections.includes(data?.collection) &&
              (typeof data.key === 'string' || data.key === null) &&
              (data.synced === undefined ||
                (data.key === null &&
                  Array.isArray(data.synced) &&
                  data.synced.every((key: unknown) => typeof key === 'string')))
            )
              emit(data)
          }
        } catch {
          /* Focus refresh remains available. */
        }
        storageMode.value = 'persistent'
        resolve(db)
      }
    } catch {
      temporary()
    }
  })
}
export function connect() {
  return (ready ??= openDatabase())
}
export async function discardAccountCache() {
  if (!owner) return true
  const db = await connect().catch(() => undefined)
  // A suspended tab can keep deleteDatabase blocked. Empty this one
  // namespace atomically while our connection is still open.
  const emptied =
    db &&
    (await new Promise<boolean>((resolve) => {
      const tx = db.transaction(db.objectStoreNames, 'readwrite', { durability: 'strict' })
      tx.oncomplete = () => resolve(true)
      tx.onabort = () => resolve(false)
      for (const name of db.objectStoreNames) tx.objectStore(name).clear()
    }).catch(() => false))
  channel?.close()
  db?.close()
  return new Promise<boolean>((resolve) => {
    const removal = indexedDB.deleteDatabase(cacheName)
    removal.onsuccess = () => resolve(true)
    removal.onblocked = removal.onerror = () => resolve(!!emptied)
  }).catch(() => !!emptied)
}
function read<T>(db: IDBDatabase, table: Collection, query: (store: IDBObjectStore) => IDBRequest<T>) {
  return new Promise<T>((resolve, reject) => {
    const tx = db.transaction(table, 'readonly')
    const req = query(tx.objectStore(table))
    tx.oncomplete = () => resolve(req.result)
    tx.onabort = () => reject(tx.error ?? new Error('storage aborted'))
  })
}
export async function sizeOf(table: Collection) {
  const db = await connect()
  return db ? read(db, table, (store) => store.count()) : volatile.get(table)!.size
}
function localRows<T>(table: Collection): T[] {
  return Array.from(volatile.get(table)!.values(), (v) => clone(v) as T)
}
// Count unresolved edits in the same snapshot as the exported records.
// Neither the conflict copies nor operation receipts enter the backup.
export async function readLibrary(withTranslations = false): Promise<Records & { unresolved: number }> {
  const db = await connect()
  if (!db)
    return {
      papers: localRows('papers'),
      queries: localRows('queries'),
      translations: withTranslations ? localRows('translations') : [],
      unresolved: 0,
    }
  return new Promise((resolve, reject) => {
    const tables = ['papers', 'queries']
    if (withTranslations) tables.push('translations')
    if (owner) tables.push('disputes')
    const tx = db.transaction(tables, 'readonly')
    const papers = tx.objectStore('papers').getAll()
    const queries = tx.objectStore('queries').getAll()
    const translations = withTranslations ? tx.objectStore('translations').getAll() : undefined
    const unresolved = owner ? tx.objectStore('disputes').count() : undefined
    tx.onabort = () => reject(tx.error ?? new Error('storage aborted'))
    tx.oncomplete = () =>
      resolve({
        papers: papers.result,
        queries: queries.result,
        translations: translations?.result ?? [],
        unresolved: unresolved?.result ?? 0,
      })
  })
}
export async function getAll<T>(table: Collection): Promise<T[]> {
  const db = await connect()
  if (!db) return localRows<T>(table)
  return read(db, table, (store) => store.getAll())
}
export async function byPaper<T extends { paperId: string }>(id: string): Promise<T[]> {
  const db = await connect()
  if (!db) return localRows<T>('translations').filter((item) => item.paperId === id)
  return read(db, 'translations', (store) => store.index('paper').getAll(id))
}
export async function getMany<T>(table: Collection, keys: string[]): Promise<(T | undefined)[]> {
  const db = await connect()
  if (!db)
    return keys.map((key) => {
      const hit = volatile.get(table)!.get(key)
      return hit === undefined ? undefined : (clone(hit) as T)
    })
  return new Promise((resolve, reject) => {
    const tx = db.transaction(table)
    const store = tx.objectStore(table)
    const reads = keys.map((key) => store.get(key))
    tx.oncomplete = () => resolve(reads.map((request) => request.result))
    tx.onabort = () => reject(tx.error ?? new Error('storage aborted'))
  })
}
export async function get<T>(table: Collection, key: string): Promise<T | undefined> {
  return (await getMany<T>(table, [key]))[0]
}
export type PendingEdit = {
  table: Restorable
  key: string
  mutation: string
  value: Record<string, unknown> | null
}
// Local edits can proceed in parallel. Only the final account erasure
// needs exclusive access. A new edit waiting behind it may belong to a
// document that is about to reload into a different namespace.
export async function libraryAccess<T>(mode: LockMode, work: () => Promise<T>): Promise<T> {
  if (!owner || !navigator.locks) return work()
  return navigator.locks.request(
    'papers.edit.' + owner,
    { mode, ifAvailable: mode === 'exclusive' },
    (lock) => {
      if (!lock) throw new Error('LIBRARY_BUSY')
      if (!currentWorkspace()) throw new Error('ACCOUNT_CHANGED')
      return work()
    },
  )
}
function writing<T>(
  db: IDBDatabase,
  tables: string[],
  prepare: (tx: IDBTransaction, resolve: (value: T) => void, reject: (reason: unknown) => void) => void,
) {
  return libraryAccess(
    'shared',
    () =>
      new Promise<T>((resolve, reject) => {
        const tx = db.transaction(owner ? [...tables, 'outbox'] : tables, 'readwrite')
        tx.onabort = () => reject(tx.error ?? new Error('storage aborted'))
        try {
          prepare(tx, resolve, reject)
        } catch (error) {
          tx.abort()
          reject(error)
        }
      }),
  )
}
export function queueEdit(tx: IDBTransaction, table: Collection, key: string, value: unknown) {
  if (!owner || table === 'operations') return
  tx.objectStore('outbox').put(
    { table, key, mutation: crypto.randomUUID(), value: value === undefined ? null : clone(value) },
    [table, key],
  )
}
// Transactions never await other APIs. The revision check and the write share
// the same IDB transaction, including when another tab has the item open.
export async function change<T>(table: Collection, key: string, fn: Mutate<T>): Promise<T | undefined> {
  const db = await connect()
  if (!db) {
    const mem = volatile.get(table)!
    const current = mem.get(key) as T | undefined
    const next = fn(current)
    if (next === current) return current
    if (next === undefined) mem.delete(key)
    else mem.set(key, clone(next))
    announce({ collection: table, key })
    return next
  }
  return writing<T | undefined>(db, [table], (tx, resolve, reject) => {
    const store = tx.objectStore(table)
    const req = store.get(key)
    let result: T | undefined
    let changed = false
    let cause: unknown
    req.onsuccess = () => {
      try {
        result = fn(req.result)
        if (result === req.result) return
        changed = true
        queueEdit(tx, table, key, result)
        if (result === undefined) store.delete(key)
        else store.put(clone(result), key)
      } catch (e) {
        cause = e
        tx.abort()
      }
    }
    tx.onabort = () => reject(cause ?? tx.error ?? new Error('storage aborted'))
    tx.oncomplete = () => {
      if (changed) announce({ collection: table, key })
      resolve(result)
    }
  })
}
// Both halves of reading history must commit together. Iterate the stored
// records themselves so a newer bookmark or note from another tab survives.
export async function editHistory<T>(edit: (row: T) => T | undefined) {
  const tables = ['papers', 'queries'] as const
  const db = await connect()
  if (!db) {
    for (const table of tables) {
      const rows = volatile.get(table)!
      for (const [key, row] of rows) {
        const next = edit(row as T)
        if (next === undefined) rows.delete(key)
        else if (next !== row) rows.set(key, next)
      }
    }
  } else {
    await writing<void>(db, [...tables], (tx, resolve) => {
      tx.oncomplete = () => resolve()
      for (const table of tables) {
        const req = tx.objectStore(table).openCursor()
        req.onsuccess = () => {
          const cursor = req.result
          if (!cursor) return
          const row = cursor.value as T
          const next = edit(row)
          if (next !== row) queueEdit(tx, table, String(cursor.key), next)
          if (next === undefined) cursor.delete()
          else if (next !== row) cursor.update(next)
          cursor.continue()
        }
      }
    })
  }
  for (const collection of tables) announce({ collection, key: null })
}

export async function wipe(table: Collection) {
  const db = await connect()
  if (!db) volatile.get(table)!.clear()
  else
    await writing<void>(db, [table], (tx, resolve) => {
      const store = tx.objectStore(table)
      if (owner && table !== 'operations') {
        const keys = store.getAllKeys()
        keys.onsuccess = () => {
          for (const key of keys.result) queueEdit(tx, table, String(key), undefined)
        }
      }
      store.clear()
      tx.oncomplete = () => resolve()
    })
  announce({ collection: table, key: null })
}
import type { Batch, Restorable } from '../../../contracts/library.ts'
// Add-only restore: existing items are kept and reported, never replaced.
export async function restore(rows: Batch[]) {
  const db = await connect()
  if (!db) return fail('STORAGE_UNAVAILABLE')
  const conflicts: string[] = []
  await writing<void>(db, ['papers', 'queries', 'translations'], (tx, resolve) => {
    for (const r of rows) {
      const store = tx.objectStore(r.table)
      const check = store.getKey(r.key)
      check.onsuccess = () => {
        if (check.result !== undefined) {
          conflicts.push(r.key)
          return
        }
        store.add(clone(r.value), r.key)
        queueEdit(tx, r.table, r.key, r.value)
      }
    }
    tx.oncomplete = () => resolve()
  })
  for (const table of new Set(rows.map((r) => r.table))) announce({ collection: table, key: null })
  return conflicts
}

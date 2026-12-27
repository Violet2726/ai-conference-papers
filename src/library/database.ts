import { fail } from '../data/types.ts'
export const collections = ['papers', 'queries', 'translations', 'operations'] as const
type Collection = (typeof collections)[number]
type Mutate<T> = (present: T | undefined) => T | undefined
export type Change = { collection: Collection; key: string | null }
const clone = <T>(v: T): T => JSON.parse(JSON.stringify(v))
let database: IDBDatabase | undefined
let ready: Promise<boolean> | undefined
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
function announce(x: Change) {
  try {
    channel?.postMessage(x)
  } catch {
    /* Other tabs also reload on focus. */
  }
  emit(x)
}
export function connect() {
  return (ready ??= new Promise<boolean>((resolve) => {
    try {
      const req = indexedDB.open('conference-papers', 1)
      req.onupgradeneeded = () => {
        for (const table of collections) {
          const store = req.result.createObjectStore(table)
          if (table === 'translations') store.createIndex('paper', 'paperId')
        }
      }
      req.onsuccess = () => {
        database = req.result
        database.onversionchange = () => database?.close()
        try {
          channel = new BroadcastChannel('conference-papers')
          channel.onmessage = ({ data }) => {
            if (
              collections.includes(data?.collection) &&
              (typeof data.key === 'string' || data.key === null)
            )
              emit(data)
          }
        } catch {
          /* Focus refresh remains available. */
        }
        resolve(true)
      }
      req.onerror = () => resolve(false)
      req.onblocked = () => resolve(false)
    } catch {
      resolve(false)
    }
  }))
}
export async function sizeOf(table: Collection) {
  await connect()
  if (!database) return volatile.get(table)!.size
  return new Promise<number>((resolve, reject) => {
    const req = database!.transaction(table, 'readonly').objectStore(table).count()
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
}
export async function getAll<T>(table: Collection): Promise<T[]> {
  await connect()
  if (!database) return Array.from(volatile.get(table)!.values(), (v) => clone(v) as T)
  return new Promise((resolve, reject) => {
    const req = database!.transaction(table, 'readonly').objectStore(table).getAll()
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
}
export async function byPaper<T extends { paperId: string }>(id: string): Promise<T[]> {
  await connect()
  if (!database) return (await getAll<T>('translations')).filter((item) => item.paperId === id)
  return new Promise((resolve, reject) => {
    const req = database!
      .transaction('translations', 'readonly')
      .objectStore('translations')
      .index('paper')
      .getAll(id)
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
}
export async function get<T>(table: Collection, key: string): Promise<T | undefined> {
  await connect()
  if (!database) {
    const hit = volatile.get(table)!.get(key)
    return hit === undefined ? undefined : (clone(hit) as T)
  }
  return new Promise((resolve, reject) => {
    const req = database!.transaction(table, 'readonly').objectStore(table).get(key)
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
}
// Transactions never await other APIs. The revision check and the write share
// the same IDB transaction, including when another tab has the item open.
export async function change<T>(table: Collection, key: string, fn: Mutate<T>): Promise<T | undefined> {
  await connect()
  if (!database) {
    const mem = volatile.get(table)!
    const next = fn(mem.get(key) as T | undefined)
    if (next === undefined) mem.delete(key)
    else mem.set(key, clone(next))
    announce({ collection: table, key })
    return next
  }
  return new Promise((resolve, reject) => {
    const tx = database!.transaction(table, 'readwrite')
    const store = tx.objectStore(table)
    const req = store.get(key)
    let result: T | undefined
    let cause: unknown
    req.onsuccess = () => {
      try {
        result = fn(req.result)
        if (result === undefined) store.delete(key)
        else store.put(clone(result), key)
      } catch (e) {
        cause = e
        tx.abort()
      }
    }
    tx.onabort = () => reject(cause ?? tx.error ?? new Error('storage aborted'))
    tx.oncomplete = () => {
      announce({ collection: table, key })
      resolve(result)
    }
  })
}
// Both halves of reading history must commit together. Iterate the stored
// records themselves so a newer bookmark or note from another tab survives.
export async function editHistory<T>(edit: (row: T) => T | undefined) {
  const tables = ['papers', 'queries'] as const
  await connect()
  if (!database) {
    for (const table of tables) {
      const rows = volatile.get(table)!
      for (const [key, row] of rows) {
        const next = edit(row as T)
        if (next === undefined) rows.delete(key)
        else if (next !== row) rows.set(key, next)
      }
    }
  } else {
    await new Promise<void>((resolve, reject) => {
      const tx = database!.transaction([...tables], 'readwrite')
      tx.onabort = () => reject(tx.error ?? new Error('storage aborted'))
      tx.oncomplete = () => resolve()
      for (const table of tables) {
        const req = tx.objectStore(table).openCursor()
        req.onsuccess = () => {
          const cursor = req.result
          if (!cursor) return
          const row = cursor.value as T
          const next = edit(row)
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
  await connect()
  if (!database) volatile.get(table)!.clear()
  else
    await new Promise<void>((resolve, reject) => {
      const tx = database!.transaction(table, 'readwrite')
      tx.objectStore(table).clear()
      tx.onabort = () => reject(tx.error)
      tx.oncomplete = () => resolve()
    })
  announce({ collection: table, key: null })
}
export type Restorable = Exclude<Collection, 'operations'>
export type Batch = { table: Restorable; key: string; value: object }
// Add-only restore: existing items are kept and reported, never replaced.
export async function restore(rows: Batch[]) {
  if (!(await connect()) || !database) return fail('STORAGE_UNAVAILABLE')
  const conflicts: string[] = []
  await new Promise<void>((resolve, reject) => {
    const tx = database!.transaction(['papers', 'queries', 'translations'], 'readwrite')
    for (const r of rows) {
      const store = tx.objectStore(r.table)
      const check = store.getKey(r.key)
      check.onsuccess = () => {
        if (check.result !== undefined) {
          conflicts.push(r.key)
          return
        }
        store.add(clone(r.value), r.key)
      }
    }
    tx.onabort = () => reject(tx.error)
    tx.oncomplete = () => resolve()
  })
  for (const table of new Set(rows.map((r) => r.table))) announce({ collection: table, key: null })
  return conflicts
}

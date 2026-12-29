import { minimal, isId, isObject, isPin, fail } from '../data/types.ts'
import { checkCard, digest } from '../data/snapshot.ts'
import { queryFrom } from '../data/query.ts'
import type { Batch } from './database.ts'
import type { Entry, SavedQuery, Translation } from './library.ts'

export function translationKey(paperId: string, hash: string, target: string, model: string) {
  return digest(JSON.stringify([paperId, hash, target, model]))
}

export const byteLimit = 48 * 1024 * 1024
const recordLimit = 10000
export type Records = { papers: Entry[]; queries: SavedQuery[]; translations: Translation[] }
// Split before reaching either input limit. Every piece is independently
// verifiable and restorable. Leave room for the envelope and its checksum.
export async function backupFiles(data: Records): Promise<Blob[]> {
  const created_at = new Date().toISOString()
  const files: Blob[] = []
  let body: Record<keyof Records, object[]> = { papers: [], queries: [], translations: [] }
  let bytes = 0,
    n = 0
  async function flush() {
    const content = { kind: 'library', contract: 1, created_at, ...body }
    const checksum = await digest(JSON.stringify(content))
    const file = new Blob([JSON.stringify({ ...content, checksum }) + '\n'], {
      type: 'application/json',
    })
    if (file.size > byteLimit) fail('TOO_LARGE')
    files.push(file)
    body = { papers: [], queries: [], translations: [] }
    bytes = n = 0
  }
  const encoder = new TextEncoder()
  for (const table of ['papers', 'queries', 'translations'] as const) {
    for (const item of data[table]) {
      const size = encoder.encode(JSON.stringify(item)).byteLength + 1
      if (n > 0 && (n >= recordLimit || bytes + size > byteLimit - 1024)) await flush()
      body[table].push(item)
      bytes += size
      n++
    }
  }
  if (n || !files.length) await flush()
  return files
}
const goodTime = (v: unknown) => Number.isSafeInteger(v) && Number(v) >= 0
const bounded = (x: unknown, n = 64000): x is string => typeof x === 'string' && x.length <= n
export async function validateBackup(x: unknown): Promise<Batch[]> {
  if (
    !isObject(x) ||
    x.kind !== 'library' ||
    x.contract !== 1 ||
    typeof x.created_at !== 'string' ||
    !Number.isFinite(Date.parse(x.created_at))
  )
    return fail('INVALID_BACKUP')
  const { checksum, ...payload } = x
  if (!isPin(checksum) || (await digest(JSON.stringify(payload))) !== checksum)
    return fail('INVALID_BACKUP')
  const rows: Batch[] = [],
    keys = new Set<string>()
  for (const table of ['papers', 'queries', 'translations'] as const) {
    const list = x[table]
    if (!Array.isArray(list) || list.length + rows.length > recordLimit) fail('INVALID_BACKUP')
    for (const v of list) {
      const { key, value } = await validateRecord(table, v)
      const record = table + '/' + key
      if (keys.has(record)) fail('INVALID_BACKUP')
      keys.add(record)
      rows.push({ table, key, value })
    }
  }
  return rows
}

export async function validateRecord(table: Batch['table'], v: unknown): Promise<Batch> {
  if (!isObject(v)) fail('INVALID_BACKUP')
  let key: string, value: object
  if (table === 'papers') {
    checkCard(v.card)
    if (
      !isPin(v.snapshot) ||
      !goodTime(v.version) ||
      !goodTime(v.modified) ||
      !goodTime(v.opened) ||
      (v.searchId !== undefined && (!v.opened || !isPin(v.searchId))) ||
      !goodTime(v.saved) ||
      !bounded(v.note) ||
      (v.tags !== undefined &&
        (!Array.isArray(v.tags) || !v.tags.every((x) => bounded(x, 64) && x.trim() === x && !!x))) ||
      typeof v.read !== 'boolean'
    )
      fail('INVALID_BACKUP')
    if (v.position !== undefined) {
      const p = v.position
      if (
        !isObject(p) ||
        typeof p.section !== 'string' ||
        !['.reader-page', '.abstract-block', '.notes-area'].includes(p.section) ||
        !isPin(p.snapshot) ||
        typeof p.ratio !== 'number' ||
        !Number.isFinite(p.ratio) ||
        p.ratio < 0 ||
        p.ratio > 1 ||
        !goodTime(p.at)
      )
        fail('INVALID_BACKUP')
    }
    const pdf = v.pdfPosition
    if (
      pdf !== undefined &&
      (!isObject(pdf) ||
        !isPin(pdf.sha256) ||
        !goodTime(pdf.at) ||
        typeof pdf.page !== 'number' ||
        !Number.isSafeInteger(pdf.page) ||
        pdf.page < 1 ||
        !v.opened)
    )
      fail('INVALID_BACKUP')
    key = v.card.id
    const pos = v.position
    value = {
      ...(isObject(pdf) ? { pdfPosition: { sha256: pdf.sha256, page: pdf.page, at: pdf.at } } : {}),
      ...(isObject(pos)
        ? {
            position: { section: pos.section, ratio: pos.ratio, snapshot: pos.snapshot, at: pos.at },
          }
        : {}),
      card: minimal(v.card),
      snapshot: v.snapshot,
      version: v.version,
      modified: v.modified,
      opened: v.opened,
      ...(v.searchId ? { searchId: v.searchId } : {}),
      saved: v.saved,
      note: v.note,
      ...(Array.isArray(v.tags) && v.tags.length ? { tags: [...new Set(v.tags)] } : {}),
      read: v.read,
    }
  } else if (table === 'queries') {
    const q = queryFrom(v.query)
    if (!isPin(v.snapshot) || !goodTime(v.at) || typeof v.pinned !== 'boolean') fail('INVALID_BACKUP')
    key = await digest(JSON.stringify([v.snapshot, q]))
    if (key !== v.id) fail('INVALID_BACKUP')
    value = { id: key, snapshot: v.snapshot, query: q, at: v.at, pinned: v.pinned }
  } else {
    if (
      !isId(v.paperId) ||
      !isPin(v.sourceHash) ||
      !isPin(v.key) ||
      !goodTime(v.created) ||
      !bounded(v.title) ||
      !bounded(v.abstract, 150000) ||
      !Array.isArray(v.signals) ||
      !v.signals.every(
        (item) =>
          isObject(item) &&
          bounded(item.code, 4096) &&
          Array.isArray(item.fields) &&
          item.fields.every((name: unknown) => bounded(name, 4096)),
      ) ||
      typeof v.retainedOnly !== 'boolean' ||
      !bounded(v.model, 8200) ||
      !bounded(v.target, 64)
    )
      fail('INVALID_BACKUP')
    if (
      v.target !== 'zh-CN' ||
      !v.title ||
      !v.model ||
      v.key !== (await translationKey(v.paperId, v.sourceHash, v.target, v.model))
    )
      fail('INVALID_BACKUP')
    key = v.key
    value = {
      key,
      paperId: v.paperId,
      sourceHash: v.sourceHash,
      title: v.title,
      abstract: v.abstract,
      created: v.created,
      model: v.model,
      target: v.target,
      signals: v.signals.map(({ code, fields }) => ({ code, fields })),
      retainedOnly: v.retainedOnly,
    }
  }

  return { table, key, value }
}

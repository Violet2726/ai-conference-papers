import type { PdfPosition } from './pdf-position.ts'
import { owner } from '../account/session.ts'
import { computed, ref, shallowReactive } from 'vue'
import { minimal, isId, fail } from '../data/types.ts'
import type { Card, Query } from '../data/types.ts'
import { queryFrom } from '../data/query.ts'
import { backupFiles } from './backup.ts'
import { digest } from '../data/snapshot.ts'
import { notify, t, recordVisits } from '../ui/preferences.ts'
import { change, storageMode, editHistory, get, readLibrary, subscribe, restore } from './database.ts'
import type { Batch } from './database.ts'

export type Position = {
  section: '.reader-page' | '.abstract-block' | '.notes-area'
  ratio: number
  snapshot: string
  at: number
}
export type Entry = {
  tags?: string[]
  position?: Position
  pdfPosition?: PdfPosition
  searchId?: string
  card: Card
  snapshot: string
  saved: number
  opened: number
  read: boolean
  note: string
  version: number
  modified: number
}
export type SavedQuery = {
  id: string
  query: Query
  snapshot: string
  at: number
  pinned: boolean
}
export type Translation = {
  signals: { code: string; fields: string[] }[]
  retainedOnly: boolean
  key: string
  paperId: string
  sourceHash: string
  title: string
  abstract: string
  created: number
  model: string
  target: string
}
export const items = shallowReactive(new Map<string, Entry>())
const requests = shallowReactive(new Map<string, SavedQuery>())
export const saved = computed(() =>
  [...items.values()].filter((x) => x.saved).sort((a, b) => b.saved - a.saved),
)
export const recent = computed(() =>
  [...items.values()].filter((x) => x.opened).sort((a, b) => b.opened - a.opened),
)
export const annotated = computed(() =>
  [...items.values()].filter((x) => x.note).sort((a, b) => b.modified - a.modified),
)
export const searches = computed(() => [...requests.values()].sort((a, b) => b.at - a.at))
export const durable = computed(() => storageMode.value === 'persistent'),
  storageError = ref(false)
const compareKey = 'papers.comparison' + (owner ? '.' + owner : '')
function comparison() {
  try {
    const before: unknown = JSON.parse(localStorage.getItem(compareKey) ?? '[]')
    if (Array.isArray(before) && before.length <= 5 && before.every(isId))
      return [...new Set<string>(before)]
  } catch {
    /* Tab-only selection. */
  }
  return []
}
export const comparing = ref<string[]>(comparison())
window.addEventListener('storage', (event) => {
  if (event.key === compareKey || event.key === null) comparing.value = comparison()
})
export function setCompare(ids: string[]) {
  comparing.value = ids
  try {
    localStorage.setItem(compareKey, JSON.stringify(ids))
  } catch {
    notify(t('比较选择仅保留在此标签页', 'Comparison available in this tab only'))
  }
}
export function toggleCompare(id: string) {
  const list = comparing.value
  if (list.includes(id)) setCompare(list.filter((x) => x !== id))
  else if (list.length >= 5) notify(t('最多同时比较五篇论文', 'Compare up to five papers'))
  else setCompare([...list, id])
}
async function refresh() {
  const { papers, queries } = await readLibrary()
  items.clear()
  for (const r of papers) items.set(r.card.id, r)
  requests.clear()
  for (const s of queries) requests.set(s.id, s)
}
const error = () => {
  storageError.value = true
  if (storageMode.value !== 'closed')
    notify(t('本机读写失败，请保留草稿或导出备份。', 'Storage failed. Keep drafts or export a backup.'))
}
export async function initLibrary() {
  // A row notification must not invalidate an in-flight full refresh.
  // Apply reads in order so a concurrent edit cannot drop unrelated papers.
  let updates = refresh().catch(error)
  function enqueue(read: () => Promise<void>) {
    updates = updates.then(read).catch(error)
  }
  subscribe(({ collection, key }) => {
    if (collection !== 'queries' && collection !== 'papers') return
    if (!key) return enqueue(refresh)
    enqueue(async () => {
      if (collection === 'papers') {
        const entry = await get<Entry>('papers', key)
        if (entry) items.set(key, entry)
        else items.delete(key)
      } else {
        const query = await get<SavedQuery>('queries', key)
        if (query) requests.set(key, query)
        else requests.delete(key)
      }
    })
  })
  window.addEventListener('focus', () => enqueue(refresh))
  await updates
}
function edit(card: Card, snapshot: string, mutate: (row: Entry) => Entry) {
  return change<Entry>('papers', card.id, (x) => {
    const result = mutate({
      ...x,
      card: minimal(card),
      snapshot,
      saved: x?.saved ?? 0,
      opened: x?.opened ?? 0,
      read: x?.read ?? false,
      note: x?.note ?? '',
      version: x?.version ?? 0,
      modified: x?.modified ?? Date.now(),
    })
    if (
      !result.tags?.length &&
      !result.saved &&
      !result.note &&
      !result.opened &&
      !result.read &&
      !result.version
    )
      return
    return result
  })
}
export async function tagPaper(card: Card, snapshot: string, tag: string) {
  const label = tag.trim()
  if (!label || label.length > 64) return
  try {
    await edit(card, snapshot, (row) => {
      const tags = new Set(row.tags)
      if (tags.has(label)) tags.delete(label)
      else tags.add(label)
      return { ...row, tags: [...tags], saved: tags.size && !row.saved ? Date.now() : row.saved }
    })
  } catch {
    error()
  }
}
export async function toggleSave(card: Card, snapshot: string) {
  try {
    const result = await edit(card, snapshot, (row) => ({ ...row, saved: row.saved ? 0 : Date.now() }))
    if (result?.saved && !durable.value) notify(t('仅保存在当前标签页', 'Saved in this tab only'))
  } catch {
    error()
  }
}
export function recordedSearch(query: Query, snapshot?: string) {
  const key = JSON.stringify(query)
  return searches.value.find(
    (s) => s.snapshot === snapshot && JSON.stringify(queryFrom(s.query)) === key,
  )
}
export async function visit(card: Card, snapshot: string, query?: Query) {
  if (recordVisits.value !== 'enabled') return
  const opened = Date.now()
  // Keep a reference, never a second copy of a query the user may delete.
  // A filter change enters history only when a paper is actually opened.
  const searchId =
    query && (recordedSearch(query, snapshot)?.id ?? (await rememberQuery(query, snapshot)))
  if (recordVisits.value !== 'enabled') return
  await edit(card, snapshot, (row) => {
    if (row.opened > opened) return row
    const next = { ...row, opened }
    // A visit from notes, comparison or an identifier has no new result set.
    // Keep the last one only while its history entry still exists in this catalog.
    if (searchId) next.searchId = searchId
    else if (row.searchId && requests.get(row.searchId)?.snapshot !== snapshot) delete next.searchId
    return next
  }).catch(error)
}
export async function markRead(card: Card, snapshot: string) {
  try {
    const next = await edit(card, snapshot, (row) => ({ ...row, read: !row.read }))
    if (next) items.set(card.id, next)
    else items.delete(card.id)
  } catch {
    error()
  }
}
export async function saveNote(card: Card, snapshot: string, text: string, version: number) {
  if (text.length > 64000) fail('TOO_LARGE')
  const committed = await edit(card, snapshot, (row) => {
    if (row.version !== version && row.note !== text) {
      // The transaction sees the committed version even without BroadcastChannel.
      items.set(card.id, row)
      fail('CONFLICT')
    }
    return { ...row, note: text, version: row.version + 1, modified: Date.now() }
  })
  if (committed) items.set(card.id, committed)
  return committed
}
export async function rememberQuery(q: Query, snapshot: string, pin?: boolean) {
  if (pin === undefined && recordVisits.value === 'disabled') return
  const query = queryFrom(q)
  const id = await digest(JSON.stringify([snapshot, query]))
  try {
    await change<SavedQuery>('queries', id, (x) => ({
      id,
      query,
      snapshot,
      at: Date.now(),
      pinned: pin ?? x?.pinned ?? false,
    }))
    if (pin && !durable.value) notify(t('仅保存在当前标签页', 'Saved in this tab only'))
    const old = searches.value.filter((x) => !x.pinned).slice(20)
    await Promise.all(
      old.map((s) => change<SavedQuery>('queries', s.id, (x) => (x?.pinned ? x : undefined))),
    )
    return id
  } catch {
    error()
  }
}
export function removeQuery(id: string) {
  return change<SavedQuery>('queries', id, () => undefined).catch(error)
}
export async function clearHistory() {
  await editHistory<Entry | SavedQuery>((row) => {
    if ('pinned' in row) return row.pinned ? row : undefined
    if (!row.opened && !row.position && !row.searchId) return row
    if (!row.tags?.length && !row.saved && !row.note && !row.version && !row.read) return
    const next = { ...row, opened: 0 }
    delete next.position
    delete next.pdfPosition
    delete next.searchId
    return next
  })
  await refresh()
}
export async function makeBackup(withTranslations = false) {
  return backupFiles(await readLibrary(withTranslations))
}
export async function restoreBackup(rows: Batch[]) {
  const conflicts = await restore(rows)
  await refresh()
  return conflicts
}

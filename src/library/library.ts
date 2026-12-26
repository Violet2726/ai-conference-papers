import { computed, ref, shallowReactive } from 'vue'
import { minimal, isId, fail } from '../data/types.ts'
import type { Card, Query } from '../data/types.ts'
import { queryFrom } from '../data/query.ts'
import { backupFiles } from './backup.ts'
import { digest } from '../data/snapshot.ts'
import { notify, t, recordVisits } from '../ui/preferences.ts'
import { change, connect, get, getAll, subscribe, restore } from './database.ts'
import type { Batch } from './database.ts'

export type Position = {
  section: '.reader-page' | '.abstract-block' | '.notes-area'
  ratio: number
  snapshot: string
  at: number
}
export type Entry = {
  position?: Position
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
export const durable = ref(true),
  storageError = ref(false)
const compareKey = 'papers.comparison'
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
let epoch = 0
async function refresh() {
  const ticket = ++epoch
  const [rows, queries] = await Promise.all([getAll<Entry>('papers'), getAll<SavedQuery>('queries')])
  if (epoch !== ticket) return
  items.clear()
  for (const r of rows) items.set(r.card.id, r)
  requests.clear()
  for (const s of queries) requests.set(s.id, s)
}
const error = () => {
  storageError.value = true
  notify(t('本机写入失败，请保留草稿或导出备份。', 'Storage failed. Keep drafts or export a backup.'))
}
export async function initLibrary() {
  durable.value = await connect()
  subscribe(({ collection, key }) => {
    if (collection !== 'queries' && collection !== 'papers') return
    if (!key) {
      void refresh().catch(error)
      return
    }
    epoch++
    if (collection === 'papers')
      get<Entry>('papers', key)
        .then((x) => {
          if (x) items.set(key, x)
          else items.delete(key)
        })
        .catch(error)
    else
      get<SavedQuery>('queries', key)
        .then((x) => {
          if (x) requests.set(key, x)
          else requests.delete(key)
        })
        .catch(error)
  })
  try {
    await refresh()
  } catch {
    error()
  }
  window.addEventListener('focus', () => {
    void refresh().catch(error)
  })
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
    if (!result.saved && !result.note && !result.opened && !result.read && !result.version) return
    return result
  })
}
export async function toggleSave(card: Card, snapshot: string) {
  try {
    const result = await edit(card, snapshot, (row) => ({ ...row, saved: row.saved ? 0 : Date.now() }))
    notify(
      result?.saved
        ? durable.value
          ? t('已加入阅读清单', 'Added to reading list')
          : t('仅保存在当前标签页', 'Saved in this tab only')
        : t('已移出阅读清单', 'Removed from reading list'),
    )
  } catch {
    error()
  }
}
export function recordedSearch(query: Query, snapshot?: string) {
  const key = JSON.stringify(query)
  return searches.value.find((s) => s.snapshot === snapshot && JSON.stringify(s.query) === key)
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
    if (searchId) next.searchId = searchId
    else delete next.searchId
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
  return edit(card, snapshot, (row) => {
    if (row.version !== version && row.note !== text) fail('CONFLICT')
    return { ...row, note: text, version: row.version + 1, modified: Date.now() }
  })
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
    if (pin !== undefined)
      notify(pin ? t('已保存检索条件', 'Search saved') : t('已取消保存', 'Search unpinned'))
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
  try {
    for (const x of recent.value)
      await change<Entry>('papers', x.card.id, (row) => {
        if (!row || (!row.saved && !row.note && !row.version && !row.read)) return
        const next = { ...row, opened: 0 }
        delete next.position
        delete next.searchId
        return next
      })
    for (const x of searches.value)
      if (!x.pinned) await change<SavedQuery>('queries', x.id, (s) => (s?.pinned ? s : undefined))
    await refresh()
  } catch {
    error()
  }
}
export async function makeBackup(withTranslations = false) {
  const [papers, queries, translations] = await Promise.all([
    getAll<Entry>('papers'),
    getAll<SavedQuery>('queries'),
    withTranslations ? getAll<Translation>('translations') : [],
  ])
  return backupFiles({ papers, queries, translations })
}
export async function restoreBackup(rows: Batch[]) {
  const conflicts = await restore(rows)
  await refresh()
  return conflicts
}

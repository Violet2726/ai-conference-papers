import { reactive, computed } from 'vue'
import { items, saveNote } from './library.ts'
import type { Card } from '../data/types.ts'
import { CatalogFailure } from '../data/types.ts'
import { notify, t } from '../ui/preferences.ts'
type Draft = {
  text: string
  version: number
  state: 'clean' | 'draft' | 'busy' | 'conflict' | 'error'
  original: string
}
const drafts = reactive(new Map<string, Draft>())
const inflight = new Map<string, Promise<void>>()
const timers = new Map<string, ReturnType<typeof setTimeout>>()
export const pending = computed(() => [...drafts.values()].some((x) => x.state !== 'clean'))
export function draftOf(id: string) {
  const old = drafts.get(id),
    saved = items.get(id)
  if (!old || (old.state === 'clean' && (saved?.version || 0) > old.version)) {
    drafts.set(id, {
      text: saved?.note ?? '',
      version: saved?.version ?? 0,
      state: 'clean',
      original: saved?.note ?? '',
    })
  }
  return drafts.get(id)!
}
export async function flush(card: Card, pin: string): Promise<void> {
  const d = drafts.get(card.id)
  if (!d) return
  clearTimeout(timers.get(card.id))
  timers.delete(card.id)
  const job = inflight.get(card.id)
  if (job) {
    await job
    if (d.state === 'draft') return flush(card, pin)
    return
  }
  if (d.state === 'clean' || d.state === 'conflict' || d.state === 'error') return
  const value = d.text
  if (value === d.original) {
    d.state = 'clean'
    return
  }
  d.state = 'busy'
  const promise = saveNote(card, pin, value, d.version)
    .then((row) => {
      d.version = row?.version ?? 0
      d.original = value
      d.state = d.text === value ? 'clean' : 'draft'
    })
    .catch((e) => {
      d.state = e instanceof CatalogFailure && e.code === 'CONFLICT' ? 'conflict' : 'error'
      notify(
        d.state === 'conflict'
          ? t('笔记有另一个版本，已保留草稿。', 'Another version exists. Draft retained.')
          : t('笔记尚未保存，请备份草稿。', 'Note not saved. Download the draft.'),
      )
    })
    .finally(() => inflight.delete(card.id))
  inflight.set(card.id, promise)
  return promise
}
export function editDraft(card: Card, pin: string, value: string) {
  const d = draftOf(card.id)
  d.text = value
  if (d.state === 'conflict') return
  d.state = 'draft'
  clearTimeout(timers.get(card.id))
  timers.set(
    card.id,
    setTimeout(() => {
      void flush(card, pin)
    }, 430),
  )
}
export function acceptExisting(id: string) {
  drafts.delete(id)
  return draftOf(id)
}
export function pendingDrafts() {
  return [...drafts.entries()]
    .filter(([, v]) => v.state !== 'clean')
    .map(([id, v]) => ({ id, note: v.text }))
}
window.addEventListener('beforeunload', (e) => {
  if (pending.value) {
    e.preventDefault()
    e.returnValue = true
  }
})

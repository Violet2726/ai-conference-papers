import { reactive, computed, watch } from 'vue'
import { libraryAccess } from './database.ts'
import { items, saveNote } from './library.ts'
import type { Card } from '../../../contracts/catalog.ts'
import { CatalogFailure } from '../../../contracts/catalog.ts'
import { download, jsonFile } from '../ui/preferences.ts'
type Draft = {
  text: string
  version: number
  state: 'clean' | 'draft' | 'busy' | 'conflict' | 'error'
  original: string
}
const drafts = reactive(new Map<string, Draft>())
const inflight = new Map<string, Promise<void>>()
const timers = new Map<string, ReturnType<typeof setTimeout>>()
// One unsaved edit per paper, shared by the reader and comparison.
// Clean text always comes straight from the committed library.
export const pending = computed(() => drafts.size > 0)
// A draft may not have reached IndexedDB yet. Protect it across tabs
// from the first keystroke through saving or deliberate dismissal.
watch(
  pending,
  (dirty, _, cleanup) => {
    if (!dirty) return
    const saved = new Promise<void>((resolve) => cleanup(resolve))
    void libraryAccess('shared', () => saved).catch(() => {})
  },
  { flush: 'sync' },
)
export const unsaved = computed(() =>
  [...drafts.values()].some((d) => d.state === 'conflict' || d.state === 'error'),
)
export function draftOf(id: string): Draft {
  const current = drafts.get(id)
  if (current) return current
  const saved = items.get(id)
  const text = saved?.note ?? ''
  return { text, original: text, version: saved?.version ?? 0, state: 'clean' }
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
  if (d.state !== 'draft') return
  const value = d.text
  if (value === d.original) {
    drafts.delete(card.id)
    return
  }
  d.state = 'busy'
  const promise = saveNote(card, pin, value, d.version, d.original)
    .then((row) => {
      d.version = row?.version ?? 0
      d.original = value
      if (d.text === value) drafts.delete(card.id)
      else d.state = 'draft'
    })
    .catch((e) => {
      d.state = e instanceof CatalogFailure && e.code === 'CONFLICT' ? 'conflict' : 'error'
    })
    .finally(() => inflight.delete(card.id))
  inflight.set(card.id, promise)
  return promise
}
export function editDraft(card: Card, pin: string, value: string) {
  if (!drafts.has(card.id)) drafts.set(card.id, draftOf(card.id))
  const d = drafts.get(card.id)!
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
}
export function downloadDrafts() {
  const rows = [...drafts.entries()].map(([id, v]) => ({ id, note: v.text }))
  if (rows.length) download(jsonFile(rows), 'note-drafts.json')
}
window.addEventListener('beforeunload', (e) => {
  if (pending.value) {
    e.preventDefault()
    e.returnValue = true
  }
})

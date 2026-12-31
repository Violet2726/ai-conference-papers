import { onBeforeUnmount, onMounted, nextTick, watch } from 'vue'
import type { Ref } from 'vue'
import { recordVisits, readerSize, readingType, textSize } from '../ui/preferences.ts'
import { change, get } from './database.ts'
import type { Entry, Position } from '../../../contracts/library.ts'
import { readerId, split, info, preview, sheet } from '../workspace.ts'

// Restore a point within a section instead of a pixel offset tied to a specific
// font and window. The source snapshot must still match, and previews leave no trail.
export function rememberPosition(
  pane: Ref<HTMLElement | undefined>,
  paper: () => string | undefined,
  showTranslation: Ref<boolean>,
) {
  let generation = 0
  let restoring = false
  let waiting: ReturnType<typeof setTimeout> | undefined
  let last: { id: string; position: Position } | undefined
  const history = recordVisits
  function flush() {
    clearTimeout(waiting)
    const here = last
    last = undefined
    if (!here || history.value !== 'enabled') return
    void change<Entry>('papers', here.id, (row) => {
      if (
        !row?.opened ||
        row.snapshot !== here.position.snapshot ||
        (row.position?.at ?? 0) > here.position.at
      )
        return row
      return { ...row, position: here.position }
    }).catch(() => {
      /* The visible document and the note transaction are independent. */
    })
  }
  function capture(): Position | undefined {
    const box = pane.value
    if (!box || !info.value || !box.clientHeight) return
    const top = box.getBoundingClientRect().top
    const blocks = ['.notes-area', '.abstract-block', '.reader-page'] as const
    for (const section of blocks) {
      const rect = box.querySelector(section)?.getBoundingClientRect()
      if (rect && rect.height && (rect.top <= top + 1 || section === '.reader-page'))
        return {
          section,
          ratio: Math.min(1, Math.max(0, (top - rect.top) / rect.height)),
          snapshot: info.value.snapshot,
          at: Date.now(),
        }
    }
  }
  function apply(position: Position) {
    const box = pane.value
    if (!box || position.snapshot !== info.value?.snapshot) return
    const r = box.querySelector(position.section)?.getBoundingClientRect()
    if (r) box.scrollTop += r.top - box.getBoundingClientRect().top + r.height * position.ratio
  }
  function moved() {
    const id = paper()
    if (!id || preview.value || readerId.value !== id || history.value !== 'enabled') return
    // Ignore the reset to the top on article change. A reader who has
    // already scrolled takes precedence over a pending IndexedDB lookup.
    if (restoring && !pane.value?.scrollTop) return
    restoring = false
    const position = capture()
    if (!position) return
    last = { id, position }
    clearTimeout(waiting)
    waiting = setTimeout(flush, 220)
  }
  watch(
    [paper, preview],
    async ([id, isPreview]) => {
      const ticket = ++generation
      flush()
      restoring = true
      await nextTick()
      if (ticket !== generation || !pane.value) return
      const editing = pane.value.querySelector<HTMLElement>('.notes-area :focus')
      if (editing) {
        restoring = false
        editing.scrollIntoView({ block: 'center' })
        return
      }
      pane.value.scrollTop = 0
      if (!isPreview && id && history.value === 'enabled') {
        try {
          const prior = (await get<Entry>('papers', id))?.position
          if (ticket === generation && restoring && prior && pane.value?.scrollTop === 0) apply(prior)
        } catch {
          /* Restoration is optional. */
        }
      }
      if (ticket === generation) restoring = false
    },
    { immediate: true },
  )
  // A backup can start before the last scroll's delayed write. Queue its
  // transaction before any export or history edit on this panel.
  watch(sheet, (view) => {
    if (view === 'backup') flush()
  })
  watch([readerSize, readingType, textSize, split, showTranslation], async () => {
    const pos = capture()
    const ticket = generation
    await nextTick()
    if (ticket === generation && pos && !restoring) apply(pos)
  })
  onMounted(() => {
    pane.value?.addEventListener('scroll', moved, { passive: true })
    window.addEventListener('pagehide', flush)
  })
  onBeforeUnmount(() => {
    generation++
    flush()
    pane.value?.removeEventListener('scroll', moved)
    window.removeEventListener('pagehide', flush)
  })
}

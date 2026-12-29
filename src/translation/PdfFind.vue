<script setup lang="ts">
import { ref, watch, onBeforeUnmount, onMounted } from 'vue'
import { ChevronDown, ChevronUp, Search, X } from '@lucide/vue'
import type { PDFDocumentProxy, TextLayer } from 'pdfjs-dist'
import type { EventBus, PDFFindController } from 'pdfjs-dist/web/pdf_viewer.mjs'
import { loadModule } from '../ui/assets.ts'
import { t } from '../ui/preferences.ts'

const props = defineProps<{ doc: PDFDocumentProxy; page: number; layer: TextLayer | undefined }>()
const emit = defineEmits<{ goto: [page: number]; reveal: [rect: DOMRect]; close: [] }>()
const field = ref<HTMLInputElement>()
const query = ref('')
const current = ref(0),
  total = ref(0),
  pending = ref(false),
  unavailable = ref(false)
let events: EventBus | undefined, find: PDFFindController | undefined
let dest = false,
  closed = false
const focus = () => {
  field.value?.focus({ preventScroll: true })
  field.value?.select()
}
defineExpose({ focus })
function clear() {
  CSS.highlights?.delete('paper-find')
  CSS.highlights?.delete('paper-active')
}
function paint() {
  clear()
  const layer = props.layer
  if (!find || !layer || !query.value.trim() || closed) return
  const index = props.page - 1
  const offsets: number[] = find.pageMatches?.[index] ?? []
  const sizes: number[] = find.pageMatchesLength?.[index] ?? []
  const selected = find.selected
  const active = selected?.pageIdx === index ? selected.matchIdx : -1
  const others: Range[] = []
  let selectedRange: Range | undefined
  // PDF.js reports offsets in the original concatenated text items, not
  // DOM innerText. Walk both ordered lists once, including ligatures and EOLs.
  const strings = layer.textContentItemsStr
  const nodes = layer.textDivs
  let i = 0,
    base = 0
  for (let n = 0; n < offsets.length; n++) {
    const from = offsets[n]!,
      to = from + sizes[n]!
    while (i < strings.length && base + strings[i]!.length <= from) base += strings[i++]!.length
    const first = nodes[i]?.firstChild,
      start = from - base
    while (i < strings.length && base + strings[i]!.length < to) base += strings[i++]!.length
    const last = nodes[i]?.firstChild
    if (
      !first ||
      !last ||
      first.nodeType !== 3 ||
      last.nodeType !== 3 ||
      !first.isConnected ||
      !last.isConnected
    )
      continue
    const range = new Range()
    range.setStart(first, start)
    range.setEnd(last, to - base)
    if (n === active) selectedRange = range
    else others.push(range)
  }
  if (CSS.highlights) {
    const normal = new Highlight()
    for (const r of others) normal.add(r)
    CSS.highlights.set('paper-find', normal)
    if (selectedRange) CSS.highlights.set('paper-active', new Highlight(selectedRange))
  }
  if (dest && selectedRange) {
    const bounds = selectedRange.getClientRects()[0]
    if (bounds) {
      dest = false
      emit('reveal', bounds)
    }
  }
}
function search(again = false, previous = false) {
  const term = query.value.trim()
  if (!again) {
    current.value = total.value = 0
    clear()
  }
  if (!term) {
    pending.value = false
    events?.dispatch('findbarclose', {})
    return
  }
  pending.value = true
  events?.dispatch('find', {
    query: term,
    type: again ? 'again' : '',
    caseSensitive: false,
    entireWord: false,
    highlightAll: true,
    findPrevious: previous,
    matchDiacritics: false,
  })
}
watch(query, () => search())
watch(() => props.layer, paint, { flush: 'post' })
onMounted(async () => {
  focus()
  try {
    const lib = await loadModule(() => import('pdfjs-dist/web/pdf_viewer.mjs'))
    if (closed) return
    events = new lib.EventBus()
    const links = new lib.PDFLinkService({ eventBus: events })
    links.setDocument(props.doc)
    links.setViewer({
      get currentPageNumber() {
        return props.page
      },
      set currentPageNumber(n: number) {
        if (closed || !query.value.trim()) return
        dest = true
        if (n !== props.page) emit('goto', n)
      },
    })
    find = new lib.PDFFindController({ linkService: links, eventBus: events })
    find.onIsPageVisible = (n: number) => props.page === n
    find.setDocument(props.doc)
    const count = ({ matchesCount }: { matchesCount: { current: number; total: number } }) => {
      current.value = matchesCount.current
      total.value = matchesCount.total
    }
    events.on('updatetextlayermatches', ({ pageIndex }: { pageIndex: number }) => {
      if (pageIndex === -1 || pageIndex === props.page - 1) paint()
    })
    events.on('updatefindmatchescount', count)
    events.on(
      'updatefindcontrolstate',
      (event: { state: number; matchesCount: { current: number; total: number } }) => {
        pending.value = event.state === lib.FindState.PENDING
        if (!pending.value) count(event)
      },
    )
    if (query.value.trim()) search()
  } catch {
    unavailable.value = true
    pending.value = false
  }
})
onBeforeUnmount(() => {
  closed = true
  clear()
  // PDF.js clears the pending extraction queue on a null document.
  find?.setDocument(null!)
})
</script>
<template>
  <form
    role="search"
    class="pdf-find"
    @submit.prevent="search(true)"
    @keydown.esc.prevent.stop="emit('close')"
  >
    <label>
      <Search aria-hidden="true" />
      <input
        ref="field"
        v-model="query"
        type="search"
        :aria-label="t('在 PDF 中查找', 'Find in PDF')"
        :placeholder="t('在 PDF 中查找', 'Find in PDF')"
        autocomplete="off"
        autocapitalize="off"
        spellcheck="false"
        enterkeyhint="search"
        @keydown.enter="
          (e) => {
            if (!e.isComposing) {
              e.preventDefault()
              search(true, e.shiftKey)
            }
          }
        "
      />
      <span role="status" aria-live="polite">
        {{
          unavailable
            ? t('查找不可用', 'Unavailable')
            : !query.trim()
              ? ''
              : pending
                ? '…'
                : total
                  ? current + ' / ' + total
                  : t('无匹配', 'No results')
        }}
      </span>
    </label>
    <button
      type="button"
      class="icon"
      :aria-label="t('上一个匹配', 'Previous match')"
      :disabled="!total"
      @click="search(true, true)"
    >
      <ChevronUp />
    </button>
    <button
      type="button"
      class="icon"
      :aria-label="t('下一个匹配', 'Next match')"
      :disabled="!total"
      @click="search(true)"
    >
      <ChevronDown />
    </button>
    <button type="button" class="icon" :aria-label="t('关闭查找', 'Close find')" @click="emit('close')">
      <X />
    </button>
  </form>
</template>
<style>
.pdf-find {
  display: flex;
  align-items: center;
  max-width: 42rem;
  margin-inline: auto;
  gap: 0.25rem;
  padding: 0.42rem 0.7rem;
}
.pdf-find label {
  display: flex;
  align-items: center;
  flex: 1;
  min-width: 0;
  gap: 6px;
  border-radius: 9px;
  border: 1px solid var(--stroke);
  background: var(--bg);
  padding: 0 0.62rem;
}
.pdf-find label:focus-within {
  border-color: var(--focus);
  box-shadow: 0 0 0 2px var(--tint);
}
.pdf-find label svg {
  color: var(--dim);
  width: 1rem;
  flex: none;
}
.pdf-find input {
  flex: 1;
  min-width: 0;
  width: 100%;
  height: 2.5rem;
  font-size: 1rem;
  border: 0;
  outline: 0;
  background: none;
  padding: 0;
}
.pdf-find span {
  white-space: nowrap;
  font-size: var(--small);
  color: var(--dim);
  font-variant-numeric: tabular-nums;
}
.pdf-selection ::highlight(paper-find) {
  background-color: #ffc40066;
  color: transparent;
}
.pdf-selection ::highlight(paper-active) {
  background-color: #ff74008c;
  color: transparent;
}
@media (max-width: 24rem) {
  .pdf-find {
    padding-inline: 6px;
    gap: 0;
  }
  .pdf-find label {
    padding-inline: 7px;
  }
  .pdf-find label svg {
    display: none;
  }
}
</style>

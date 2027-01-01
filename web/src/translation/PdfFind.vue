<script setup lang="ts">
import { ref, shallowReactive, watch, onBeforeUnmount, onMounted } from 'vue'
import { ChevronDown, ChevronUp, Search, X } from '@lucide/vue'
import type { PDFDocumentProxy, TextLayer } from 'pdfjs-dist'
import { pdfSearch, type Hit } from './pdf-find.ts'
import PdfMatches from './PdfMatches.vue'
import { t } from '../ui/preferences.ts'

const props = defineProps<{
  doc: PDFDocumentProxy
  page: number
  firstPage: number
  layer: TextLayer | undefined
}>()
const emit = defineEmits<{ goto: [page: number]; reveal: [rect: DOMRect]; close: [] }>()
const field = ref<HTMLInputElement>()
const picker = ref<InstanceType<typeof PdfMatches>>()
const query = ref('')
const current = ref(0),
  total = ref(0),
  pending = ref(false),
  truncated = ref(false),
  unavailable = ref(false)
const scan = pdfSearch(props.doc, () => props.page)
const hits = shallowReactive<Hit[]>([])
let dest = false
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
  if (!layer || !hits.length) return
  const strings = layer.textContentItemsStr
  const nodes = layer.textDivs
  const active = hits[current.value - 1]
  const selected: Range[] = [],
    others: Range[] = []
  let i = 0,
    base = 0
  for (const hit of hits) {
    if (hit.page !== props.page) continue
    while (i < strings.length && base + strings[i]!.length <= hit.from) base += strings[i++]!.length
    // Column layout can move adjacent text runs to different DOM parents
    // or reorder them visually. Never highlight unrelated text in between.
    for (let k = i, offset = base; k < strings.length && offset < hit.to; k++) {
      const end = offset + strings[k]!.length
      const node = nodes[k]?.firstChild
      if (end > offset && node?.nodeType === 3 && node.isConnected && node.nodeValue === strings[k]) {
        const range = new Range()
        range.setStart(node, Math.max(0, hit.from - offset))
        range.setEnd(node, Math.min(end, hit.to) - offset)
        if (hit === active) selected.push(range)
        else others.push(range)
      }
      offset = end
    }
  }
  if (CSS.highlights) {
    for (const [key, ranges] of [
      ['paper-find', others],
      ['paper-active', selected],
    ] as const) {
      if (!ranges.length) continue
      const highlight = new Highlight()
      for (const range of ranges) highlight.add(range)
      CSS.highlights.set(key, highlight)
    }
  }
  if (dest && selected.length) {
    const bounds = selected[0]!.getClientRects()[0]
    if (bounds) {
      dest = false
      emit('reveal', bounds)
    }
  }
}
function select(index: number) {
  const hit = hits[index]
  if (!hit) return
  current.value = index + 1
  dest = true
  if (hit.page === props.page) paint()
  else emit('goto', hit.page)
}
function step(previous = false) {
  if (hits.length) select((current.value - 1 + (previous ? -1 : 1) + hits.length) % hits.length)
}
async function search(term: string, signal: AbortSignal) {
  try {
    for await (const group of scan(term, signal)) {
      if (signal.aborted) return
      hits.push(...group.hits)
      total.value = hits.length
      truncated.value = group.truncated
      if (!current.value) select(0)
      else if (group.hits[0]?.page === props.page) paint()
    }
    if (signal.aborted || !hits.length) return
    // Search from the visible page for a quick first result. Number the
    // final results from page one without moving the reader a second time.
    const active = hits[current.value - 1]!
    hits.sort((a, b) => a.page - b.page)
    current.value = hits.indexOf(active) + 1
  } catch {
    if (!signal.aborted) unavailable.value = true
  } finally {
    if (!signal.aborted) pending.value = false
  }
}
watch(query, (value, _, cancel) => {
  const text = value.trim()
  clear()
  hits.length = 0
  current.value = total.value = 0
  dest = truncated.value = unavailable.value = false
  pending.value = !!text
  if (!text) return
  const task = new AbortController()
  const delay = setTimeout(() => void search(text, task.signal), 180)
  cancel(() => {
    clearTimeout(delay)
    task.abort()
  })
})
watch(() => props.layer, paint, { flush: 'post' })
onMounted(focus)
onBeforeUnmount(clear)
</script>
<template>
  <form
    role="search"
    class="pdf-find"
    @submit.prevent="step()"
    @keydown.esc.prevent.stop="emit('close')"
  >
    <div class="pdf-query">
      <Search aria-hidden="true" />
      <div class="pdf-term">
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
          @keydown.down="
            (e) => {
              if (total && !e.isComposing) {
                e.preventDefault()
                picker?.open()
              }
            }
          "
          @keydown.enter="
            (e) => {
              if (!e.isComposing) {
                e.preventDefault()
                step(e.shiftKey)
              }
            }
          "
        />
        <span
          role="status"
          aria-live="polite"
          :title="
            truncated
              ? t(
                  '仅列出前一万处匹配，请缩小查找范围',
                  'Showing the first 10,000 matches. Try a longer phrase.',
                )
              : undefined
          "
        >
          {{
            !query.trim()
              ? ''
              : total
                ? current +
                  ' / ' +
                  total +
                  (unavailable ? t('（部分）', ' (partial)') : truncated ? '+' : pending ? '…' : '')
                : unavailable
                  ? t('查找不可用', 'Unavailable')
                  : pending
                    ? '…'
                    : t('无匹配', 'No results')
          }}
        </span>
      </div>
      <PdfMatches
        v-if="total"
        ref="picker"
        :hits="hits"
        :current="current - 1"
        :first-page="firstPage"
        @choose="select"
      />
    </div>
    <button
      type="button"
      class="icon"
      :aria-label="t('上一个匹配', 'Previous match')"
      :disabled="!total"
      @click="step(true)"
    >
      <ChevronUp />
    </button>
    <button
      type="button"
      class="icon"
      :aria-label="t('下一个匹配', 'Next match')"
      :disabled="!total"
      @click="step()"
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
.pdf-query {
  display: flex;
  align-items: center;
  flex: 1;
  min-width: 0;
  gap: 6px;
  border-radius: 9px;
  border: 1px solid var(--stroke);
  background: var(--bg);
  padding: 0 0.2rem 0 0.62rem;
}
.pdf-query:focus-within {
  border-color: var(--focus);
  box-shadow: 0 0 0 2px var(--tint);
}
.pdf-query > svg {
  color: var(--dim);
  width: 1rem;
  flex: none;
}
.pdf-term {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  min-width: 0;
  flex: 1;
  column-gap: 6px;
}
.pdf-find input {
  flex: 1 0 min(6rem, 100%);
  min-width: 0;
  width: 100%;
  height: 2.5rem;
  font-size: 1rem;
  border: 0;
  outline: 0;
  background: none;
  padding: 0;
}
.pdf-term span {
  font-size: var(--small);
  color: var(--dim);
  font-variant-numeric: tabular-nums;
  text-wrap: balance;
  padding-block: 0 0.16rem;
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
  .pdf-query {
    padding-inline: 7px 2px;
    gap: 2px;
  }
  .pdf-query > svg {
    display: none;
  }
}
</style>

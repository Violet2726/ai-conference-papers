<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { NotebookPen, Quote as QuoteIcon } from '@lucide/vue'
import { info } from '../workspace.ts'
import { en, notify, t } from '../ui/preferences.ts'
import Modal from '../ui/Modal.vue'
import PaperText from '../ui/PaperText.vue'
import { draftOf } from '../library/notes.ts'
import { prepareLocal } from '../data/local.ts'
import { excerptFile, excerpts, passage, type Quote, type Location } from './pdf-excerpts.ts'
import NotePad from '../views/NotePad.vue'
import { editionLabel } from './status.ts'
import type { Card } from '../../../contracts/catalog.ts'
import type { DocumentView } from './reader.ts'

const props = defineProps<{
  view: DocumentView
  card: Card
  surface: HTMLElement | undefined
  page: number
  firstPage: number
  pages: number
  locate: (ranges: Range[]) => Location | undefined
}>()
const emit = defineEmits<{ open: [quote: Quote] }>()
const notes = ref<InstanceType<typeof NotePad>>()
const editing = ref(false)
const selection = shallowRef<Location & { text: string }>()
const file = computed(() => excerptFile(props.view, props.firstPage, props.pages))
const ready = ref(false)
const links = computed(() => {
  if (!editing.value || !ready.value) return []
  const note = draftOf(props.card.id).text
  if (!note) return []
  try {
    return excerpts(file.value, note)
  } catch {
    return undefined
  }
})
function open(quote: Quote) {
  editing.value = false
  void nextTick(() => emit('open', quote))
}
function selected() {
  const s = window.getSelection()
  const area = props.surface
  selection.value = undefined
  if (
    editing.value ||
    !area ||
    !s?.rangeCount ||
    s.isCollapsed ||
    !area.contains(s.anchorNode) ||
    !area.contains(s.focusNode)
  )
    return
  const text = s.toString().trim()
  if (!text) return
  const location = props.locate([s.getRangeAt(0)])
  if (location) selection.value = { text, ...location }
}
function edit(excerpt = false) {
  let quote: string | undefined
  if (excerpt && selection.value) {
    if (selection.value.text.length > 64_000) {
      notify(t('选文过长，请缩短选段。', 'The selection is too long. Select a shorter passage.'))
      return
    }
    try {
      quote = passage(file.value, props.page, selection.value, editionLabel(props.view.task), en.value)
    } catch {
      notify(
        t(
          '无法关联此版本，选文已保留，请复制到笔记。',
          'Could not link this edition. Copy the selected text to your notes.',
        ),
      )
      return
    }
  }
  editing.value = true
  if (quote) window.getSelection()?.removeAllRanges()
  selection.value = undefined
  void nextTick(() => notes.value?.bring(quote, true))
}
watch([() => props.page, () => props.view.kind], () => {
  selection.value = undefined
})
onMounted(() => {
  document.addEventListener('selectionchange', selected)
  void prepareLocal().then(
    () => {
      ready.value = true
    },
    () => {
      ready.value = false
    },
  )
})
onBeforeUnmount(() => document.removeEventListener('selectionchange', selected))
</script>
<template>
  <button
    class="icon"
    :title="t('论文笔记', 'Paper notes')"
    :aria-label="t('论文笔记', 'Paper notes')"
    @click="edit()"
  >
    <NotebookPen />
  </button>
  <button v-if="selection" class="button primary pdf-quote" @pointerdown.prevent @click="edit(true)">
    <QuoteIcon />
    {{ t('摘录到笔记', 'Add to notes') }}
  </button>
  <Modal v-if="editing && info" :title="t('论文笔记', 'Paper notes')" @close="editing = false">
    <p lang="en" class="pdf-note-title"><PaperText :text="card.title" math /></p>
    <NotePad ref="notes" inline :card="card" :source="undefined" :snapshot="info.snapshot" />
    <details v-if="links?.length" class="pdf-excerpts">
      <summary>{{ t('回到摘录原页', 'Return to passages') }} ({{ links.length }})</summary>
      <button v-for="quote in links" :key="quote.id" @click="open(quote)">
        <strong>
          {{ t('原文第 ' + quote.page + ' 页', 'Source p. ' + quote.page) }} ·
          {{
            quote.side === 'source'
              ? t('原文', 'Original')
              : quote.side === 'both'
                ? t('双语对照', 'Bilingual')
                : t('机器译文', 'Translation')
          }}
        </strong>
        <span>{{ quote.text }}</span>
      </button>
    </details>
    <p v-else-if="!links" role="status">
      {{ t('暂时无法定位摘录。', 'Passage links are unavailable.') }}
    </p>
  </Modal>
</template>
<style>
.pdf-excerpts {
  margin-top: 1rem;
  border-top: 1px solid var(--line);
}
.pdf-excerpts summary {
  cursor: pointer;
  padding-block: 0.75rem;
  font-size: var(--label);
  font-weight: 600;
}
.pdf-excerpts button {
  display: grid;
  gap: 0.25rem;
  text-align: start;
  width: 100%;
  padding-block: 0.65rem;
  border-top: 1px solid var(--line);
}
.pdf-excerpts strong {
  color: var(--ink);
  font-size: var(--label);
}
.pdf-excerpts span {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  overflow-wrap: anywhere;
  color: var(--body);
}

.pdf-quote {
  position: absolute;
  bottom: calc(4rem + env(safe-area-inset-bottom));
  left: 50%;
  transform: translateX(-50%);
  z-index: 2;
  box-shadow: 0 3px 16px #0b23433b;
}
.pdf-note-title {
  margin-bottom: 1rem;
  font-size: var(--label);
  color: var(--body);
  line-height: 1.5;
  font-weight: 550;
}
.pdf-note-title + .notes-area textarea:read-write {
  min-height: min(40dvh, 19rem);
}
</style>

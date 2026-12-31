<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { NotebookPen, Quote } from '@lucide/vue'
import { info } from '../workspace.ts'
import { t } from '../ui/preferences.ts'
import Modal from '../ui/Modal.vue'
import PaperText from '../ui/PaperText.vue'
import NotePad from '../views/NotePad.vue'
import { editionLabel } from './status.ts'
import type { Card } from '../../../contracts/catalog.ts'
import type { DocumentView } from './reader.ts'

const props = defineProps<{
  view: DocumentView
  card: Card
  surface: HTMLElement | undefined
  page: number
}>()
const notes = ref<InstanceType<typeof NotePad>>()
const editing = ref(false)
const selection = ref('')
const section = ref<'source' | 'translation' | 'both'>('translation')
const { task } = props.view
const citation = computed(() => {
  const source = editionLabel(task)
  const identity =
    task.source.type === 'upload' && !task.preprint_id ? ' · ' + task.source_sha256.slice(0, 8) : ''
  const location = t('原文第 ' + props.page + ' 页', 'Source p. ' + props.page)
  const label =
    section.value === 'both'
      ? t('双语 PDF，含机译', 'Bilingual PDF with machine translation')
      : section.value === 'translation'
        ? t('机器译文', 'Machine translation')
        : t('原文', 'Original')
  return [label, source + identity, location].join(' · ')
})
function selected() {
  const s = window.getSelection()
  const area = props.surface
  selection.value = ''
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
  if (props.view.kind === 'bilingual') {
    const box = area.getBoundingClientRect()
    const bounds = s.getRangeAt(0).getBoundingClientRect()
    const center = box.left + box.width / 2
    section.value = bounds.left >= center ? 'translation' : bounds.right <= center ? 'source' : 'both'
  }
  selection.value = text
}
function edit(excerpt = false) {
  const quote =
    excerpt && selection.value ? '【' + citation.value + '】\n“' + selection.value + '”' : undefined
  editing.value = true
  if (quote) window.getSelection()?.removeAllRanges()
  selection.value = ''
  void nextTick(() => notes.value?.bring(quote))
}
watch([() => props.page, () => props.view.kind], () => {
  section.value = 'translation'
  selection.value = ''
})
onMounted(() => document.addEventListener('selectionchange', selected))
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
    <Quote />
    {{ t('摘录到笔记', 'Add to notes') }}
  </button>
  <Modal v-if="editing && info" :title="t('论文笔记', 'Paper notes')" @close="editing = false">
    <p lang="en" class="pdf-note-title"><PaperText :text="card.title" math /></p>
    <NotePad ref="notes" inline :card="card" :source="undefined" :snapshot="info.snapshot" />
  </Modal>
</template>
<style>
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
.pdf-note-title + .notes-area textarea {
  min-height: min(40dvh, 19rem);
}
</style>

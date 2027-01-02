<script setup lang="ts">
import { computed, ref } from 'vue'
import { ChevronLeft, ChevronRight, Copy, Check, NotebookPen } from '@lucide/vue'
import { copy, t } from '../ui/preferences.ts'
import Modal from '../ui/Modal.vue'
import PaperText from '../ui/PaperText.vue'

type Passage = { text: string; machine: boolean }
const props = defineProps<{ items: Passage[]; start: number }>()
defineEmits<{ close: []; excerpt: [value: Passage] }>()
const index = ref(props.start)
const current = computed(() => props.items[index.value]!)
const source = ref<HTMLElement>()
const feedback = ref<'copied' | 'manual'>()
function move(delta: number) {
  if (!props.items[index.value + delta]) return
  index.value += delta
  feedback.value = undefined
}
async function copySource() {
  const item = current.value
  const copied = await copy(item.text)
  if (item !== current.value || !source.value) return
  feedback.value = copied ? 'copied' : 'manual'
  if (!copied) {
    window.getSelection()?.selectAllChildren(source.value)
    source.value.scrollIntoView({ block: 'nearest' })
  }
}
</script>

<template>
  <Modal
    :title="current.machine ? t('机译公式', 'Translated formula') : t('原文公式', 'Original formula')"
    @close="$emit('close')"
  >
    <template #tools v-if="items.length > 1">
      <div class="formula-steps">
        <button
          class="icon"
          :disabled="index === 0"
          :aria-label="t('上一个公式', 'Previous formula')"
          @click="move(-1)"
        >
          <ChevronLeft />
        </button>
        <span role="status">{{ index + 1 }} / {{ items.length }}</span>
        <button
          class="icon"
          :disabled="index === items.length - 1"
          :aria-label="t('下一个公式', 'Next formula')"
          @click="move(1)"
        >
          <ChevronRight />
        </button>
      </div>
    </template>
    <div class="formula-preview" :key="index">
      <PaperText :text="current.text" math="formulas" />
    </div>
    <code dir="ltr" ref="source">{{ current.text }}</code>
    <p v-if="feedback === 'manual'" role="status" class="hint">
      {{ t('请复制选中的公式原文。', 'Copy the selected TeX manually.') }}
    </p>
    <template #actions>
      <button class="button" @click="copySource">
        <Check v-if="feedback === 'copied'" />
        <Copy v-else />
        <span aria-live="polite">
          {{ feedback === 'copied' ? t('已复制', 'Copied') : t('复制 TeX', 'Copy TeX') }}
        </span>
      </button>
      <button class="button primary" @click="$emit('excerpt', current)">
        <NotebookPen />
        {{
          current.machine
            ? t('摘录机译到笔记', 'Add translation to notes')
            : t('摘录到笔记', 'Add to notes')
        }}
      </button>
    </template>
  </Modal>
</template>

<style scoped>
.formula-steps {
  display: flex;
  align-items: center;
  gap: 0.38rem;
  margin-left: auto;
  font-size: var(--small);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
@media (min-width: 40rem) {
  :global(.dialog:has(.formula-preview)) {
    max-width: min(48rem, 100vw - 4rem);
  }
}
.formula-preview {
  font-size: calc(1.4 * var(--reader-size));
  text-align: center;
  padding-block: 1rem 2rem;
}
code {
  display: block;
  padding: 0.8rem 1rem;
  background: var(--wash);
  border-radius: 10px;
  font-size: max(0.9rem, 0.83 * var(--reader-size));
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  line-height: 1.65;
}
</style>

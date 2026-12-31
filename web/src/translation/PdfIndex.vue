<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import type { PDFDocumentProxy } from 'pdfjs-dist'
import Modal from '../ui/Modal.vue'
import { t } from '../ui/preferences.ts'
import type { Chapter } from './navigation.ts'
import { observeEquations, publishedSections, scanPages, type Landmark, type Side } from './landmarks.ts'

const props = defineProps<{ doc: PDFDocumentProxy; page: number; side: Side; firstPage: number }>()
const emit = defineEmits<{ close: []; select: [entry: Chapter | Landmark] }>()
const choices = computed(
  () =>
    [
      { id: 'sections', label: t('章节', 'Sections') },
      { id: 'figures', label: t('图表', 'Figures & tables') },
      { id: 'equations', label: t('公式', 'Equations') },
    ] as const,
)
const mode = ref<'sections' | 'figures' | 'equations'>('sections')
const query = ref('')
const done = ref(0)
const failed = ref(false)
const root = ref<HTMLElement>()
const chapters = shallowRef<Awaited<ReturnType<typeof publishedSections>>>()
const index = shallowRef<Awaited<ReturnType<typeof scanPages>>>()
const life = new AbortController()
let scanning = false
const published = computed(() => mode.value === 'sections' && !!chapters.value?.entries.length)
const entries = computed<(Chapter | Landmark)[]>(() => {
  if (published.value) return chapters.value!.entries
  const data = index.value?.entries ?? []
  return data.filter((item) =>
    mode.value === 'sections'
      ? item.kind === 'section'
      : mode.value === 'equations'
        ? item.kind === 'equation'
        : item.kind !== 'section' && item.kind !== 'equation',
  )
})
const visible = computed(() => {
  const needle = query.value.trim().normalize('NFKC').toLowerCase()
  return needle
    ? entries.value.filter((item) => item.title.normalize('NFKC').toLowerCase().includes(needle))
    : entries.value
})
watch(
  [root, visible],
  ([el, rows], _, cleanup) => {
    if (!el) return
    el.parentElement?.scrollTo(0, 0)
    if (mode.value !== 'equations') return
    const canvases = new Map<HTMLCanvasElement, Landmark>()
    const previews = rows.filter((row): row is Landmark => 'kind' in row && !!row.window)
    el.querySelectorAll('canvas').forEach((canvas, i) => {
      if (previews[i]) canvases.set(canvas, previews[i])
    })
    if (canvases.size)
      cleanup(observeEquations(props.doc, props.side !== undefined, props.page, canvases))
  },
  { flush: 'post' },
)

async function load() {
  failed.value = false
  if (scanning) return
  scanning = true
  try {
    if (mode.value === 'sections' && !chapters.value) chapters.value = await publishedSections(props.doc)
    if (life.signal.aborted || published.value || index.value) return
    done.value = 0
    index.value = await scanPages(
      props.doc,
      props.side,
      props.page,
      life.signal,
      (n) => (done.value = n),
    )
  } catch {
    if (!life.signal.aborted) failed.value = true
  } finally {
    scanning = false
  }
}
function choose(next: typeof mode.value) {
  if (next === mode.value) return
  mode.value = next
  query.value = ''
  void load()
}

onMounted(load)
onBeforeUnmount(() => life.abort())
</script>
<template>
  <Modal :title="t('文档目录', 'Document outline')" @close="emit('close')">
    <template #navigation>
      <div class="index-controls">
        <div role="group" :aria-label="t('目录类别', 'Index type')">
          <button
            type="button"
            v-for="item in choices"
            :key="item.id"
            :aria-pressed="mode === item.id"
            @click="choose(item.id)"
          >
            {{ item.label }}
          </button>
        </div>
        <input
          v-if="entries.length > 12"
          type="search"
          v-model="query"
          :aria-label="t('筛选目录', 'Filter outline')"
          :placeholder="t('按编号或标题筛选', 'Filter by number or title')"
        />
      </div>
    </template>
    <div class="printed-index" ref="root">
      <template v-if="published || index">
        <p class="hint" v-if="!published && index?.restricted">
          {{ t('此文件限制文字提取。', 'This document restricts text extraction.') }}
        </p>
        <p class="hint" v-else-if="!entries.length">
          {{ t('未识别到相关条目，可使用全文查找。', 'No entries detected. Try Find in PDF.') }}
        </p>
        <p class="hint" v-else-if="!visible.length" role="status">
          {{ t('没有匹配的条目', 'No matching entries') }}
        </p>
        <template v-else>
          <p v-if="!published || chapters?.truncated" class="hint">
            {{
              (published ? chapters?.truncated : index?.truncated)
                ? t('部分页面或条目未列出。', 'Some pages or entries were omitted.')
                : t(
                    '根据版面识别，可能有遗漏。',
                    'Detected from the page layout. Some entries may be missing.',
                  )
            }}
          </p>
          <ol>
            <li v-for="(row, i) in visible" :key="i">
              <button type="button" @click="emit('select', row)">
                <bdi
                  :class="{
                    major: 'depth' in row ? !row.depth : row.kind === 'section' && row.level === 0,
                  }"
                  :style="{
                    paddingInlineStart:
                      Math.min(4, 'depth' in row ? row.depth : row.level) * 0.85 + 'em',
                  }"
                >
                  <template v-if="'kind' in row && row.kind === 'equation'">
                    {{ t('公式 ', 'Equation ') }}
                  </template>
                  {{ row.title }}
                </bdi>
                <span
                  v-if="'page' in row"
                  :aria-current="row.page === page ? 'page' : undefined"
                  :aria-label="
                    (firstPage > 1 ? t('原文第 ', 'Source page ') : t('第 ', 'Page ')) +
                    (row.page + firstPage - 1) +
                    t(' 页', '')
                  "
                >
                  {{ firstPage > 1 ? t('原文 ', 'Src. ') : '' }}{{ row.page + firstPage - 1 }}
                </span>
                <canvas v-if="'kind' in row && row.window" width="0" height="0" aria-hidden="true" />
              </button>
            </li>
          </ol>
        </template>
      </template>
      <div v-else-if="failed">
        <p class="hint" role="alert">
          {{ t('未能读取文档目录。', 'Could not read the document outline.') }}
        </p>
        <button type="button" class="link" @click="load">{{ t('重试', 'Try again') }}</button>
      </div>
      <p v-else role="status" class="hint">
        {{ t('正在读取文档', 'Reading document') }} · {{ done }} / {{ doc.numPages }}
      </p>
    </div>
  </Modal>
</template>

<style scoped>
.index-controls {
  display: grid;
  gap: 0.65rem;
  padding: 0.55rem 1rem 0.85rem;
  border-bottom: 1px solid var(--line);
}
.index-controls > div {
  display: flex;
  background: var(--tint);
  border-radius: 10px;
  padding: 3px;
}
.index-controls button {
  flex: 1 1 0;
  min-height: 2.5rem;
  line-height: 1.25;
  font-size: 0.9rem;
  color: var(--dim);
  border-radius: 8px;
}
.index-controls button[aria-pressed='true'] {
  background: var(--paper);
  color: var(--key);
  font-weight: 600;
}
.index-controls input {
  width: 100%;
  min-width: 0;
}
:global(.dialog:has(.printed-index)) {
  height: min(42rem, 100dvh - 1rem);
}
:global(.dialog-inner:has(.printed-index)) {
  flex: 1;
  overscroll-behavior: contain;
}
@media (max-height: 28rem) and (min-width: 33rem) {
  .index-controls:has(input) {
    grid-template-columns: 3fr 2fr;
  }
}
.printed-index canvas {
  grid-column: 1 / -1;
  width: 100%;
  height: 4.6rem;
  object-fit: contain;
  object-position: left center;
  border-radius: 4px;
}
.printed-index ol {
  list-style: none;
  margin: 0;
  padding: 0;
}
.printed-index li + li {
  border-top: 1px solid var(--line);
}
.printed-index li button {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: baseline;
  width: 100%;
  gap: 0.4rem 0.85rem;
  text-align: start;
  line-height: 1.55;
  font-size: 0.95rem;
  min-height: 2.75rem;
  padding: 0.7rem 0.1rem;
  overflow-wrap: anywhere;
}
.printed-index .major {
  font-weight: 600;
}
.printed-index span {
  font-size: 0.88rem;
  font-variant-numeric: tabular-nums;
  color: var(--dim);
  flex: none;
}
.printed-index span[aria-current='page'] {
  color: var(--key);
  font-weight: 650;
}
</style>

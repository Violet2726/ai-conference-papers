<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  ArrowUpRight,
  ChevronLeft,
  ChevronRight,
  Download,
  Maximize2,
  Minus,
  Plus,
  X,
} from '@lucide/vue'
import type { PDFDocumentLoadingTask, PDFDocumentProxy, RenderTask, TextLayer } from 'pdfjs-dist'
import worker from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import { expired } from '../account/session.ts'
import { t, download, small } from '../ui/preferences.ts'
import { recordPage, type DocumentView } from './reader.ts'
import { pdfName } from './status.ts'

const props = defineProps<{ view: DocumentView }>()
const emit = defineEmits<{ close: [] }>()
const { file, kind, task, start, name } = props.view
const url = URL.createObjectURL(file)
const dialog = ref<HTMLDialogElement>(),
  viewport = ref<HTMLElement>(),
  surface = ref<HTMLElement>()
const pages = ref(0),
  page = ref(1),
  busy = ref(true),
  error = ref(false)
const sourcePage = computed(
  () => page.value + (task.pages && task.pages !== 'all' ? task.pages.first - 1 : 0),
)
const scales = [1, 1.4, kind === 'bilingual' ? 2 : 2.38, 2.8, 3.6, 5]
const side = ref<'left' | 'right'>()
const center = () =>
  side.value === 'left'
    ? kind === 'bilingual'
      ? 0.25
      : 0.292
    : side.value === 'right'
      ? kind === 'bilingual'
        ? 0.75
        : 0.708
      : 0
function focusSide(to: 'left' | 'right') {
  if (!pages.value) return
  side.value = to
  zoom.value = 2
  void draw(center(), 0)
}
const zoom = ref(0)
const parent = document.activeElement
let ticket = 0,
  closed = false,
  previous = 0,
  taskLoad: PDFDocumentLoadingTask | undefined,
  documentPdf: PDFDocumentProxy | undefined
let painting: RenderTask | undefined, layer: TextLayer | undefined, resize: ResizeObserver | undefined
function close() {
  emit('close')
}
watch(expired, (v) => {
  if (v) close()
})
async function draw(x = center(), y = 0) {
  const view = viewport.value,
    root = surface.value,
    doc = documentPdf
  if (!doc || !root || !view) return
  const turn = ++ticket
  painting?.cancel()
  layer?.cancel()
  error.value = false
  busy.value = true
  const number = page.value
  try {
    const sheet = await doc.getPage(number)
    if (turn !== ticket) return
    const normal = sheet.getViewport({ scale: 1 })
    const base = Math.min(view.clientWidth - 12, kind === 'bilingual' ? 1740 : 1010)
    const scale = (base * scales[zoom.value]!) / normal.width
    const area = sheet.getViewport({ scale })
    // Allocate only the current page. Cap backing pixels on high-DPI screens
    // without limiting the page selection or changing the downloaded document.
    const density = Math.min(
      devicePixelRatio || 1,
      2,
      4096 / Math.max(area.width, area.height),
      Math.sqrt(8e6 / (area.width * area.height)),
    )
    const canvas = document.createElement('canvas')
    canvas.width = Math.ceil(area.width * density)
    canvas.height = Math.ceil(area.height * density)
    canvas.style.width = area.width + 'px'
    canvas.style.height = area.height + 'px'
    canvas.setAttribute('aria-label', pdfName(kind) + ' · ' + number)
    const drawing = sheet.render({ canvas, viewport: area, transform: [density, 0, 0, density, 0, 0] })
    painting = drawing
    await drawing.promise
    if (turn !== ticket) return
    const text = document.createElement('div')
    text.className = 'pdf-selection'
    text.style.setProperty('--total-scale-factor', String(scale * sheet.userUnit))
    root.replaceChildren(canvas, text)
    root.style.width = area.width + 'px'
    root.style.height = area.height + 'px'
    view.scrollTo(
      Math.max(0, x * area.width - view.clientWidth / 2),
      Math.max(0, y * area.height - view.clientHeight / 2),
    )
    if (previous && previous !== number)
      doc
        .getPage(previous)
        .then((p) => p.cleanup())
        .catch(() => {})
    if (previous !== number) recordPage(task, number)
    previous = number
    busy.value = false
    const { TextLayer } = await import('pdfjs-dist')
    if (turn !== ticket) return
    layer = new TextLayer({
      textContentSource: sheet.streamTextContent(),
      container: text,
      viewport: area,
    })
    await layer.render().catch(() => text.replaceChildren())
  } catch {
    if (turn === ticket && !closed) {
      error.value = true
      busy.value = false
    }
  }
}
function jump(n: number) {
  if (!pages.value || !Number.isInteger(n) || n === page.value) return
  if (side.value && kind === 'monolingual') side.value = 'left'
  page.value = Math.min(pages.value, Math.max(1, n))
  void draw()
}
function enter(e: Event) {
  const field = e.target as HTMLInputElement
  jump(Number(field.value))
  field.value = String(page.value)
}
function magnify(step: number, event?: MouseEvent) {
  const root = surface.value,
    view = viewport.value
  if (!root || !view || !pages.value) return
  if (!zoom.value && step === 1 && small.value) return focusSide(kind === 'bilingual' ? 'right' : 'left')
  side.value = undefined
  const box = root.getBoundingClientRect(),
    bounds = view.getBoundingClientRect()
  const x = ((event?.clientX ?? bounds.left + bounds.width / 2) - box.left) / box.width
  const y = ((event?.clientY ?? bounds.top + bounds.height / 2) - box.top) / box.height
  zoom.value = step
  void draw(x, y)
}
function key(e: KeyboardEvent) {
  e.stopPropagation()
  if (e.target instanceof HTMLInputElement) return
  if (e.key === 'PageDown' || (e.key === 'ArrowRight' && !zoom.value)) jump(page.value + 1)
  else if (e.key === 'PageUp' || (e.key === 'ArrowLeft' && !zoom.value)) jump(page.value - 1)
  else return
  e.preventDefault()
}
onMounted(async () => {
  dialog.value?.showModal()
  try {
    const [{ getDocument, GlobalWorkerOptions }, bytes] = await Promise.all([
      import('pdfjs-dist'),
      file.arrayBuffer(),
    ])
    if (closed) return
    GlobalWorkerOptions.workerSrc = worker
    taskLoad = getDocument({
      data: new Uint8Array(bytes),
      enableXfa: false,
      useWasm: false,
      verbosity: 0,
    })
    documentPdf = await taskLoad.promise
    if (closed) return
    pages.value = documentPdf.numPages
    page.value = start <= pages.value ? start : 1
    let width = viewport.value!.clientWidth
    resize = new ResizeObserver(() => {
      if (viewport.value && width !== viewport.value.clientWidth) {
        width = viewport.value.clientWidth
        void draw()
      }
    })
    resize.observe(viewport.value!)
    await draw()
  } catch {
    if (!closed) {
      error.value = true
      busy.value = false
    }
  }
})
onBeforeUnmount(() => {
  closed = true
  ticket++
  resize?.disconnect()
  painting?.cancel()
  layer?.cancel()
  void taskLoad?.destroy().catch(() => {})
  URL.revokeObjectURL(url)
  dialog.value?.close()
  if (parent instanceof HTMLElement && parent.isConnected) parent.focus({ preventScroll: true })
})
</script>
<template>
  <Teleport to="body">
    <dialog
      class="pdf-reader"
      ref="dialog"
      :aria-label="pdfName(kind)"
      @keydown="key"
      @cancel.prevent="close"
    >
      <header>
        <button class="icon" :aria-label="t('关闭译稿', 'Close PDF')" @click="close"><X /></button>
        <div v-if="small" class="pdf-crop" role="group" :aria-label="t('阅读区域', 'View area')">
          <button :aria-pressed="zoom === 0" @click="magnify(0)">{{ t('整页', 'Full') }}</button>
          <button :aria-pressed="side === 'left'" @click="focusSide('left')">
            {{ kind === 'bilingual' ? t('原文', 'Source') : t('左侧', 'Left') }}
          </button>
          <button :aria-pressed="side === 'right'" @click="focusSide('right')">
            {{ kind === 'bilingual' ? t('译文', 'Target') : t('右侧', 'Right') }}
          </button>
        </div>
        <h2 v-else>
          {{ pdfName(kind) }}
          <small v-if="pages && sourcePage !== page">
            {{ t('原文第 ', 'Source p. ') }}{{ sourcePage }}{{ t(' 页', '') }}
          </small>
        </h2>
        <a
          class="icon"
          :href="url + '#page=' + page"
          target="_blank"
          rel="noopener noreferrer"
          :aria-label="t('在浏览器中打开', 'Open in browser')"
          :title="t('在浏览器中打开', 'Open in browser')"
        >
          <ArrowUpRight />
        </a>
        <button class="icon" :aria-label="t('下载 PDF', 'Download PDF')" @click="download(file, name)">
          <Download />
        </button>
      </header>
      <div class="pdf-viewport" ref="viewport" :aria-busy="busy">
        <div
          ref="surface"
          class="pdf-surface"
          v-show="!error"
          @dblclick="magnify(zoom ? 0 : 2, $event)"
        ></div>
        <p v-if="error" role="alert">
          {{
            t(
              '本页无法显示。可下载已校验的 PDF 继续阅读。',
              'This page could not be displayed. Download the verified PDF to keep reading.',
            )
          }}
        </p>
      </div>
      <small class="pdf-wait" role="status" v-if="busy">{{ t('正在显示页面…', 'Rendering…') }}</small>
      <footer>
        <button
          class="icon"
          :disabled="page <= 1"
          :aria-label="t('上一页', 'Previous page')"
          @click="jump(page - 1)"
        >
          <ChevronLeft />
        </button>
        <label class="pdf-page-number">
          <input
            :aria-label="t('PDF 页码', 'PDF page')"
            type="number"
            min="1"
            :max="pages"
            :value="page"
            inputmode="numeric"
            @change="enter"
            @keydown.enter.prevent="($event.target as HTMLInputElement).blur()"
          />
          / {{ pages || '…' }}
        </label>
        <button
          class="icon"
          :disabled="page >= pages"
          :aria-label="t('下一页', 'Next page')"
          @click="jump(page + 1)"
        >
          <ChevronRight />
        </button>
        <button
          class="icon grow"
          :disabled="!zoom"
          :aria-label="t('缩小', 'Zoom out')"
          @click="magnify(zoom - 1)"
        >
          <Minus />
        </button>
        <button class="icon" :aria-label="t('适应宽度', 'Fit width')" @click="magnify(0)">
          <Maximize2 />
        </button>
        <button
          class="icon"
          :disabled="!pages || zoom >= scales.length - 1"
          :aria-label="t('放大', 'Zoom in')"
          @click="magnify(zoom + 1)"
        >
          <Plus />
        </button>
      </footer>
    </dialog>
  </Teleport>
</template>
<style>
.pdf-reader {
  position: fixed;
  inset: 0;
  margin: auto;
  padding: 0;
  border: 0;
  background: var(--paper);
  color: var(--ink);
  max-width: none;
  max-height: none;
  width: 100%;
  height: 100dvh;
  overscroll-behavior: contain;
}
.pdf-reader[open] {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr) auto;
}
.pdf-reader header,
.pdf-reader footer {
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 6px max(7px, env(safe-area-inset-right)) 6px max(7px, env(safe-area-inset-left));
}
.pdf-reader header {
  padding-top: max(6px, env(safe-area-inset-top));
}
.pdf-reader h2 {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex: 1;
  font-size: 1rem;
}
.pdf-reader h2 small {
  font-size: 12px;
  font-weight: 400;
  color: var(--dim);
}
.pdf-crop {
  display: flex;
  align-items: stretch;
  margin-inline: auto;
  padding: 3px;
  background: var(--tint);
  border-radius: 10px;
}
.pdf-crop button {
  color: var(--dim);
  font-size: 13px;
  font-weight: 600;
  background: none;
  min-width: 42px;
  min-height: 33px;
  border: 0;
  padding: 0 6px;
  border-radius: 8px;
}
.pdf-crop button[aria-pressed='true'] {
  color: var(--key);
  background: var(--paper);
  box-shadow: 0 1px 5px #1d35591a;
}
.pdf-reader footer {
  padding-bottom: max(6px, env(safe-area-inset-bottom));
  font-variant-numeric: tabular-nums;
}
.pdf-reader .icon {
  width: 42px;
  height: 42px;
  flex: none;
}
.pdf-reader .grow {
  margin-left: auto;
}
.pdf-page-number {
  white-space: nowrap;
  font-size: 14px;
}
.pdf-page-number input {
  width: 52px;
  padding: 4px;
  min-height: 32px;
  text-align: center;
  font-size: 16px;
  appearance: textfield;
}
.pdf-page-number input::-webkit-inner-spin-button {
  appearance: none;
}
.pdf-viewport {
  align-content: start;
  background: #c8cdd5;
  overflow: auto;
  overscroll-behavior: contain;
  min-width: 0;
  position: relative;
  padding: 6px;
}
.pdf-surface {
  margin: 0 auto;
  background: white;
  box-shadow: 0 2px 10px #0002;
  position: relative;
  line-height: 0;
}
.pdf-selection {
  position: absolute;
  inset: 0;
  overflow: clip;
  line-height: 1;
  text-align: left;
  text-size-adjust: none;
  letter-spacing: normal;
  word-spacing: normal;
  transform-origin: 0 0;
  --min-font-size: 1;
}
.pdf-selection :is(span, br) {
  color: transparent;
  position: absolute;
  white-space: pre;
  cursor: text;
  user-select: text;
  transform-origin: 0 0;
  font-size: calc(var(--total-scale-factor) * var(--min-font-size) * var(--font-height, 0px));
  transform: rotate(var(--rotate, 0deg)) scaleX(var(--scale-x, 1)) scale(calc(1 / var(--min-font-size)));
}
.pdf-selection ::selection {
  background: #548df95e;
  color: transparent;
}
.pdf-reader .pdf-wait {
  position: absolute;
  bottom: 84px;
  left: 50%;
  transform: translateX(-50%);
  background: var(--paper);
  border-radius: 12px;
  padding: 8px 14px;
  box-shadow: 0 2px 18px #0002;
}
.pdf-viewport p {
  background: var(--paper);
  padding: 16px;
}
@media (max-width: 360px) {
  .pdf-reader .icon {
    width: 36px;
  }
  .pdf-reader footer {
    gap: 2px;
  }
}
</style>

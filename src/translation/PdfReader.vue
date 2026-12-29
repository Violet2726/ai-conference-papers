<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch, shallowRef, nextTick } from 'vue'
import {
  Search,
  ArrowLeftRight,
  LoaderCircle,
  ArrowUpRight,
  ArrowLeft,
  List,
  ListChecks,
  ChevronLeft,
  ChevronRight,
  Download,
  Maximize2,
  Minus,
  Plus,
  X,
} from '@lucide/vue'
import type {
  PDFDocumentLoadingTask,
  PDFDocumentProxy,
  PDFPageProxy,
  PDFWorker,
  RenderTask,
  TextLayer,
} from 'pdfjs-dist'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import Modal from '../ui/Modal.vue'
import QualityReview from './QualityReview.vue'
import PdfFind from './PdfFind.vue'
import PdfNotes from './PdfNotes.vue'
import { connection, getPDF, serviceIssue, cloudJobs } from './client.ts'
import { expired } from '../account/session.ts'
import { loadModule } from '../ui/assets.ts'
import { t, download, small } from '../ui/preferences.ts'
import { recordPage, openDocument, type DocumentView } from './reader.ts'
import { pdfName, editionRange, modelLabel, copyTime } from './status.ts'
import { availablePdfs } from './matching.ts'
import {
  linkLayer,
  readingArea,
  outline,
  resolveDestination,
  type Chapter,
  type Destination,
} from './navigation.ts'

const props = defineProps<{ view: DocumentView }>()
const emit = defineEmits<{ close: [] }>()
const { file, kind, task, start, name } = props.view
const selectedTime = computed(
  () => props.view.card && copyTime(task, availablePdfs(cloudJobs.value, props.view.card.id)),
)
const url = URL.createObjectURL(file)
const alternate = kind === 'bilingual' ? 'monolingual' : 'bilingual'
const switching = ref(false)
const switchIssue = ref('')
const switchLife = new AbortController()
async function swap() {
  if (switching.value || !connection.value?.cloud || !task.available_outputs.includes(alternate)) return
  const session = connection.value
  switching.value = true
  switchIssue.value = ''
  try {
    const copy = await getPDF(task.id, alternate, switchLife.signal)
    if (closed || connection.value !== session) return
    openDocument(copy, task, alternate, page.value, props.view.card, props.view.trigger)
  } catch (e) {
    if (!closed) switchIssue.value = serviceIssue(e)
  } finally {
    switching.value = false
  }
}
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
const spread = kind === 'bilingual'
const scales = spread ? [1, 1.4, 2, 2.3, 3.5, 4.76] : [1, 1.4, 2.38, 2.8, 3.6, 5]
const layout = shallowRef({ columns: false, scale: 1 })
const bodyZoom = spread ? 3 : 1
function fittingBody() {
  return small.value && layout.value.scale > 1 && zoom.value === bodyZoom && (!spread || !!side.value)
}
let mobileText:
  { page: number; content: Awaited<ReturnType<PDFPageProxy['getTextContent']>> } | undefined
const chapters = ref<Chapter[]>([])
const finding = ref(false),
  searchBox = ref<InstanceType<typeof PdfFind>>(),
  findButton = ref<HTMLButtonElement>()
const visibleText = shallowRef<TextLayer>()
const navigationError = ref(false)
type Side = 'left' | 'right' | undefined
const side = ref<Side>(small.value && kind === 'bilingual' ? 'right' : undefined)
type Spot = { page: number; zoom: number; side: Side; x: number; y: number }
const back = ref<Spot[]>([])
let findOrigin: Spot | undefined
function toggleSearch() {
  if (!pages.value) return
  finding.value = !finding.value
  findOrigin = finding.value ? currentView() : undefined
  if (!finding.value) void nextTick(() => findButton.value?.focus({ preventScroll: true }))
}
function findPage(n: number) {
  if (n === page.value || !pages.value || n < 1 || n > pages.value) return
  if (findOrigin) {
    back.value.push(findOrigin)
    findOrigin = undefined
  }
  page.value = n
  void draw()
}
function reveal(rect: DOMRect) {
  const area = surface.value,
    view = viewport.value
  if (!area || !view) return
  const box = area.getBoundingClientRect()
  const x = (rect.left + rect.width / 2 - box.left) / box.width
  if (side.value) side.value = x < 0.5 ? 'left' : 'right'
  view.scrollTo(
    Math.max(0, (side.value ? center(x) : fittingBody() ? 0.5 : x) * box.width - view.clientWidth / 2),
    Math.max(0, rect.top - box.top - view.clientHeight * 0.35),
  )
}
function currentView(): Spot {
  const area = surface.value
  const view = viewport.value
  return {
    page: page.value,
    zoom: zoom.value,
    side: side.value,
    x: area?.offsetWidth && view ? (view.scrollLeft + view.clientWidth / 2) / area.offsetWidth : 0,
    y: area?.offsetHeight && view ? (view.scrollTop + view.clientHeight / 2) / area.offsetHeight : 0,
  }
}
async function followLink(dest: Destination, fromOutline = false) {
  const doc = documentPdf
  if (!doc || busy.value) return
  const now = ++navigation
  try {
    const place = await resolveDestination(doc, dest, !!side.value && !spread)
    if (closed || now !== navigation) return
    if (!place) throw Error('unavailable')
    back.value.push(currentView())
    page.value = place.page
    // The outline belongs to the whole spread even when its X points to the original.
    if (side.value && place.x !== undefined && !(fromOutline && kind === 'bilingual'))
      side.value = place.x < 0.5 ? 'left' : 'right'
    void draw(side.value ? center(place.x) : (place.x ?? 0), place.y ?? 0, true)
  } catch {
    if (now === navigation && !closed) navigationError.value = true
  }
}
function returnToLink() {
  const spot = back.value.pop()
  if (!spot) return
  // The last Back control is removed. Keep keyboard shortcuts in the dialog.
  if (!back.value.length) dialog.value?.focus({ preventScroll: true })
  page.value = spot.page
  side.value = spot.side
  zoom.value = spot.zoom
  void draw(spot.x, spot.y)
}
const reviewing = ref(false)
const reviewHere = computed(() =>
  task.quality?.reasons.some((r) => r.output_pages?.includes(page.value)),
)
function checkPage(target: number) {
  reviewing.value = false
  if (target === page.value || !Number.isInteger(target) || target < 1 || target > pages.value) return
  if (finding.value) toggleSearch()
  back.value.push(currentView())
  jump(target)
}
function chapter(e: Event) {
  const input = e.target as HTMLSelectElement
  const dest = chapters.value[Number(input.value)]?.dest
  input.value = ''
  if (dest) void followLink(dest, true)
}
const zoom = ref(side.value ? 2 : 0)
function center(target?: number) {
  if (!side.value) return 0
  if (!spread) return side.value === 'left' ? 0.292 : 0.708
  const half = side.value === 'left' ? 0.25 : 0.75
  // The outermost zoom of a selected half fits one of its two columns.
  if (zoom.value === scales.length - 1) return half + ((target ?? 0) > half ? 0.104 : -0.104)
  return half
}
function focusSide(to: 'left' | 'right') {
  if (!pages.value) return
  const spot = spread && side.value ? currentView() : undefined
  const mirror = spot && spot.side !== to && (fittingBody() || spot.zoom === scales.length - 1)
  side.value = to
  // Comparing the two halves should not reset the reader's scale or column.
  if (!mirror) zoom.value = 2
  void draw(center(mirror ? spot.x + (to === 'left' ? -0.5 : 0.5) : undefined), spot?.y ?? 0)
}
const parent = props.view.trigger
let navigation = 0
let ticket = 0,
  closed = false,
  previous = 0,
  taskLoad: PDFDocumentLoadingTask | undefined,
  bridge: PDFWorker | undefined,
  port: Worker | undefined,
  documentPdf: PDFDocumentProxy | undefined
let painting: RenderTask | undefined, layer: TextLayer | undefined, resize: ResizeObserver | undefined
function close() {
  emit('close')
}
watch(expired, (v) => {
  if (v) close()
})
async function draw(x = center(), y = 0, destination = false) {
  const view = viewport.value,
    root = surface.value,
    doc = documentPdf
  if (!doc || !root || !view) return
  const turn = ++ticket
  navigation++
  navigationError.value = false
  painting?.cancel()
  layer?.cancel()
  visibleText.value = undefined
  error.value = false
  busy.value = true
  const number = page.value
  try {
    const sheet = await doc.getPage(number)
    if (turn !== ticket) return
    const normal = sheet.getViewport({ scale: 1 })
    if (small.value && mobileText?.page !== number) {
      const content = await sheet.getTextContent({ disableNormalization: true }).catch(() => undefined)
      if (turn !== ticket || closed) return
      mobileText = content ? { page: number, content } : undefined
      const area = content ? readingArea(content, normal, spread) : { columns: false, scale: 1 }
      const wasFitted = fittingBody()
      layout.value = area
      scales[bodyZoom] = area.scale > 1 ? area.scale * (spread ? 2 : 1) : spread ? 2.3 : 1.4
      // A selected column must not cut off a wide appendix. A page with
      // little text (for example a figure) still opens at full width.
      if (previous && previous !== number) {
        if (wasFitted && area.scale === 1) zoom.value = spread ? 2 : 0
        if (side.value && !area.columns && (!spread || zoom.value === scales.length - 1)) {
          if (!spread) side.value = undefined
          zoom.value = area.scale > 1 ? bodyZoom : spread ? 2 : 0
          x = center()
        }
      }
    }
    if (fittingBody()) x = spread ? center(x) : 0.5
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
    const lastCanvas = root.querySelector('canvas')
    if (root.contains(document.activeElement)) dialog.value?.focus({ preventScroll: true })
    root.replaceChildren(canvas, text)
    if (lastCanvas) lastCanvas.width = lastCanvas.height = 0
    root.style.width = area.width + 'px'
    root.style.height = area.height + 'px'
    view.scrollTo(
      Math.max(0, x * area.width - view.clientWidth / 2),
      Math.max(0, y * area.height - view.clientHeight * (destination ? 0.12 : 0.5)),
    )
    if (previous && previous !== number)
      doc
        .getPage(previous)
        .then((p) => p.cleanup())
        .catch(() => {})
    if (previous !== number && props.view.card) recordPage(task, kind, number)
    previous = number
    busy.value = false
    void linkLayer(sheet, area, followLink, t('跳转到文内引用', 'Go to reference'))
      .then((links) => {
        if (turn === ticket && !closed) root.append(links)
      })
      .catch(() => {
        /* Malformed optional annotations must not hide the page. */
      })
    const { TextLayer } = await import('pdfjs-dist')
    if (turn !== ticket) return
    layer = new TextLayer({
      textContentSource:
        mobileText?.page === number
          ? mobileText.content
          : sheet.streamTextContent({ disableNormalization: true }),
      container: text,
      viewport: area,
    })
    const shown = layer
    await shown.render().then(
      () => {
        if (turn === ticket && !closed) visibleText.value = shown
      },
      () => text.replaceChildren(),
    )
  } catch {
    if (turn === ticket && !closed) {
      error.value = true
      busy.value = false
    }
  }
}
function jump(n: number) {
  if (!pages.value || !Number.isInteger(n) || n === page.value) return
  if (n < 1 || n > pages.value) return
  if (side.value && !spread) side.value = 'left'
  const x = zoom.value && !side.value ? currentView().x : center()
  page.value = n
  void draw(x)
}
function enter(e: Event) {
  const field = e.target as HTMLInputElement
  jump(Number(field.value))
  field.value = String(page.value)
}
function doubleClick(event: MouseEvent) {
  const el = event.target
  if (!(el instanceof Element) || el.closest('a,button')) return
  // A desktop double click is also the browser's word selection gesture.
  // Redrawing destroys that selection and prevents quoting into a note.
  if (!small.value && el.closest('.pdf-selection span')) return
  if (window.getSelection()?.toString().trim()) return
  if (small.value && spread && side.value && zoom.value === 2 && layout.value.columns) {
    const rect = surface.value!.getBoundingClientRect()
    const x = (event.clientX - rect.left) / rect.width
    side.value = x < 0.5 ? 'left' : 'right'
    zoom.value = scales.length - 1
    void draw(center(x), (event.clientY - rect.top) / rect.height)
    return
  }
  magnify(zoom.value ? 0 : 2, event)
}
function magnify(step: number, event?: MouseEvent) {
  const root = surface.value,
    view = viewport.value
  if (!root || !view || !pages.value) return
  if (step === zoom.value) return
  if (!zoom.value && step === 1 && small.value && !event && (spread || layout.value.columns))
    return focusSide(spread ? 'right' : 'left')
  if (small.value && spread && side.value && !event) {
    if (zoom.value === 2 && step === 3 && layout.value.columns) {
      zoom.value = scales.length - 1
      return void draw(center(), 0)
    }
    if (zoom.value === 2 && step === bodyZoom && layout.value.scale > 1) {
      zoom.value = bodyZoom
      return void draw(center(), view.scrollTop ? currentView().y : 0)
    }
    if ((zoom.value === scales.length - 1 || fittingBody()) && step === zoom.value - 1)
      return focusSide(side.value)
  }
  side.value = undefined
  const box = root.getBoundingClientRect(),
    bounds = view.getBoundingClientRect()
  const x = ((event?.clientX ?? bounds.left + bounds.width / 2) - box.left) / box.width
  const y = ((event?.clientY ?? bounds.top + bounds.height / 2) - box.top) / box.height
  zoom.value = step
  void draw(x, fittingBody() && !view.scrollTop ? 0 : y)
}
// Single-finger panning belongs to the browser. Pinching previews the
// transform, then renders once at the nearest supported scale on release.
let pinch: { distance: number; x: number; y: number; factor: number } | undefined
let swipe: { x: number; y: number } | undefined
function distance(touches: TouchList) {
  const a = touches[0]!,
    b = touches[1]!
  return Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY)
}
function touchStart(e: TouchEvent) {
  const root = surface.value,
    box = root?.getBoundingClientRect()
  if (!root || !box?.width || busy.value || error.value) return
  if (e.touches.length === 1 && !zoom.value) {
    const t = e.touches[0]!
    if (t.clientX > 24 && t.clientX < innerWidth - 24) swipe = { x: t.clientX, y: t.clientY }
  }
  if (e.touches.length !== 2) return
  swipe = undefined
  const a = e.touches[0]!,
    b = e.touches[1]!
  const x = (a.clientX + b.clientX) / 2 - box.x,
    y = (a.clientY + b.clientY) / 2 - box.y
  pinch = { distance: Math.max(1, distance(e.touches)), x: x / box.width, y: y / box.height, factor: 1 }
  root.style.transformOrigin = x + 'px ' + y + 'px'
}
function touchMove(e: TouchEvent) {
  if (!pinch || e.touches.length !== 2 || !surface.value) return
  if (e.cancelable) e.preventDefault()
  const scale = scales[zoom.value]!
  pinch.factor = Math.max(
    1 / scale,
    Math.min(scales.at(-1)! / scale, distance(e.touches) / pinch.distance),
  )
  surface.value.style.transform = 'scale(' + pinch.factor + ')'
}
function finishTouch(e: TouchEvent) {
  if (pinch) {
    const { factor, x, y } = pinch
    pinch = undefined
    if (surface.value) {
      surface.value.style.transform = ''
      surface.value.style.transformOrigin = ''
    }
    if (e.type === 'touchcancel' || busy.value) return
    const target = scales[zoom.value]! * factor
    const n = scales.reduce(
      (best, k, i) => (Math.abs(k - target) < Math.abs(scales[best]! - target) ? i : best),
      zoom.value,
    )
    if (n !== zoom.value) {
      side.value = undefined
      zoom.value = n
      void draw(x, y)
    }
  } else if (swipe) {
    const start = swipe
    swipe = undefined
    const touch = e.changedTouches[0]
    if (!touch || e.type === 'touchcancel' || zoom.value || !window.getSelection()?.isCollapsed) return
    const dx = touch.clientX - start.x
    if (
      Math.abs(dx) > Math.max(64, innerWidth * 0.2) &&
      Math.abs(dx) > 2 * Math.abs(touch.clientY - start.y)
    )
      jump(page.value + (dx < 0 ? 1 : -1))
  }
}
function key(e: KeyboardEvent) {
  e.stopPropagation()
  if (e.isComposing) return
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f' && pages.value) {
    e.preventDefault()
    if (finding.value) searchBox.value?.focus()
    else toggleSearch()
    return
  }
  if (e.key === 'Escape' && finding.value) {
    e.preventDefault()
    toggleSearch()
    return
  }
  if (e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement) return
  if (e.key === 'ArrowLeft' && e.altKey && back.value.length) {
    e.preventDefault()
    return returnToLink()
  }
  if (e.key === 'PageDown' || (e.key === 'ArrowRight' && !zoom.value)) jump(page.value + 1)
  else if (e.key === 'PageUp' || (e.key === 'ArrowLeft' && !zoom.value)) jump(page.value - 1)
  else return
  e.preventDefault()
}
function releaseDocument() {
  const task = taskLoad,
    channel = bridge,
    worker = port
  taskLoad = bridge = port = undefined
  const stop = () => {
    channel?.destroy()
    worker?.terminate()
  }
  // A worker that never started cannot acknowledge a destroy message.
  const done = task?.destroy().catch(() => {})
  if (documentPdf && done) void done.finally(stop)
  else stop()
  documentPdf = undefined
}
async function load(restarted = false): Promise<void> {
  let failedToStart = false
  busy.value = true
  error.value = false
  try {
    const [{ getDocument, PDFWorker }, bytes] = await Promise.all([
      loadModule(() => import('pdfjs-dist')),
      file.arrayBuffer(),
    ])
    if (closed) return
    // Own the worker for this document. PDF.js otherwise caches a rejected
    // fallback import after a network interruption, including across retries.
    const worker = new Worker(workerUrl, { type: 'module' })
    port = worker
    const startup = new Promise<never>((_, reject) => {
      worker.onerror = () => {
        failedToStart = true
        reject(new Error('PDF worker unavailable'))
      }
    })
    bridge = PDFWorker.create({ port: worker, verbosity: 0 })
    taskLoad = getDocument({
      worker: bridge,
      data: new Uint8Array(bytes),
      enableXfa: false,
      useWasm: false,
      verbosity: 0,
    })
    documentPdf = await Promise.race([taskLoad.promise, startup])
    worker.onerror = null
    if (closed) return
    pages.value = documentPdf.numPages
    void outline(documentPdf)
      .then((rows) => {
        if (!closed) chapters.value = rows
      })
      .catch(() => {})
    page.value = start <= pages.value ? start : 1
    let width = viewport.value!.clientWidth
    resize = new ResizeObserver(() => {
      if (viewport.value && width !== viewport.value.clientWidth) {
        const spot = currentView()
        width = viewport.value.clientWidth
        void draw(side.value ? center(spot.x) : spot.x, spot.y)
      }
    })
    resize.observe(viewport.value!)
    await draw()
  } catch {
    releaseDocument()
    if (!closed) {
      if (failedToStart && !restarted && navigator.onLine) return load(true)
      error.value = true
      busy.value = false
    }
  }
}
async function retry() {
  // The retry button leaves the DOM as soon as the new attempt starts.
  dialog.value?.focus({ preventScroll: true })
  if (documentPdf) return draw()
  if (!closed && !busy.value) await load()
}
onMounted(() => {
  dialog.value?.showModal()
  void load()
})
onBeforeUnmount(() => {
  closed = true
  switchLife.abort()
  ticket++
  navigation++
  resize?.disconnect()
  mobileText = undefined
  painting?.cancel()
  layer?.cancel()
  releaseDocument()
  const canvas = surface.value?.querySelector('canvas')
  if (canvas) canvas.width = canvas.height = 0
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
      <div class="pdf-top">
        <header>
          <button class="icon" :aria-label="t('关闭译稿', 'Close PDF')" @click="close"><X /></button>
          <div
            v-if="small && (spread || layout.columns || layout.scale > 1)"
            class="pdf-crop"
            role="group"
            :aria-label="t('阅读区域', 'View area')"
          >
            <button :aria-pressed="zoom === 0" @click="magnify(0)">{{ t('整页', 'Full') }}</button>
            <button
              v-if="!spread && !layout.columns"
              :title="t('按正文宽度缩放', 'Fit text width')"
              :aria-pressed="zoom === bodyZoom"
              @click="magnify(bodyZoom)"
            >
              {{ t('正文', 'Text width') }}
            </button>
            <template v-else>
              <button :aria-pressed="side === 'left'" @click="focusSide('left')">
                {{ kind === 'bilingual' ? t('原文', 'Source') : t('左侧', 'Left') }}
              </button>
              <button :aria-pressed="side === 'right'" @click="focusSide('right')">
                {{ kind === 'bilingual' ? t('译文', 'Target') : t('右侧', 'Right') }}
              </button>
            </template>
          </div>
          <h2 v-else>
            {{ pdfName(kind) }}
            <small v-if="!small && pages > 1 && sourcePage !== page">
              {{ t('原文第 ', 'Source p. ') }}{{ sourcePage }}{{ t(' 页', '') }}
            </small>
          </h2>
          <div class="pdf-context">
            <button
              v-if="back.length"
              class="link return-link"
              type="button"
              @click="returnToLink"
              :aria-label="t('返回跳转前的位置', 'Back to previous location')"
            >
              <ArrowLeft />
              {{ t('返回', 'Back') }}
            </button>
            <label v-if="chapters.length" class="pdf-outline">
              <List />
              {{ t('目录', 'Outline') }}
              <select :aria-label="t('文档目录', 'Document outline')" @change="chapter">
                <option value="" disabled selected>{{ t('跳至章节', 'Jump to section') }}</option>
                <option v-for="(entry, i) in chapters" :key="i" :value="i">
                  {{ '　'.repeat(Math.min(entry.depth, 5)) + entry.title }}
                </option>
              </select>
            </label>
            <button
              class="link change-copy"
              v-if="task.available_outputs.includes(alternate)"
              :aria-label="t('切换到', 'Switch to ') + pdfName(alternate)"
              :disabled="switching || !pages"
              @click="swap"
            >
              <LoaderCircle v-if="switching" class="activity-indicator" />
              <ArrowLeftRight v-else />
              {{ alternate === 'monolingual' ? t('译文版', 'Translation') : t('双语版', 'Bilingual') }}
            </button>
            <button
              class="link quality-open"
              v-if="task.quality?.reasons.length && pages"
              aria-haspopup="dialog"
              :title="t('译稿核对', 'Translation review')"
              :aria-label="t('译稿核对', 'Translation review')"
              :aria-description="
                reviewHere ? t('本页有核对提示', 'This page has items to check') : undefined
              "
              :class="{ here: reviewHere }"
              @click="reviewing = true"
            >
              <ListChecks />
              {{ t('核对', 'Review') }}
            </button>
            <span :title="modelLabel(task)">
              {{ editionRange(task) }}
              <template v-if="!small">· {{ modelLabel(task) }}</template>
              <template v-else-if="task.profile_version">
                · {{ t('配置 v', 'Profile v') + task.profile_version }}
              </template>
              <template v-if="selectedTime">
                ·
                <time :datetime="task.created_at">{{ selectedTime }}</time>
              </template>
              <template v-if="small && pages > 1 && sourcePage !== page">
                · {{ t('原文第 ', 'Source p. ') }}{{ sourcePage }}{{ t(' 页', '') }}
              </template>
            </span>
          </div>
          <button
            class="icon"
            :class="{ on: finding }"
            :disabled="!pages"
            ref="findButton"
            :aria-label="t('在 PDF 中查找', 'Find in PDF')"
            :aria-expanded="finding"
            :title="t('在 PDF 中查找', 'Find in PDF')"
            @click="toggleSearch"
          >
            <Search />
          </button>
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
        <PdfFind
          v-if="finding && documentPdf"
          ref="searchBox"
          :doc="documentPdf"
          :page="page"
          :layer="visibleText"
          @close="toggleSearch"
          @goto="findPage"
          @reveal="reveal"
        />
      </div>
      <div
        class="pdf-viewport"
        ref="viewport"
        :aria-busy="busy"
        @touchstart.passive="touchStart"
        @touchmove="touchMove"
        @touchend="finishTouch"
        @touchcancel="finishTouch"
      >
        <div ref="surface" class="pdf-surface" v-show="!error" @dblclick="doubleClick"></div>
        <p v-if="navigationError" class="pdf-wait" role="alert">
          {{ t('文档中找不到这个引用目标。', 'Reference destination not found.') }}
        </p>
        <p v-if="error" role="alert">
          <button type="button" class="link" @click="retry">{{ t('重新加载', 'Retry') }}</button>
          {{
            t(
              '本页无法显示。可下载已校验的 PDF 继续阅读。',
              'This page could not be displayed. Download the verified PDF to keep reading.',
            )
          }}
        </p>
      </div>
      <small v-if="switchIssue" role="alert" class="pdf-wait">{{ switchIssue }}</small>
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
        <PdfNotes
          v-if="view.card && pages"
          :view="view"
          :card="view.card"
          :surface="surface"
          :page="sourcePage"
        />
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
  <Modal v-if="reviewing" :title="t('译稿核对', 'Translation review')" @close="reviewing = false">
    <div class="pdf-review">
      <p class="hint">
        {{ editionRange(task) }} ·
        <bdi>{{ modelLabel(task) }}</bdi>
      </p>
      <QualityReview
        :task="task"
        :can-open="true"
        :review-kind="kind"
        :current="page"
        v-slot="{ page: target, label }"
      >
        <button
          type="button"
          :aria-label="label"
          :title="label"
          class="review-jump"
          :aria-current="target === page ? 'page' : undefined"
          @click="checkPage(target)"
        >
          {{ target }}
        </button>
      </QualityReview>
    </div>
  </Modal>
</template>
<style src="./pdf-reader.css"></style>

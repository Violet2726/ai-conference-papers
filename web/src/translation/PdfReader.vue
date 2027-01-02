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
import type { PDFDocumentLoadingTask, PDFDocumentProxy, PDFWorker, TextLayer } from 'pdfjs-dist'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import Modal from '../ui/Modal.vue'
import QualityReview from './QualityReview.vue'
import PdfFind from './PdfFind.vue'
import PdfIndex from './PdfIndex.vue'
import type { Landmark } from './landmarks.ts'
import PdfNotes from './PdfNotes.vue'
import { printedLocation, uniqueHit, type Quote } from './pdf-excerpts.ts'
import { quoteHits, rangesOf } from './pdf-find.ts'
import {
  connection,
  getPDF,
  holdVerifiedPdf,
  pdfCacheBytes,
  serviceIssue,
  serviceMessage,
  cloudJobs,
  uploads,
} from './client.ts'
import { expired } from '../account/session.ts'
import { loadModule } from '../ui/assets.ts'
import { t, download } from '../ui/preferences.ts'
import { recordPage, documentView, type DocumentView } from './reader.ts'
import {
  processingOnly,
  pdfName,
  editionLabel,
  editionParts,
  editionRange,
  modelLabel,
  copyTime,
  outputName,
} from './status.ts'
import { availablePdfs, pdfKinds, locatedReasons } from '../../../contracts/editions.ts'
import { linkLayer, resolveDestination, type Chapter, type Destination } from './navigation.ts'
import { mirrorPoint, pdfScope, type PdfKind } from '../../../contracts/position.ts'
import { paintPage } from './pdf-page.ts'
import type { Point, PageLayout } from './page-layout.ts'

const props = defineProps<{ view: DocumentView }>()
const emit = defineEmits<{ close: [] }>()
const { task, start, trigger: parent } = props.view
const view = shallowRef(props.view)
watch(
  () => view.value.file,
  (file, _, cleanup) => {
    const release = holdVerifiedPdf(file)
    if (release) cleanup(release)
  },
  { immediate: true },
)
const kind = computed(() => view.value.kind)
const spread = computed(() => kind.value === 'bilingual')
const editions = computed(() =>
  view.value.card ? availablePdfs(cloudJobs.value, view.value.card.id) : [],
)
const selectedTime = computed(() => copyTime(task, editions.value))
const url = ref(URL.createObjectURL(view.value.file))
const alternatives = computed(() => pdfKinds(task, uploads.value).filter((k) => k !== kind.value))
const pendingKind = ref<PdfKind>()
const switching = shallowRef<AbortController>()
const readerIssue = ref('')
const dialog = ref<HTMLDialogElement>(),
  viewport = ref<HTMLElement>(),
  surface = ref<HTMLElement>()
// The verified file can open in the browser before a PDF.js worker
// has started. Use the requested PDF page in that link from the outset.
const pages = ref(0),
  page = ref(start),
  busy = ref(true),
  error = ref(false)
const excerpt = pdfScope(task)
const firstOf = (k: PdfKind) => (k === 'original' ? 1 : (excerpt.first ?? 1))
function checkPages(doc: PDFDocumentProxy, k: PdfKind) {
  // Older tasks may have no total count. A source must still contain
  // the whole published range. Two full editions must have equal length.
  const expected =
    k !== 'original' && excerpt.first
      ? excerpt.last - excerpt.first + 1
      : (task.source_pages ?? (!excerpt.first ? pages.value : 0))
  if (
    (expected && doc.numPages !== expected) ||
    (k === 'original' && excerpt.last && doc.numPages < excerpt.last)
  )
    throw Error('PDF_RENDER_FAILED')
}
const firstPage = computed(() => firstOf(kind.value))
const sourcePage = computed(() => page.value + firstPage.value - 1)
function covered(source: number) {
  return excerpt.first ? Math.max(excerpt.first, Math.min(excerpt.last, source)) : source
}
const boundary = computed(() => {
  const target = covered(sourcePage.value)
  if (target !== sourcePage.value) return t('原文第 ' + target + ' 页', 'Source p. ' + target)
})
function switchName(next: PdfKind) {
  const name = t('切换到', 'Switch to ') + pdfName(next)
  return boundary.value ? name + ' · ' + boundary.value : name
}
const contextLabel = computed(() => {
  if (kind.value === 'original') {
    if (boundary.value)
      return t('此页无译稿，切换至', 'No translation here. Switch to ') + boundary.value
    return (small.value ? t('原文 · ', 'Original · ') : '') + editionLabel(task)
  }
  if (!small.value || firstPage.value === 1 || pages.value <= 1) return editionRange(task)
  const parts = editionParts(task)
  const at = t('原文第 ', 'Source p. ') + sourcePage.value + t(' 页', '')
  // The footer already shows the PDF number. Keep the source position
  // visible even if a long upload name takes up the rest of the row.
  parts.pop()
  const last = firstPage.value + pages.value - 1
  parts.splice(1, 0, at + ' (' + firstPage.value + '–' + last + ')')
  return parts.join(' · ')
})
const indexDocument = shallowRef<PDFDocumentProxy>()
const finding = ref(false),
  searchBox = ref<InstanceType<typeof PdfFind>>(),
  findButton = ref<HTMLButtonElement>()
const visibleText = shallowRef<TextLayer>()
const navigationError = ref(false)
const reviewing = ref(false)
const reviewItems = computed(() => locatedReasons(task.quality))
const reviewHere = computed(() => {
  const items = reviewItems.value.filter((r) => r.output_pages?.includes(page.value))
  if (!items.length) return
  return processingOnly(items) ? 'note' : 'check'
})

// One page coordinate works for full sheets, reading columns and magnified figures.
const handheld = window.matchMedia(
  '(max-width:49rem), (pointer:coarse) and (max-height:35rem) and (max-width:64rem)',
)
const small = ref(handheld.matches)
const reading = -1
const zoom = ref(small.value ? reading : 1)
const side = ref<'left' | 'right'>('right')
const scales = (wide: boolean) =>
  wide ? [1, 1.4, 2, 2.8, 3.6, 5, 6.5, 8] : [1, 1.4, 2, 2.5, 3.4, 4.2, 5]
// PDF coordinates and the position of that point in the viewport travel
// together. A figure caption at the foot of the view must stay there on
// comparison, even if one edition is too short to scroll that far.
type Anchor = Point & { fx?: number; fy?: number }
type Spot = Anchor & { page: number; zoom: number }
const back = ref<Spot[]>([])
let findOrigin: Spot | undefined
let retrySpot: Spot | undefined, lastAnchor: Spot | undefined
let pendingSpot: Spot | undefined, beforeDetail: Spot | undefined
let renderedWidth = 0
let placed: (Point & { height: number }) | undefined
let layout: PageLayout | undefined
let current: { doc: PDFDocumentProxy; load: PDFDocumentLoadingTask } | undefined
let bridge: PDFWorker | undefined, port: Worker | undefined
let painting: AbortController | undefined, resize: ResizeObserver | undefined
let navigation = 0
let previous = 0
let closed = false
const center = () => (spread.value ? (side.value === 'left' ? 0.25 : 0.75) : 0.5)
function atPlacement(v: HTMLElement) {
  return (
    placed &&
    placed.height === v.clientHeight &&
    Math.abs(placed.x - v.scrollLeft) < 1 &&
    Math.abs(placed.y - v.scrollTop) < 1
  )
}
// Mapping a rounded scroll offset back to PDF coordinates on every
// comparison gradually moves the paragraph, even without a gesture.
function comparisonSpot() {
  const v = viewport.value
  return lastAnchor && v && atPlacement(v) ? lastAnchor : currentView()
}
function currentView(fx = 0.5, fy = 0.35): Spot {
  const v = viewport.value
  const box = surface.value?.getBoundingClientRect()
  const area = v?.getBoundingClientRect()
  const point =
    v && layout && area && box
      ? layout.onPage({
          x: area.left - box.left + v.clientWidth * fx,
          y: area.top - box.top + v.clientHeight * fy,
        })
      : { x: center(), y: 0 }
  return { page: page.value, zoom: zoom.value, ...point }
}
function scrollToPoint(point: Anchor) {
  const { fy = 0.35, fx = 0.5 } = point
  const v = viewport.value,
    root = surface.value
  if (!v || !root || !layout) return
  const where = layout.onScreen(point)
  const flowing = zoom.value === reading
  const index = flowing && spread.value && point.x >= 0.5 ? 1 : 0
  if (spread.value) side.value = point.x < 0.5 ? 'left' : 'right'
  root.style.height = (layout.heights[index] ?? layout.height) + 'px'
  const x = flowing ? index * v.clientWidth : where.x - v.clientWidth * fx
  lastAnchor = { page: page.value, zoom: zoom.value, x: point.x, y: point.y, fx, fy }
  v.scrollTo(Math.max(0, x), point.y === 0 ? 0 : Math.max(0, where.y - v.clientHeight * fy))
  // A fitted landscape page has two columns in view. Its centre lies
  // in the gutter. Never project that back over a known column anchor.
  placed = { x: v.scrollLeft, y: v.scrollTop, height: v.clientHeight }
}
function toggleSearch() {
  if (!pages.value) return
  CSS.highlights?.delete('paper-quote')
  finding.value = !finding.value
  findOrigin = finding.value ? comparisonSpot() : undefined
  if (!finding.value) void nextTick(() => findButton.value?.focus({ preventScroll: true }))
}
function rememberFindOrigin() {
  if (findOrigin) {
    back.value.push(findOrigin)
    findOrigin = undefined
  }
}
function findPage(n: number) {
  if (n === page.value || !pages.value || n < 1 || n > pages.value) return
  rememberFindOrigin()
  jump(n)
}
function reveal(rect: DOMRect) {
  if (!surface.value || !layout) return
  const visible = viewport.value?.getBoundingClientRect()
  if (
    visible &&
    rect.top >= visible.top &&
    rect.bottom <= visible.bottom &&
    rect.left >= visible.left &&
    rect.right <= visible.right
  )
    return
  // Reaching a distant column or a footnote on the current page is also a jump.
  rememberFindOrigin()
  const box = surface.value.getBoundingClientRect()
  scrollToPoint(layout.onPage({ x: rect.left + rect.width / 2 - box.left, y: rect.top - box.top }))
}
async function followLink(dest: Destination, fromOutline = false) {
  const doc = current?.doc
  if (!doc || busy.value) return
  const now = ++navigation
  try {
    const place = await resolveDestination(doc, dest, zoom.value === reading, spread.value)
    if (closed || now !== navigation) return
    if (!place) throw Error('unavailable')
    back.value.push(comparisonSpot())
    let x = place.x ?? center()
    if (spread.value && fromOutline && zoom.value === reading)
      x = (x % 0.5) + (side.value === 'right' ? 0.5 : 0)
    void draw({ page: place.page, zoom: zoom.value, x, y: place.y ?? 0, fy: 0.12 })
  } catch {
    if (now === navigation && !closed) navigationError.value = true
  }
}
function returnToLink() {
  const spot = back.value.pop()
  if (!spot) return
  if (!back.value.length) dialog.value?.focus({ preventScroll: true })
  void draw(spot)
}
function checkPage(target: number) {
  reviewing.value = false
  if (target === page.value || !Number.isInteger(target) || target < 1 || target > pages.value) return
  if (finding.value) toggleSearch()
  back.value.push(comparisonSpot())
  jump(target)
}

function locate(ranges: Range[]) {
  if (layout && surface.value) return printedLocation(ranges, surface.value, layout, kind.value)
}
function openQuote(quote: Quote) {
  const target = quote.page - firstPage.value + 1
  if (!current || busy.value || switching.value || target < 1 || target > pages.value) return
  if (finding.value) toggleSearch()
  back.value.push(comparisonSpot())
  const x = quote.point?.x ?? 0.5
  const position = spread.value ? (x + (quote.side === 'translation' ? 1 : 0)) / 2 : x
  void draw({ page: target, x: position, y: quote.point?.y ?? 0, zoom: zoom.value }, undefined, quote)
}
async function markQuote(
  quote: Quote,
  doc: PDFDocumentProxy,
  layer: TextLayer | undefined,
  signal: AbortSignal,
) {
  if (quote.side === 'both') return
  const hits = layer ? await quoteHits(doc, page.value, quote.text, signal) : []
  if (signal.aborted || finding.value) return
  const matches = (layer ? rangesOf(layer, page.value, hits) : []).flatMap(({ ranges }) => {
    const location = locate(ranges)
    return location?.side === quote.side && location.point ? [{ ranges, point: location.point }] : []
  })
  const chosen =
    matches[
      uniqueHit(
        quote.point,
        matches.map((m) => m.point),
      )
    ]
  if (!chosen) {
    readerIssue.value = t(
      '已打开原页。未找到唯一匹配，请核对选文。',
      'Page opened. No unique match for this passage.',
    )
    return
  }
  if (CSS.highlights) {
    const mark = new Highlight()
    for (const range of chosen.ranges) mark.add(range)
    CSS.highlights.set('paper-quote', mark)
  }
  const bounds = chosen.ranges[0]?.getClientRects()[0]
  if (bounds && viewport.value && atPlacement(viewport.value)) reveal(bounds)
}
function openIndex() {
  if (!current || busy.value || switching.value) return
  if (finding.value) toggleSearch()
  indexDocument.value = current.doc
}
function chooseEntry(entry: Chapter | Landmark) {
  const doc = indexDocument.value
  indexDocument.value = undefined
  if (!doc || doc !== current?.doc || busy.value) return
  if ('dest' in entry) return void followLink(entry.dest, true)
  back.value.push(comparisonSpot())
  const fy = entry.placement === 'lower' ? 0.76 : entry.placement === 'upper' ? 0.14 : 0.5
  void draw({ page: entry.page, zoom: zoom.value, ...entry.point, fy })
}
function close() {
  emit('close')
}
watch(expired, (v) => {
  if (v) close()
})

function matchingSpot(before: Spot, from: PdfKind, to: PdfKind): Spot {
  if (from === to) return before
  const source = firstOf(from) + before.page - 1
  const dest = to === 'original' ? source : covered(source)
  const page = dest - firstOf(to) + 1
  // The source occupies the left half of a bilingual sheet. Outside a
  // translated range, announce the boundary and start at the top of it.
  const wide = to === 'bilingual'
  const anchor = dest === source ? before : { x: 0.5, y: 0, zoom: before.zoom }
  const single = from === 'bilingual' ? mirrorPoint(anchor, true).x : anchor.x
  const x = wide ? ((from === 'original' ? 0 : 1) + single) / 2 : single
  const ratio = from === 'bilingual' ? 0.5 : wide ? 2 : 1
  // On desktop keep an overview an overview. A manual zoom is physical
  // magnification of a source page, independent of the width of a spread.
  const z =
    before.zoom <= 1 ? before.zoom : Math.max(1, Math.min(scales(wide).at(-1)!, before.zoom * ratio))
  return { ...anchor, page, x, zoom: z }
}

type Replacement = { view: DocumentView; doc: PDFDocumentProxy; load: PDFDocumentLoadingTask }
// Only retain the opposite, already rendered page for quick comparisons.
// A fresh access grant and the same verified Blob are required on every flip.
type Opposite = Replacement & {
  layout: PageLayout
  canvas: HTMLCanvasElement
  nodes: Node[]
  layer: TextLayer
  width: number
  page: number
  zoom: number
}
let opposite: Opposite | undefined, releaseTimer: ReturnType<typeof setTimeout> | undefined
function forget() {
  clearTimeout(releaseTimer)
  if (!opposite) return
  opposite.canvas.width = opposite.canvas.height = 0
  void opposite.load.destroy().catch(() => {})
  opposite = undefined
}
function park(root: HTMLElement, canvas: HTMLCanvasElement | null, width: number, next: Blob) {
  const layer = visibleText.value
  if (
    current &&
    canvas &&
    layout &&
    layer &&
    root.querySelector('.pdf-links') &&
    view.value.file.size + next.size <= pdfCacheBytes &&
    canvas.width * canvas.height <= 6_100_000
  ) {
    opposite = {
      ...current,
      view: view.value,
      layout,
      canvas,
      nodes: [...root.childNodes],
      layer,
      width,
      page: page.value,
      zoom: zoom.value,
    }
    releaseTimer = setTimeout(forget, 90000)
    return
  }
  if (current) void current.load.destroy().catch(() => {})
}
// Full-source links may land outside a translation. Keep the two
// histories independent, including after the rendered page is evicted.
let otherHistory: { kind: PdfKind; spots: Spot[] } | undefined
function activate(copy: Replacement) {
  if (finding.value) toggleSearch()
  const next = copy.view.kind
  if (excerpt.first && (kind.value === 'original' || next === 'original')) {
    const incoming = otherHistory
    if (boundary.value) back.value.push(comparisonSpot())
    otherHistory = { kind: kind.value, spots: back.value }
    back.value = incoming ? incoming.spots.map((s) => matchingSpot(s, incoming.kind, next)) : []
  } else back.value = back.value.map((s) => matchingSpot(s, kind.value, next))
  pages.value = copy.doc.numPages
  URL.revokeObjectURL(url.value)
  url.value = URL.createObjectURL(copy.view.file)
  view.value = documentView.value = copy.view
  current = { load: copy.load, doc: copy.doc }
  indexDocument.value = undefined
}
async function draw(spot: Spot, copy?: Replacement, quote?: Quote) {
  const root = surface.value,
    v = viewport.value,
    doc = copy?.doc ?? current?.doc
  if (closed || !doc || !root || !v) return
  navigation++
  CSS.highlights?.delete('paper-quote')
  readerIssue.value = ''
  painting?.abort()
  const drawing = (painting = new AbortController())
  const signal = drawing.signal
  const cached = copy && copy === opposite ? opposite : undefined
  if (!cached) forget()
  const nextKind = copy?.view.kind ?? kind.value
  const wide = nextKind === 'bilingual'
  // Until activation, the incoming coordinates belong to a different
  // edition. A resize or worker restart still owns the visible one.
  pendingSpot = copy ? undefined : spot
  busy.value = true
  error.value = navigationError.value = false
  try {
    // A failed worker may leave getPage, annotations or text content
    // pending forever. Abandon the whole frame, including a pending swap.
    const interrupted = new Promise<never>((_, reject) => {
      if (!cached) signal.addEventListener('abort', () => reject(signal.reason), { once: true })
    })
    const sheet = cached ? undefined : await Promise.race([doc.getPage(spot.page), interrupted])
    if (signal.aborted) return
    const frame = sheet
      ? await Promise.race([
          paintPage(
            sheet,
            v.clientWidth - (spot.zoom === reading ? 0 : 12),
            spot.zoom,
            wide,
            signal,
            firstOf(nextKind) === 1 && spot.page === 1,
          ),
          interrupted,
        ])
      : undefined
    if (signal.aborted) {
      if (frame) frame.canvas.width = frame.canvas.height = 0
      return
    }
    const oldCanvas = root.querySelector('canvas')
    if (root.contains(document.activeElement)) dialog.value?.focus({ preventScroll: true })
    // The file, page, annotation layer and download target change together,
    // after the first successful paint of the requested edition.
    if (copy) {
      spot = matchingSpot(comparisonSpot(), kind.value, nextKind)
      clearTimeout(releaseTimer)
      opposite = undefined
      park(root, oldCanvas, v.clientWidth, copy.view.file)
      activate(copy)
    }
    if (cached) {
      visibleText.value = cached.layer
      layout = cached.layout
      root.replaceChildren(...cached.nodes)
    } else if (frame) {
      visibleText.value = undefined
      frame.canvas.setAttribute('aria-label', pdfName(nextKind) + ' · ' + spot.page)
      layout = frame.layout
      root.replaceChildren(frame.canvas, frame.text)
    } else return
    if (oldCanvas && oldCanvas !== opposite?.canvas) oldCanvas.width = oldCanvas.height = 0
    const changed = page.value !== spot.page || !!copy
    if (changed || spot.zoom <= 1) beforeDetail = undefined
    page.value = spot.page
    zoom.value = spot.zoom
    v.classList.toggle('reading', spot.zoom === reading)
    root.style.width = layout.width + 'px'
    renderedWidth = v.clientWidth
    retrySpot = undefined
    scrollToPoint(spot)
    if (!copy && previous && previous !== spot.page)
      void doc
        .getPage(previous)
        .then((p) => p.cleanup())
        .catch(() => {})
    if (changed || !previous) {
      clearTimeout(scrollTimer)
      dirty = false
      if (view.value.card) recordPage(task, nextKind, spot.page, bookmark(spot))
    }
    previous = spot.page
    busy.value = false
    if (!sheet || !frame) return
    void linkLayer(sheet, frame.area, followLink, t('跳转到文内引用', 'Go to reference'))
      .then((links) => {
        if (!signal.aborted) root.append(frame.placeLinks(links))
      })
      .catch(() => {})
    void frame
      .select()
      .catch(() => {
        frame.text.replaceChildren()
        return undefined
      })
      .then((shown) => {
        if (signal.aborted) return
        visibleText.value = shown
        if (quote) return markQuote(quote, doc, shown, signal)
      })
      .catch(() => {
        if (!signal.aborted)
          readerIssue.value = t('已打开原页，暂时无法高亮摘录。', 'Page opened. Highlight unavailable.')
      })
    return true
  } catch {
    if (!signal.aborted) {
      busy.value = false
      if (copy) throw Error('PDF_RENDER_FAILED')
      retrySpot = spot
      error.value = true
    }
  } finally {
    if (painting === drawing) pendingSpot = undefined
  }
}
function jump(n: number) {
  if (!pages.value || !Number.isInteger(n) || n === page.value || n < 1 || n > pages.value) return
  // A double tap inspects the current page only. Manual scale choices
  // still carry over when paging through a series of similar figures.
  const scale = beforeDetail?.zoom ?? zoom.value
  void draw({ page: n, x: scale > 1 ? currentView().x : center(), y: 0, zoom: scale })
}
function enter(e: Event) {
  const field = e.target as HTMLInputElement
  jump(Number(field.value))
  field.value = String(page.value)
}
function focusSide(to: 'left' | 'right') {
  if (!layout || switching.value || !current) return
  const spot = pendingSpot ?? comparisonSpot()
  const x = spread.value ? (spot.x % 0.5) + (to === 'right' ? 0.5 : 0) : spot.x
  // The other half can fit completely. A clamped scrollTop of zero
  // there must not erase a point in the longer side of the spread.
  const next = { ...spot, x, zoom: reading }
  if (zoom.value === reading && !busy.value) {
    scrollToPoint(next)
    dirty = true
    remember()
  } else void draw(next)
}

function localScale(spot: Point) {
  if (!layout || !viewport.value) return 1
  const tile = layout.tileAt(spot)
  return tile.width / ((tile.r - tile.x) * viewport.value.clientWidth)
}
function magnify(change: 'out' | 'in' | 'full') {
  // A second gesture can supersede a slow high-resolution paint.
  // Base it on the requested scale, while keeping the visible frame.
  if (!pages.value || !current || switching.value) return
  const spot = pendingSpot ?? currentView()
  const currentScale = spot.zoom === reading ? localScale(spot) : spot.zoom
  const stops = scales(spread.value)
  const step =
    change === 'in'
      ? (stops.find((v) => v > currentScale + 0.12) ?? stops.at(-1)!)
      : change === 'full' || spot.zoom === reading
        ? 1
        : (stops.findLast((v) => v < currentScale - 0.12) ?? 1)
  if (step === spot.zoom) return
  void draw({ ...spot, zoom: step, y: pendingSpot || viewport.value?.scrollTop ? spot.y : 0 })
}
function doubleClick(e: MouseEvent) {
  if (performance.now() - lastTapZoom < 450) return
  zoomAt(e.target, e.clientX, e.clientY)
}
function zoomAt(el: EventTarget | null, x: number, y: number) {
  const v = viewport.value
  if (!v || busy.value || !(el instanceof Element) || el.closest('a,button')) return
  if (!small.value && el.closest('.pdf-selection span')) return
  if (window.getSelection()?.toString().trim()) return
  const bounds = v.getBoundingClientRect()
  const spot = currentView((x - bounds.left) / bounds.width, (y - bounds.top) / bounds.height)
  if (zoom.value > 1 && beforeDetail && beforeDetail.page === page.value) {
    void draw(beforeDetail)
    return
  }
  if (zoom.value <= 1) beforeDetail = comparisonSpot()
  const column = small.value && zoom.value === reading && layout?.columnAt(spot)
  if (column) {
    const scale = Math.min(scales(spread.value).at(-1)!, 0.92 / column.width)
    void draw({ ...spot, x: column.center, zoom: scale, fy: 0.5 })
    return
  }
  // Small table cells need a larger first jump than body type. A
  // bilingual sheet packs two physical pages into the same width.
  const detail = small.value ? 2.8 * (spread.value ? 2 : 1) : 2
  const scale =
    zoom.value > 1
      ? small.value
        ? reading
        : 1
      : Math.min(scales(spread.value).at(-1)!, Math.max(detail, localScale(spot) * 1.8))
  void draw({ ...spot, zoom: scale, fy: 0.5 })
}

// Keep native one-finger scrolling. During a pinch CSS previews the
// transformation, then one render restores the same point under the fingers.
let pinch:
  { distance: number; spot: Spot; factor: number; fx: number; fy: number; scale: number } | undefined
type Tap = Point & { time: number }
let swipe: Tap | undefined,
  tap: Tap | undefined,
  lastTapZoom = -Infinity
function distance(touches: TouchList) {
  const a = touches[0]!,
    b = touches[1]!
  return Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY)
}
function touchStart(e: TouchEvent) {
  const root = surface.value,
    v = viewport.value
  if (!root || !v || !layout || busy.value || error.value) return
  if (e.touches.length === 1) {
    const t = e.touches[0]!
    if (t.clientX > 24 && t.clientX < innerWidth - 24)
      swipe = { x: t.clientX, y: t.clientY, time: performance.now() }
  }
  if (e.touches.length !== 2) return
  tap = swipe = undefined
  const a = e.touches[0]!,
    b = e.touches[1]!,
    box = root.getBoundingClientRect(),
    bounds = v.getBoundingClientRect()
  const x = (a.clientX + b.clientX) / 2,
    y = (a.clientY + b.clientY) / 2
  const fx = (x - bounds.x) / bounds.width,
    fy = (y - bounds.y) / bounds.height
  const spot = currentView(fx, fy)
  pinch = {
    distance: Math.max(1, distance(e.touches)),
    spot,
    factor: 1,
    fx,
    fy,
    scale: localScale(spot),
  }
  root.style.transformOrigin = x - box.x + 'px ' + (y - box.y) + 'px'
}
function touchMove(e: TouchEvent) {
  if (!pinch || e.touches.length !== 2 || !surface.value) return
  if (e.cancelable) e.preventDefault()
  pinch.factor = Math.max(
    1 / pinch.scale,
    Math.min(scales(spread.value).at(-1)! / pinch.scale, distance(e.touches) / pinch.distance),
  )
  surface.value.style.transform = 'scale(' + pinch.factor + ')'
}
function finishTouch(e: TouchEvent) {
  if (pinch) {
    const { factor, scale, spot, fx, fy } = pinch
    pinch = undefined
    if (surface.value) {
      surface.value.style.transform = ''
      surface.value.style.transformOrigin = ''
    }
    if (e.type === 'touchcancel' || busy.value || Math.abs(factor - 1) < 0.05) return
    void draw({ ...spot, zoom: Math.max(1, scale * factor), fy, fx })
  } else if (swipe) {
    const start = swipe
    swipe = undefined
    const touch = e.changedTouches[0]
    if (!touch || e.type === 'touchcancel' || window.getSelection()?.toString()) return
    const dx = touch.clientX - start.x,
      dy = touch.clientY - start.y,
      now = performance.now()
    // Touch browsers do not consistently synthesize a double click on
    // figures. Leave selection, links and the OS back gesture to the browser.
    if (
      small.value &&
      now - start.time < 300 &&
      Math.hypot(dx, dy) < 10 &&
      e.target instanceof Element &&
      !e.target.closest('a,button')
    ) {
      if (tap && now - tap.time < 360 && Math.hypot(start.x - tap.x, start.y - tap.y) < 30) {
        lastTapZoom = now
        tap = undefined
        zoomAt(e.target, touch.clientX, touch.clientY)
      } else tap = start
      return
    }
    tap = undefined
    if (
      zoom.value <= 1 &&
      Math.abs(dx) > Math.max(64, innerWidth * 0.2) &&
      Math.abs(dx) > 2 * Math.abs(dy)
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
  const v = viewport.value
  if (v && ['ArrowUp', 'ArrowDown'].includes(e.key) && !e.altKey && !e.metaKey && !e.ctrlKey) {
    e.preventDefault()
    v.scrollBy(0, e.key === 'ArrowUp' ? -56 : 56)
    return
  }
  if (e.key === 'PageDown' || (e.key === 'ArrowRight' && zoom.value <= 1)) jump(page.value + 1)
  else if (e.key === 'PageUp' || (e.key === 'ArrowLeft' && zoom.value <= 1)) jump(page.value - 1)
  else return
  e.preventDefault()
}
function release() {
  indexDocument.value = undefined
  forget()
  const worker = port,
    channel = bridge,
    task = current?.load
  current = bridge = port = undefined
  const finish = () => {
    channel?.destroy()
    worker?.terminate()
  }
  if (task)
    void task
      .destroy()
      .catch(() => {})
      .finally(finish)
  else finish()
}
async function prepare(file: Blob, signal?: AbortSignal) {
  const [{ getDocument, PDFWorker }, bytes] = await Promise.all([
    loadModule(() => import('pdfjs-dist')),
    file.arrayBuffer(),
  ])
  signal?.throwIfAborted()
  if (closed) throw Error('closed')
  // One private worker per open reader. The two editions share the worker
  // during a switch, but each owns its PDF.js document and can fail independently.
  if (!port) {
    const created = new Worker(workerUrl, { type: 'module' })
    port = created
    // PDF.js cannot resolve an outstanding paint after the worker dies.
    // Preserve the last frame and retry the verified in-memory file.
    const lost = () => {
      if (closed || port !== created || !current) return
      retrySpot = pendingSpot ?? lastAnchor ?? currentView()
      switching.value?.abort()
      painting?.abort()
      pendingSpot = undefined
      resize?.disconnect()
      forget()
      indexDocument.value = undefined
      current = undefined
      bridge?.destroy()
      bridge = port = undefined
      created.terminate()
      busy.value = false
      error.value = true
    }
    created.addEventListener('error', lost)
    created.addEventListener('messageerror', lost)
  }
  const worker = port
  const startup = new Promise<never>((_, reject) => {
    worker.onerror = worker.onmessageerror = () => reject(Error('worker'))
  })
  bridge ??= PDFWorker.create({ port: worker, verbosity: 0 })
  const load = getDocument({
    worker: bridge,
    data: new Uint8Array(bytes),
    enableXfa: false,
    useWasm: false,
    verbosity: 0,
  })
  try {
    const doc = await Promise.race([load.promise, startup])
    if (closed) throw Error('closed')
    return { load, doc }
  } catch (e) {
    void load.destroy().catch(() => {})
    throw e
  } finally {
    worker.onerror = worker.onmessageerror = null
  }
}
async function swap(next: PdfKind, event: MouseEvent) {
  const session = connection.value
  if (switching.value || busy.value || !session?.cloud || !alternatives.value.includes(next)) return
  const before = kind.value
  const restoreFocus = event.detail === 0
  pendingKind.value = next
  const controller = (switching.value = new AbortController())
  readerIssue.value = ''
  let pending: PDFDocumentLoadingTask | undefined
  try {
    const { file } = await getPDF(task, next, controller.signal)
    if (closed || controller.signal.aborted || connection.value !== session) return
    const target = matchingSpot(comparisonSpot(), kind.value, next)
    if (
      opposite &&
      opposite.view.file === file &&
      opposite.view.kind === next &&
      opposite.width === viewport.value?.clientWidth &&
      opposite.zoom === target.zoom &&
      opposite.page === target.page
    ) {
      await draw(target, opposite)
      return
    }
    forget()
    const opened = await prepare(file, controller.signal)
    pending = opened.load
    if (closed || controller.signal.aborted || connection.value !== session) return
    checkPages(opened.doc, next)
    const copy = { ...view.value, file, kind: next, name: outputName(task, undefined, next) }
    await draw(matchingSpot(comparisonSpot(), kind.value, next), { ...opened, view: copy })
  } catch (e) {
    forget()
    if (!closed && !controller.signal.aborted)
      readerIssue.value =
        e instanceof Error && e.message === 'PDF_RENDER_FAILED'
          ? t(
              '另一版暂时无法显示，仍在阅读当前版本。',
              'Could not display the other PDF. The current one is still open.',
            )
          : (e instanceof Error && serviceMessage(e.message)) || serviceIssue(e)
  } finally {
    if (pending && pending !== current?.load) void pending.destroy().catch(() => {})
    switching.value = undefined
    pendingKind.value = undefined
    if (restoreFocus && !closed) {
      await nextTick()
      // The previous switch is replaced when the new rendering is ready.
      // Let a keyboard reader compare again without tabbing from the top.
      if (document.activeElement === document.body || document.activeElement === dialog.value)
        dialog.value
          ?.querySelector<HTMLButtonElement>(
            '[data-switch="' + (kind.value === next ? before : next) + '"]',
          )
          ?.focus({ preventScroll: true })
    }
  }
}
async function load(restarted = false): Promise<void> {
  busy.value = true
  error.value = false
  try {
    current = await prepare(view.value.file)
    if (closed) {
      release()
      return
    }
    checkPages(current.doc, kind.value)
    pages.value = current.doc.numPages
    page.value = retrySpot?.page ?? (start <= pages.value ? start : 1)
    let width = viewport.value!.clientWidth
    resize = new ResizeObserver(() => {
      if (viewport.value && width !== viewport.value.clientWidth) {
        const spot = { ...(pendingSpot ?? lastAnchor ?? currentView()) }
        width = viewport.value.clientWidth
        if (!small.value && handheld.matches && spot.zoom === 1) spot.zoom = reading
        if (!handheld.matches && spot.zoom === reading) spot.zoom = 1
        small.value = handheld.matches
        if (!small.value) beforeDetail = undefined
        void draw(spot)
      }
    })
    resize.observe(viewport.value!)
    await draw(
      retrySpot ?? { x: center(), y: 0, ...view.value.point, page: page.value, zoom: zoom.value },
    )
  } catch (e) {
    release()
    if (!closed) {
      if (!restarted && e instanceof Error && e.message === 'worker' && navigator.onLine)
        return load(true)
      error.value = true
      busy.value = false
    }
  }
}
async function retry() {
  dialog.value?.focus({ preventScroll: true })
  if (current) return draw(retrySpot ?? currentView())
  if (!closed && !busy.value) await load()
}
let scrollTimer: ReturnType<typeof setTimeout> | undefined,
  dirty = false
function bookmark({ x, y }: Point) {
  if (y > 0) return { x: Math.round(x * 10000) / 10000, y: Math.round(y * 10000) / 10000 }
  if (spread.value && x < 0.5) return { x: 0.25, y: 0 }
}
function remember() {
  clearTimeout(scrollTimer)
  if (!dirty || !layout || !view.value.card || !previous || closed) return
  dirty = false
  // Originals sync by page. Scrolling within one needs no additional write.
  if (kind.value === 'original') return
  const { x, y } = lastAnchor ?? currentView()
  // Keep the original point when the entire page fits on a larger display.
  // Quantize tiny subpixel differences between rendering engines.
  const v = viewport.value!
  recordPage(task, kind.value, previous, bookmark({ x, y: atPlacement(v) || v.scrollTop > 1 ? y : 0 }))
}
function scrolled() {
  const v = viewport.value
  if (!v || v.clientWidth !== renderedWidth || !previous || busy.value || error.value || closed) return
  if (atPlacement(v)) return
  placed = undefined
  readerIssue.value = ''
  lastAnchor =
    v.scrollTop > 1 ? currentView() : { page: page.value, zoom: zoom.value, x: center(), y: 0 }
  if (!view.value.card || (v.scrollHeight <= v.clientHeight && v.scrollWidth <= v.clientWidth)) return
  dirty = true
  clearTimeout(scrollTimer)
  scrollTimer = setTimeout(remember, 650)
}
function onVisibility() {
  if (document.hidden) remember()
}
onMounted(() => {
  window.addEventListener('pagehide', remember)
  document.addEventListener('visibilitychange', onVisibility)
  dialog.value?.showModal()
  void load()
})
onBeforeUnmount(() => {
  remember()
  CSS.highlights?.delete('paper-quote')
  window.removeEventListener('pagehide', remember)
  document.removeEventListener('visibilitychange', onVisibility)
  closed = true
  switching.value?.abort()
  navigation++
  resize?.disconnect()
  painting?.abort()
  release()
  const canvas = surface.value?.querySelector('canvas')
  if (canvas) canvas.width = canvas.height = 0
  URL.revokeObjectURL(url.value)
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
          <button
            class="icon"
            :aria-label="t(kind === 'original' ? '关闭原文' : '关闭译稿', 'Close PDF')"
            @click="close"
          >
            <X />
          </button>
          <div v-if="small" class="pdf-crop" role="group" :aria-label="t('阅读区域', 'View area')">
            <button :aria-pressed="zoom === 1" @click="magnify('full')">{{ t('整页', 'Full') }}</button>
            <button v-if="!spread" :aria-pressed="zoom === reading" @click="focusSide('right')">
              {{ t('阅读', 'Read') }}
            </button>
            <template v-else>
              <button :aria-pressed="zoom === reading && side === 'left'" @click="focusSide('left')">
                {{ t('原文', 'Source') }}
              </button>
              <button :aria-pressed="zoom === reading && side === 'right'" @click="focusSide('right')">
                {{ t('译文', 'Target') }}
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
            <button
              v-if="pages"
              class="link pdf-outline"
              :disabled="busy || !!switching || error"
              type="button"
              aria-haspopup="dialog"
              :aria-label="t('文档目录', 'Document outline')"
              @click="openIndex"
            >
              <List />
              {{ t('目录', 'Outline') }}
            </button>
            <button
              class="link change-copy"
              v-for="alternate in alternatives"
              :key="alternate"
              :data-switch="alternate"
              :aria-label="switchName(alternate)"
              :title="switchName(alternate)"
              :disabled="!!switching || !pages || busy || error"
              @click="swap(alternate, $event)"
            >
              <LoaderCircle v-if="pendingKind === alternate" class="activity-indicator" />
              <ArrowLeftRight v-else-if="alternatives.length === 1" />
              {{
                alternate === 'original'
                  ? t('原文版', 'Original')
                  : alternate === 'monolingual'
                    ? t('译文版', 'Translation')
                    : t('双语版', 'Bilingual')
              }}
            </button>
            <button
              class="link quality-open"
              v-if="kind !== 'original' && task.quality?.reasons.length && pages"
              aria-haspopup="dialog"
              :title="t('译稿核对', 'Translation review')"
              :aria-label="t('译稿核对', 'Translation review')"
              :aria-description="
                reviewHere === 'note'
                  ? t('本页有阅读提示', 'This page has reading notes')
                  : reviewHere
                    ? t('本页有核对提示', 'This page has items to check')
                    : undefined
              "
              :class="{ here: reviewHere === 'check' }"
              @click="reviewing = true"
            >
              <ListChecks />
              {{ t('核对', 'Review') }}
            </button>
            <span v-if="kind === 'original'" :class="{ outside: boundary }">{{ contextLabel }}</span>
            <span v-else :title="editionRange(task) + ' · ' + modelLabel(task)">
              {{ contextLabel }}
              <template v-if="!small">· {{ modelLabel(task) }}</template>
              <template v-else-if="task.profile_version && editions.length > 1">
                ·
                <bdi>{{ t('配置 v', 'Profile v') + task.profile_version }}</bdi>
              </template>
              <template v-if="selectedTime">
                ·
                <time :datetime="task.created_at">{{ selectedTime }}</time>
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
          <button
            class="icon"
            :aria-label="t('下载 PDF', 'Download PDF')"
            @click="download(view.file, view.name)"
          >
            <Download />
          </button>
        </header>
        <PdfFind
          v-if="finding && current"
          ref="searchBox"
          :doc="current.doc"
          :first-page="firstPage"
          :page="page"
          :layer="visibleText"
          @close="toggleSearch"
          @goto="findPage"
          @reveal="reveal"
        />
      </div>
      <div
        class="pdf-viewport"
        :data-reading-side="zoom === reading && spread ? side : undefined"
        ref="viewport"
        tabindex="0"
        role="region"
        :aria-label="t('PDF 正文', 'Document pages')"
        :aria-busy="busy"
        @scroll.passive="scrolled"
        @touchstart.passive="touchStart"
        @touchmove="touchMove"
        @touchend="finishTouch"
        @touchcancel="finishTouch"
      >
        <div ref="surface" class="pdf-surface" @dblclick="doubleClick"></div>
        <p v-if="navigationError" class="pdf-wait" role="alert">
          {{ t('文档中找不到这个引用目标。', 'Reference destination not found.') }}
        </p>
        <p v-if="error" class="pdf-failure" role="alert">
          <button type="button" class="link" @click="retry">{{ t('重新加载', 'Retry') }}</button>
          {{
            t(
              '本页无法显示。可下载已校验的 PDF 继续阅读。',
              'This page could not be displayed. Download the verified PDF to keep reading.',
            )
          }}
        </p>
      </div>
      <small v-if="readerIssue" role="alert" class="pdf-wait">{{ readerIssue }}</small>
      <small class="pdf-wait" role="status" v-if="busy">{{ t('正在显示页面…', 'Rendering…') }}</small>
      <footer>
        <button
          class="icon"
          :disabled="!pages || page <= 1 || busy"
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
            :max="pages || undefined"
            :disabled="!pages"
            :value="page"
            inputmode="numeric"
            @change="enter"
            @keydown.enter.prevent="($event.target as HTMLInputElement).blur()"
          />
          / {{ pages || '…' }}
        </label>
        <button
          class="icon"
          :disabled="page >= pages || busy"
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
          :first-page="firstPage"
          :pages="pages"
          :locate="locate"
          @open="openQuote"
        />
        <button
          class="icon grow"
          :disabled="zoom === 1"
          :aria-label="t('缩小', 'Zoom out')"
          @click="magnify('out')"
        >
          <Minus />
        </button>
        <button class="icon" :aria-label="t('适应宽度', 'Fit width')" @click="magnify('full')">
          <Maximize2 />
        </button>
        <button
          class="icon"
          :disabled="!pages || zoom >= scales(spread).at(-1)!"
          :aria-label="t('放大', 'Zoom in')"
          @click="magnify('in')"
        >
          <Plus />
        </button>
      </footer>
    </dialog>
  </Teleport>
  <PdfIndex
    v-if="indexDocument"
    :doc="indexDocument"
    :first-page="firstPage"
    :side="spread ? side : undefined"
    :page="page"
    @close="indexDocument = undefined"
    @select="chooseEntry"
  />
  <Modal
    v-if="reviewing && kind !== 'original'"
    :title="t('译稿核对', 'Translation review')"
    @close="reviewing = false"
  >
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
        v-slot="{ page: target, label, source: sourceNumber }"
      >
        <button
          type="button"
          :aria-label="label"
          :title="label"
          class="review-jump"
          :aria-current="target === page ? 'page' : undefined"
          @click="checkPage(target)"
        >
          {{ sourceNumber }}
        </button>
      </QualityReview>
    </div>
  </Modal>
</template>
<style src="./pdf-reader.css"></style>

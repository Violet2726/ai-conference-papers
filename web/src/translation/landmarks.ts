import type { PDFDocumentProxy, PDFPageProxy } from 'pdfjs-dist'
import { Core } from '../../../paperdata/reader/core.ts'
import { loadModule } from '../ui/assets.ts'
import type { Point } from './page-layout.ts'
import { outline } from './navigation.ts'
import { prepareExcerpts, type EquationWindow } from './pdf-page.ts'

export type Landmark = {
  kind: 'section' | 'figure' | 'table' | 'algorithm' | 'equation'
  title: string
  level: number
  point: Point
  window?: EquationWindow
  page: number
  placement: 'upper' | 'middle' | 'lower'
}

export type Side = 'left' | 'right' | undefined
type Scan = { entries: Landmark[]; truncated: boolean; restricted: boolean }

// Retain only completed indexes while their PDF is open. Never send
// private text runs to catalog storage, analytics or the network.
const byDocument = new WeakMap<PDFDocumentProxy, Map<Side, Scan>>()
const embedded = new WeakMap<PDFDocumentProxy, Awaited<ReturnType<typeof outline>>>()

export async function publishedSections(doc: PDFDocumentProxy) {
  const cached = embedded.get(doc)
  if (cached) return cached
  const rows = await outline(doc).catch(() => ({ entries: [], truncated: true }))
  embedded.set(doc, rows)
  return rows
}

export async function printedLines(sheet: PDFPageProxy, signal: AbortSignal) {
  const { Util } = await loadModule(() => import('pdfjs-dist'))
  const viewport = sheet.getViewport({ scale: 1 })
  const { items, styles } = await sheet.getTextContent()
  signal.throwIfAborted()
  const runs = []
  let truncated = false
  for (const item of items) {
    if (!('str' in item) || !item.str.trim()) continue
    if (runs.length === 2048) {
      truncated = true
      break
    }
    if (item.str.length > 512 || item.fontName.length > 128) {
      truncated = true
      continue
    }
    const m = Util.transform(viewport.transform, item.transform)
    const size = Math.hypot(m[2]!, m[3]!)
    if (!(m[0]! > 0 && Math.abs(m[1]!) < size * 0.05)) continue
    const style = styles[item.fontName]
    const x = m[4]! / viewport.width
    const y = (m[5]! - size * (style?.ascent || 0.8)) / viewport.height
    const width = (item.width * viewport.scale) / viewport.width
    if (![x, y, width, size].every(Number.isFinite)) continue
    runs.push({
      text: item.str,
      font: item.fontName,
      bold: /bold|cmbx/i.test(style?.fontFamily ?? ''),
      size,
      x,
      y,
      width,
    })
  }
  return { runs, truncated, page_height: viewport.height }
}

export async function scanPages(
  doc: PDFDocumentProxy,
  side: Side,
  displayedPage: number,
  signal: AbortSignal,
  progress: (page: number) => void,
): Promise<Scan> {
  const indexes = byDocument.get(doc) ?? new Map<Side, Scan>()
  const cached = indexes.get(side)
  signal.throwIfAborted()
  if (cached) return cached
  const { PermissionFlag } = await loadModule(() => import('pdfjs-dist'))
  const permissions = await doc.getPermissions()
  if (permissions && !permissions.has(PermissionFlag.COPY))
    return { entries: [], truncated: false, restricted: true }

  // No snapshot or search backend is needed. One stateless instance
  // consumes a single page at a time, including on a bilingual spread.
  const core = await Core.open()
  const entries: Landmark[] = []
  let truncated = false
  for (let page = 1; page <= doc.numPages; page++) {
    signal.throwIfAborted()
    const sheet = await doc.getPage(page)
    try {
      const data = await printedLines(sheet, signal)
      truncated ||= data.truncated
      if (data.runs.length) {
        const result = await core.request<Landmark[]>(
          { op: 'landmarks', page, side, page_height: data.page_height },
          signal,
          data.runs,
        )
        const room = 2048 - entries.length
        entries.push(...result.slice(0, room))
        if (entries.length === 2048) {
          truncated ||= result.length > room || page < doc.numPages
          break
        }
      }
    } finally {
      if (page !== displayedPage) sheet.cleanup()
    }
    progress(page)
  }
  signal.throwIfAborted()
  const result = { entries, truncated, restricted: false }
  indexes.set(side, result)
  byDocument.set(doc, indexes)
  return result
}
// Scroll a long index without retaining an unbounded collection of bitmap
// previews. Closing or filtering it also cancels any in-flight paint.
export function observeEquations(
  doc: PDFDocumentProxy,
  spread: boolean,
  displayed: number,
  targets: Map<HTMLCanvasElement, Landmark>,
) {
  const controller = new AbortController()
  const { signal } = controller
  const pending = new Set<HTMLCanvasElement>()
  let active = false
  let core: Core | undefined
  async function drain() {
    if (active) return
    active = true
    try {
      while (pending.size && !signal.aborted) {
        const first = pending.values().next().value!
        const page = targets.get(first)!.page
        let sheet: PDFPageProxy | undefined
        let preview: Awaited<ReturnType<typeof prepareExcerpts>> | undefined
        try {
          core ??= await Core.open()
          signal.throwIfAborted()
          sheet = await doc.getPage(page)
          signal.throwIfAborted()
          preview = await prepareExcerpts(sheet, spread, signal)
        } catch {
          // Number and destination remain usable without a preview.
        } finally {
          for (const canvas of pending) {
            const mark = targets.get(canvas)!
            if (mark.page !== page) continue
            pending.delete(canvas)
            if (signal.aborted) break
            try {
              if (core && preview && mark.window && preview.paint(canvas, mark.window, core)) continue
            } catch {
              // An unreadable window must not block other equations on the page.
            }
            canvas.width = canvas.height = 0
            canvas.hidden = true
          }
          preview?.clear()
          if (page !== displayed) sheet?.cleanup()
        }
      }
    } finally {
      active = false
    }
  }
  const observer = new IntersectionObserver(
    (events) => {
      for (const event of events) {
        const canvas = event.target as HTMLCanvasElement
        if (event.isIntersecting) pending.add(canvas)
        else {
          pending.delete(canvas)
          canvas.width = canvas.height = 0
        }
      }
      void drain()
    },
    { root: targets.keys().next().value?.closest('.dialog-inner') ?? null, rootMargin: '100px' },
  )
  for (const canvas of targets.keys()) {
    canvas.hidden = false
    observer.observe(canvas)
  }
  return () => {
    observer.disconnect()
    controller.abort()
    pending.clear()
    for (const canvas of targets.keys()) canvas.width = canvas.height = 0
  }
}

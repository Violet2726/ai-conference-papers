import type { PDFDocumentProxy, PDFPageProxy } from 'pdfjs-dist'
import { isObject } from '../data/types.ts'

type Viewport = ReturnType<PDFPageProxy['getViewport']>
export type Destination = string | unknown[]
export type Chapter = { title: string; dest: Destination; depth: number }
function internal(dest: unknown): dest is Destination {
  return (typeof dest === 'string' && !!dest) || (Array.isArray(dest) && dest.length >= 2)
}

// Measure the translated half for columns. When fitting a single column,
// keep the outermost text on either half visible, including short markers
// and footnotes. The page remains pannable at the selected zoom.
export function readingArea(
  content: Awaited<ReturnType<PDFPageProxy['getTextContent']>>,
  viewport: Pick<Viewport, 'width' | 'height' | 'convertToViewportPoint' | 'rotation' | 'userUnit'>,
  spread: boolean,
) {
  if (viewport.rotation % 180 || !(viewport.width > 0)) return { columns: false, scale: 1 }
  const width = viewport.width / (spread ? 2 : 1)
  let left = 0,
    right = 0,
    crossing = 0,
    margin = 0.18
  for (const item of content.items) {
    if (!('str' in item) || item.dir === 'ttb') continue
    const characters = item.str.trim().length
    if (!characters) continue
    const [x, y] = viewport.convertToViewportPoint(item.transform[4], item.transform[5])
    const lineStart = (x - (viewport.width - width)) / width
    const length = (item.width * viewport.userUnit) / width
    const local = spread && x < width ? x / width : lineStart
    if (viewport.rotation === 0 && Number.isFinite(local + length))
      margin = Math.min(margin, local, 1 - local - length)
    else margin = 0
    if (
      characters < 4 ||
      lineStart < 0 ||
      length < 0.07 ||
      y < 0.095 * viewport.height ||
      y > 0.93 * viewport.height
    )
      continue
    const end = lineStart + length
    if (lineStart > 0.03 && lineStart < 0.25 && end < 0.52) left++
    else if (lineStart > 0.49 && lineStart < 0.64 && end < 0.98) right++
    else if (lineStart < 0.476 && end > 0.524) crossing++
  }
  const evidence = Math.min(left, right)
  const columns = evidence >= 6 && crossing * 2 < evidence
  // Use the narrower margin symmetrically to keep horizontal position
  // stable when following a link or switching sides. Leave room for ink.
  const scale = !columns && crossing >= 4 && margin >= 0.06 ? 1 / (1 - 2 * (margin - 0.015)) : 1
  return { columns, scale }
}

export function externalLink(url: unknown) {
  if (typeof url !== 'string' || !/^https?:\/\//i.test(url) || /[\\\s]/.test(url)) return
  try {
    const address = new URL(url)
    if (!address.username && !address.password && address.hostname) return address.href
  } catch {
    /* Ignore invalid addresses. */
  }
}

// Resolve named destinations only when used. A selected-page PDF already
// owns its renumbered page tree, including the translated half of a spread.
export async function resolveDestination(doc: PDFDocumentProxy, dest: Destination, columns = false) {
  const d = typeof dest === 'string' ? await doc.getDestination(dest) : dest
  if (!Array.isArray(d) || !isObject(d[1])) return
  const ref = d[0]
  const index = Number.isInteger(ref)
    ? ref
    : isObject(ref) && Number.isInteger(ref.num) && Number.isInteger(ref.gen)
      ? await doc.getPageIndex(ref as { num: number; gen: number })
      : -1
  if (!Number.isInteger(index) || index < 0 || index >= doc.numPages) return
  const page = index + 1
  let x, y
  switch (d[1].name) {
    case 'XYZ':
      x = d[2]
      y = d[3]
      break
    case 'FitR':
      x = d[2]
      y = d[5]
      break
    case 'FitH':
    case 'FitBH':
      y = d[2]
      break
    case 'FitV':
    case 'FitBV':
      x = d[2]
      break
    case 'Fit':
    case 'FitB':
      return { page }
    default:
      return
  }
  const sheet = await doc.getPage(page)
  const v = sheet.getViewport({ scale: 1 })
  const [tx, ty] = v.convertToViewportPoint(
    Number.isFinite(x) ? x : v.viewBox[0],
    Number.isFinite(y) ? y : v.viewBox[3],
  )
  // PDF destinations can sit in the gutter, just before the first
  // glyph in the right column. Resolve against nearby text only in
  // column view. A numbered equation at the left margin of the gutter
  // still follows its own glyphs.
  let left = tx
  if (columns && Number.isFinite(x) && Number.isFinite(y) && Math.abs(tx / v.width - 0.5) < 0.1) {
    const text = await sheet.getTextContent().catch(() => undefined)
    let nearest = Infinity
    for (const item of text?.items ?? []) {
      if (!('str' in item) || !item.str.trim()) continue
      const [a, b] = v.convertToViewportPoint(item.transform[4], item.transform[5])
      const h = item.height * v.userUnit
      if (h <= 0 || b < ty - h / 3 || b > ty + 3 * h || a < tx - h / 2 || a > tx + 3 * h) continue
      const distance = Math.hypot(a - tx, b - ty)
      if (distance < nearest) {
        left = a
        nearest = distance
      }
    }
  }
  return {
    page,
    x: Number.isFinite(x) ? left / v.width : undefined,
    y: Number.isFinite(y) ? ty / v.height : 0,
  }
}
export async function outline(doc: PDFDocumentProxy) {
  const entries: Chapter[] = []
  const stack = ((await doc.getOutline()) ?? []).map((node) => ({ node, depth: 0 })).reverse()
  while (stack.length) {
    const { node, depth } = stack.pop()!
    if (internal(node.dest) && node.title.trim())
      entries.push({ title: node.title.trim(), dest: node.dest, depth })
    for (let i = node.items.length - 1; i >= 0; i--)
      stack.push({ node: node.items[i], depth: depth + 1 })
  }
  return entries
}

// Only passive link annotations. Never execute PDF actions, create form
// widgets, or resolve relative references against the private storage URL.
export async function linkLayer(
  sheet: PDFPageProxy,
  viewport: Viewport,
  jump: (d: Destination) => void,
  hint: string,
) {
  const layer = document.createElement('div')
  layer.className = 'pdf-links'
  for (const a of await sheet.getAnnotations({ intent: 'display' })) {
    if (
      a.subtype !== 'Link' ||
      a.action ||
      a.actions ||
      a.attachment ||
      a.setOCGState ||
      a.annotationFlags & 35
    )
      continue
    if (!Array.isArray(a.rect) || a.rect.length !== 4 || !a.rect.every(Number.isFinite)) continue
    const [x, y] = viewport.convertToViewportPoint(a.rect[0], a.rect[1])
    const [x2, y2] = viewport.convertToViewportPoint(a.rect[2], a.rect[3])
    const left = Math.max(0, Math.min(x, x2)),
      top = Math.max(0, Math.min(y, y2))
    const width = Math.min(viewport.width, Math.max(x, x2)) - left
    const height = Math.min(viewport.height, Math.max(y, y2)) - top
    if (!(width > 0 && height > 0)) continue
    const url = externalLink(a.url)
    let el: HTMLAnchorElement | HTMLButtonElement
    if (url) {
      el = document.createElement('a')
      el.href = url
      el.target = '_blank'
      el.rel = 'noreferrer noopener'
      el.referrerPolicy = 'no-referrer'
      el.title = url
    } else if (internal(a.dest) && !a.url && !a.unsafeUrl) {
      el = document.createElement('button')
      el.type = 'button'
      el.title = hint
      el.addEventListener('click', () => jump(a.dest))
    } else continue
    el.setAttribute('aria-label', el.title)
    Object.assign(el.style, {
      left: left + 'px',
      top: top + 'px',
      width: width + 'px',
      height: height + 'px',
    })
    layer.append(el)
  }
  return layer
}

import type { PDFDocumentProxy, PDFPageProxy } from 'pdfjs-dist'
import { isObject } from '../../../contracts/catalog.ts'

type Viewport = ReturnType<PDFPageProxy['getViewport']>
export type Destination = string | unknown[]
export type Chapter = { title: string; dest: Destination; depth: number }
function internal(dest: unknown): dest is Destination {
  return (typeof dest === 'string' && !!dest) || (Array.isArray(dest) && dest.length >= 2)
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
export async function resolveDestination(
  doc: PDFDocumentProxy,
  dest: Destination,
  columns = false,
  spread = false,
) {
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
  if (
    columns &&
    Number.isFinite(x) &&
    Number.isFinite(y) &&
    Math.abs((((tx / v.width) * (spread ? 2 : 1)) % 1) - 0.5) < 0.1
  ) {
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
  const nodes = (await doc.getOutline()) ?? []
  let truncated = nodes.length > 2048
  const stack = nodes
    .slice(0, 2048)
    .map((node) => ({ node, depth: 0 }))
    .reverse()
  let remaining = 2048
  while (stack.length && remaining-- > 0 && entries.length < 1024) {
    const { node, depth } = stack.pop()!
    if (internal(node.dest) && node.title.trim())
      entries.push({ title: node.title.trim().slice(0, 512), dest: node.dest, depth })
    if (depth >= 11) {
      truncated ||= node.items.length > 0
      continue
    }
    truncated ||= node.items.length > remaining
    for (let i = Math.min(remaining, node.items.length) - 1; i >= 0; i--)
      stack.push({ node: node.items[i], depth: depth + 1 })
  }
  return { entries, truncated: truncated || stack.length > 0 }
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

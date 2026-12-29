import type { PDFPageProxy, TextLayer } from 'pdfjs-dist'
import { pageLayout, regions, type PageLayout, type Point } from './page-layout.ts'

import { glyphs, reflow, divide } from './page-lines.ts'
type List = Awaited<ReturnType<PDFPageProxy['getOperatorList']>>
type Content = Awaited<ReturnType<PDFPageProxy['getTextContent']>>
type Viewport = ReturnType<PDFPageProxy['getViewport']>
async function measure(
  sheet: PDFPageProxy,
  list: List | undefined,
  canvas: HTMLCanvasElement,
  viewport: Viewport,
  content: Content | undefined,
  spread: boolean,
) {
  const sample = document.createElement('canvas')
  const count = spread ? 2 : 1
  const part = viewport.width / count
  sample.width = 432
  sample.height = Math.max(1, Math.min(960, Math.round((sample.width * viewport.height) / part)))
  const ctx = sample.getContext('2d', { willReadFrequently: true })!
  ctx.imageSmoothingQuality = 'high'
  const text = (content?.items ?? []).flatMap((i) => {
    if (!('str' in i) || !i.str.trim() || i.dir === 'ttb') return []
    const [x, y] = viewport.convertToViewportPoint(i.transform[4], i.transform[5])
    return [
      {
        x: x / part,
        y: y / viewport.height,
        width: (i.width * viewport.userUnit) / part,
        height: (i.height * viewport.userUnit) / viewport.height,
        n: i.str.trim().length,
        item: i,
      },
    ]
  })
  const w = canvas.width / count
  const halves = Array.from({ length: count }, (_, side) => {
    ctx.drawImage(canvas, side * w, 0, w, canvas.height, 0, 0, sample.width, sample.height)
    const items = text
      .filter((i) => Math.floor(i.x + i.width / 2) === side)
      .map((i) => ({ ...i, x: i.x - side }))
    return regions(ctx.getImageData(0, 0, sample.width, sample.height), items)
  })
  const candidates = halves.map(
    (areas, side) =>
      areas.length === 1 &&
      text.filter(
        (i) =>
          Math.floor(i.x + i.width / 2) === side && i.width > 0.46 && i.item.dir === 'ltr' && i.n >= 19,
      ).length >= 4,
  )
  if (!list || !content || !candidates.some(Boolean)) return { halves, content }
  try {
    const [{ OPS }, annotations] = await Promise.all([
      import('pdfjs-dist'),
      sheet.getAnnotations({ intent: 'display' }),
    ])
    const marks = glyphs(list, OPS)
    const breaks: Parameters<typeof divide>[1] = new Map()
    const arranged = halves.slice()
    sample.width = Math.min(1440, Math.floor(w))
    sample.height = Math.min(2100, Math.round((sample.width * viewport.height) / part))
    const links = annotations
      .filter((a) => a.subtype === 'Link' && Array.isArray(a.rect))
      .map((a) => {
        const [x, y] = viewport.convertToViewportPoint(a.rect[0], a.rect[1])
        const [r, b] = viewport.convertToViewportPoint(a.rect[2], a.rect[3])
        return {
          x: Math.min(x, r) / part,
          r: Math.max(x, r) / part,
          y: Math.min(y, b) / viewport.height,
          b: Math.max(y, b) / viewport.height,
        }
      })
    for (const [side, eligible] of candidates.entries()) {
      if (!eligible) continue
      const runs = text
        .filter(
          (i) =>
            Math.floor(i.x + i.width / 2) === side && i.item.dir === 'ltr' && i.item.transform[1] === 0,
        )
        .map((i) => ({ x: i.x - side, y: i.y, r: i.x + i.width - side, em: i.height, item: i.item }))
      const hitboxes = links.map((a) => ({ ...a, x: a.x - side, r: a.r - side }))
      ctx.drawImage(canvas, side * w, 0, w, canvas.height, 0, 0, sample.width, sample.height)
      const result = reflow(
        ctx.getImageData(0, 0, sample.width, sample.height),
        halves[side]![0]!,
        runs,
        marks,
        hitboxes,
        sheet.pageNumber === 1,
      )
      if (!result) continue
      arranged[side] = result.areas
      for (const d of result.divs) {
        const x = viewport.convertToViewportPoint(d.item.transform[4], d.item.transform[5])[0]
        breaks.set(d.item, { at: d.offset, width: ((d.x + side) * part - x) / viewport.userUnit })
      }
    }
    return { halves: arranged, content: divide(content, breaks) }
  } catch {
    // Unavailable glyph evidence keeps the fitted PDF page intact.
    return { halves, content }
  } finally {
    sample.width = sample.height = 0
  }
}

function allocate(width: number, height: number, limit: number) {
  const ratio = Math.min(
    devicePixelRatio || 1,
    2,
    4096 / Math.max(width, height),
    Math.sqrt(limit / (width * height)),
  )
  const canvas = document.createElement('canvas')
  canvas.width = Math.ceil(width * ratio)
  canvas.height = Math.ceil(height * ratio)
  canvas.style.width = width + 'px'
  canvas.style.height = height + 'px'
  return { canvas, ratio }
}

function compose(original: HTMLCanvasElement, layout: PageLayout) {
  const { canvas, ratio } = allocate(layout.width, layout.height, 6e6)
  const ctx = canvas.getContext('2d')!
  ctx.fillStyle = 'white'
  ctx.fillRect(0, 0, canvas.width, canvas.height)
  ctx.scale(ratio, ratio)
  ctx.imageSmoothingQuality = 'high'
  for (const t of layout.tiles) {
    ctx.drawImage(
      original,
      t.x * original.width,
      t.y * original.height,
      (t.r - t.x) * original.width,
      (t.b - t.y) * original.height,
      t.left,
      t.top,
      t.width,
      t.height,
    )
  }
  return canvas
}

// Project the existing selectable spans and passive annotations once. Keep
// PDF.js's element identities and text offsets so search still highlights the
// exact glyphs. Positions come from the layer, without per-element reflows.
function project(
  layer: HTMLElement,
  layout: PageLayout,
  area: Viewport,
  links = false,
  centers?: Map<HTMLElement, Point>,
) {
  const buckets = layout.tiles.map(() => document.createDocumentFragment())
  let bucket = buckets[0]!
  for (const child of [...layer.children]) {
    if (!(child instanceof HTMLElement)) continue
    const s = child.style
    if (s.left) {
      const x = parseFloat(s.left) / (links ? area.width : 100)
      const y = parseFloat(s.top) / (links ? area.height : 100)
      const h = links
        ? parseFloat(s.height)
        : parseFloat(s.getPropertyValue('--font-height')) * area.scale * area.userUnit
      const t = layout.tileAt(
        centers?.get(child) ?? {
          x: x + (links ? parseFloat(s.width) / area.width / 2 : 0),
          y: y + ((h || 0) / area.height) * 0.55,
        },
      )
      const scale = t.width / ((t.r - t.x) * area.width)
      s.left = t.left + (x - t.x) * area.width * scale + 'px'
      s.top = t.top + (y - t.y) * area.height * scale + 'px'
      s.transformOrigin = '0 0'
      s.scale = String(scale)
      bucket = buckets[layout.tiles.indexOf(t)]!
    }
    bucket.append(child)
  }
  layer.replaceChildren(...buckets)
}

export async function paintPage(
  sheet: PDFPageProxy,
  width: number,
  scale: number,
  spread: boolean,
  signal: AbortSignal,
) {
  const normal = sheet.getViewport({ scale: 1 })
  const read = scale < 0 && normal.rotation === 0
  const base = Math.min(width, spread ? 1740 : 1010)
  // A wider screen can show both columns at reading size without
  // a second horizontal traversal or a very tall backing canvas.
  const columns = base < 620
  const factor = read ? (spread ? 2 : 1) * (columns ? 2.5 : 1.45) : Math.max(1, scale)
  const area = sheet.getViewport({ scale: (base * factor) / normal.width })
  const { canvas: raw, ratio } = allocate(area.width, area.height, 8e6)
  // Observe the public operator list used for this paint. A second
  // getOperatorList() pass would decode images and fonts twice.
  let printed: List | undefined
  const render = sheet.render({
    canvas: raw,
    viewport: area,
    transform: [ratio, 0, 0, ratio, 0, 0],
    operationsFilter:
      read && columns
        ? (_index, list) => {
            printed = list
            return true
          }
        : undefined,
  })
  const cancel = () => render.cancel()
  signal.addEventListener('abort', cancel, { once: true })
  let content: Content | undefined
  let canvas = raw
  let layout = pageLayout(area.width, area.height / area.width)
  try {
    const result = await Promise.all([
      render.promise,
      read ? sheet.getTextContent({ disableNormalization: true }).catch(() => undefined) : undefined,
    ])
    signal.throwIfAborted()
    content = result[1]
    if (read) {
      const measured = await measure(sheet, printed, raw, normal, columns ? content : undefined, spread)
      signal.throwIfAborted()
      if (measured.content) content = measured.content
      const { halves } = measured
      layout = pageLayout(base * halves.length, area.height / area.width, halves)
      canvas = compose(raw, layout)
      raw.width = raw.height = 0
    }
  } catch (e) {
    raw.width = raw.height = 0
    throw e
  } finally {
    printed = undefined
    signal.removeEventListener('abort', cancel)
  }
  const text = document.createElement('div')
  text.className = 'pdf-selection'
  text.style.setProperty('--total-scale-factor', String(area.scale * area.userUnit))
  const mapped = canvas !== raw
  const placeLinks = (links: HTMLElement) => {
    if (mapped) project(links, layout, area, true)
    return links
  }
  async function select(): Promise<TextLayer | undefined> {
    const { TextLayer } = await import('pdfjs-dist')
    if (signal.aborted) return
    const layer = new TextLayer({
      textContentSource: content ?? sheet.streamTextContent({ disableNormalization: true }),
      container: text,
      viewport: area,
    })
    const stop = () => layer.cancel()
    signal.addEventListener('abort', stop, { once: true })
    try {
      await layer.render()
      if (signal.aborted) return
      if (mapped) {
        // CSS rounds the span origin and a wrap can land within half a
        // pixel of it. Assign by the middle of the actual glyph run so
        // the second half never highlights beyond the preceding line.
        const centers = new Map<HTMLElement, Point>()
        if (content) {
          let index = 0
          for (const item of content.items) {
            if (!('str' in item)) continue
            const div = layer.textDivs[index++]
            if (!div || !item.str || item.dir !== 'ltr' || item.transform[1] !== 0) continue
            const [a, b] = normal.convertToViewportPoint(item.transform[4], item.transform[5])
            centers.set(div, {
              x: (a + (item.width * normal.userUnit) / 2) / normal.width,
              y: (b - item.height * normal.userUnit * 0.36) / normal.height,
            })
          }
        }
        project(text, layout, area, false, centers)
      }
      return layer
    } finally {
      signal.removeEventListener('abort', stop)
    }
  }
  return { canvas, layout, text, area, placeLinks, select }
}

import type { Region } from './page-layout.ts'
import type { PDFPageProxy } from 'pdfjs-dist'
type PageText = Awaited<ReturnType<PDFPageProxy['getTextContent']>>
type List = Awaited<ReturnType<PDFPageProxy['getOperatorList']>>
type Item = Extract<PageText['items'][number], { str: string }>
type Glyph = { x: number; end: number }
type Run = { x: number; y: number; r: number; em: number; item: Item }
type Divider = { x: number; offset: number; item: Item }
type Box = Region
type Ops = Pick<typeof import('pdfjs-dist').OPS, 'setTextMatrix' | 'moveText' | 'setFont' | 'showText'>
// PDF.js splits text by style, not necessarily by physical glyph. Use
// printed advances only where they reproduce an entire, unique text
// run. Width, position and blank ink at the cut are independent checks.
export function glyphs(list: List, ops: Ops) {
  let text = '',
    x = 0,
    size = 1,
    scale = 1
  const marks: Glyph[] = []
  for (let i = 0; i < list.fnArray.length; i++) {
    const kind = list.fnArray[i],
      a = list.argsArray[i]
    if (kind === ops.setTextMatrix) {
      scale = a[0]?.[0]
      x = a[0]?.[4]
    } else if (kind === ops.moveText) x = 0
    else if (kind === ops.setFont) size = a[1]
    else if (kind === ops.showText)
      for (const g of a[0]) {
        if (typeof g === 'number') {
          x -= (g * size * scale) / 1000
          continue
        }
        const end = x + (g.width * size * scale) / 1000
        if (typeof g.unicode === 'string' && g.unicode.trim()) {
          for (let n = 0; n < g.unicode.length; n++) marks.push({ x, end })
          text += g.unicode
        }
        x = end
      }
  }
  return function* breaks(t: Run) {
    const s = t.item.str
    const key = s.replace(/\s/g, '')
    const i = text.indexOf(key)
    if (!key || i < 0 || text.indexOf(key, i + 1) >= 0) return
    const base = marks[i]!.x
    const w = marks[i + key.length - 1]!.end - base
    if (!Number.isFinite(w) || w <= 0 || Math.abs(w - t.item.width) > 0.2) return
    let j = i
    for (let k = 0; k < s.length; k++) {
      if (!s[k]!.trim()) continue
      const pos = marks[j++]!.x
      if (k < 1 || pos <= base || pos >= base + w) continue
      if (!/[\s\p{Script=Han}]/u.test(s[k - 1]! + s[k]!)) continue
      if (/^[，。！？；：、（）—·,.!?;:%)）\]》」”]/.test(s[k]!) || /[（(《「“]$/.test(s[k - 1]!))
        continue
      yield { item: t.item, offset: k, x: t.x + ((pos - base) * (t.r - t.x)) / w }
    }
  }
}

export function reflow(
  img: ImageData,
  whole: Box,
  runs: Run[],
  cuts: ReturnType<typeof glyphs>,
  links: Box[],
  front = false,
) {
  const { data, width: w, height: h } = img
  const fit = 0.345
  const rows: {
    start: number
    end: number
    l: number
    r: number
    busy: Uint8Array
    row: Run[]
    body: boolean
  }[] = []
  for (let y = 0; y < h; y++) {
    const top = y
    const busy = new Uint8Array(w)
    let a = w,
      b = 0
    while (y < h) {
      let any = false
      for (let x = 0; x < w; x++) {
        const i = (y * w + x) * 4
        if (data[i]! < 247 || data[i + 1]! < 247 || data[i + 2]! < 247) {
          busy[x] = 1
          any = true
          a = Math.min(a, x)
          b = Math.max(b, x + 1)
        }
      }
      if (!any) break
      y++
    }
    if (y === top) continue
    const start = top / h,
      end = y / h
    const row = runs.filter((r) => r.y - r.em * 0.36 > start && r.y - r.em * 0.36 < end)
    const l = a / w,
      r = b / w
    const body =
      start > 0.07 &&
      end < 0.94 &&
      l >= 0.06 &&
      l < 0.26 &&
      r < 0.94 &&
      end - start < 0.018 &&
      end - start > 0.005 &&
      row.some((t) => t.em >= 0.0088 && t.em <= 0.018 && /\p{Script=Han}|[a-z]{3}/u.test(t.item.str))
    rows.push({ start, end, l, r, busy, row, body })
  }
  // Consecutive numbered lines belong to a code block, not a paragraph.
  const leaders = rows.filter((s) => /^\d+[.:：]$/.test(s.row[0]?.item.str.trim() || ''))
  for (const [i, entry] of leaders.entries()) {
    const end = leaders[i + 2]
    if (end && end.start - entry.start < 0.085 && Math.abs(end.l - entry.l) < 0.015) {
      for (const s of rows) if (s.start >= entry.start && s.end <= end.end) s.body = false
    }
  }
  const out: Region[] = [],
    divs: Divider[] = []
  const full = (start: number, end: number) => {
    if (end > start) out.push({ ...whole, y: start, b: end })
  }
  let pending = 0,
    previous = 0,
    wrapped = 0
  // On the first page leave the title and byline together. Only a
  // sustained block of text supplies an independent reading margin.
  const rail = rows
    .filter((s) => s.body && s.row.some((t) => t.r - t.x > 0.45))
    .map((s) => s.l)
    .sort((a, b) => a - b)
  const margin = rail[Math.floor(rail.length / 2)] ?? 0
  const first = front
    ? rows.findIndex(
        (s, i) =>
          s.body &&
          s.row.some((t) => t.r - t.x > 0.37) &&
          rows[i + 1]?.body &&
          rows[i + 1]!.row.some((t) => t.r - t.x > 0.37),
      )
    : 0
  if (front && first < 0) return
  for (const [i, s] of rows.entries()) {
    const { start, end, l, r, busy, row } = s
    const prev = rows[i - 1],
      next = rows[i + 1]
    if (!s.body || i < first) continue
    const strong = (part: typeof s | undefined) => part?.body && part.row.some((t) => t.r - t.x > 0.305)
    if (
      Math.abs(l - margin) > 0.02 &&
      !strong(s) &&
      !((strong(prev) && start - prev!.end < 0.018) || (strong(next) && next!.start - end < 0.015))
    )
      continue
    // Reject non-text ink and inter-cell gaps.
    const items = row.sort((a, b) => a.x - b.x)
    if (
      items[0]!.x > l + 0.012 ||
      items.at(-1)!.r < r - 0.012 ||
      items.some((item, k) => k && item.x - items[k - 1]!.r > 0.034)
    )
      continue
    let cut = 0,
      score = Infinity,
      split: Divider | undefined
    if (r - l > fit) {
      const consider = (x: number, d?: Divider) => {
        if (x < r - fit - 0.035 || x > l + fit + 0.035 || score <= Math.abs((l + r) / 2 - x)) return
        const mid = Math.round(x * w)
        let k = mid
        if (busy[k] && busy[k - 1]) {
          if (!busy[k + 1]) k++
          else if (!busy[k - 2]) k--
          else return
        }
        if (links.some((t) => t.y < end && start < t.b && t.x < x && x < t.r)) return
        cut = k / w
        score = Math.abs((l + r) / 2 - x)
        split = d
      }
      for (const [j, item] of items.entries()) {
        const n = items[j + 1]
        if (
          n &&
          item.r <= n.x + 0.001 &&
          /\s|\p{Script=Han}/u.test(item.item.str.at(-1)! + n.item.str[0]!)
        )
          consider((n.x + item.r) / 2)
        if (item.r > r - fit - 0.035 && item.x < l + fit + 0.035)
          for (const d of cuts(item)) consider(d.x, d)
      }
      if (!cut) continue
      if (split) divs.push(split)
      wrapped++
    }
    let gap = Math.max(0.019, Math.min(0.06, (start - previous) * 2.8))
    if (pending < i) {
      full(rows[pending]!.start, rows[i - 1]!.end)
      gap = 0.03
    }
    const span = Math.max(fit, cut - l, r - (cut || l))
    out.push({ x: l, r: cut || r, y: start, b: end, fit: span, gap })
    if (cut) out.push({ x: cut, r, y: start, b: end, fit: span, gap: 0.019 })
    previous = end
    pending = i + 1
  }
  if (wrapped < 4 || wrapped < rows.filter((r) => r.body && r.r - r.l > fit).length * 0.78) return
  if (pending < rows.length) full(rows[pending]!.start, rows.at(-1)!.end)
  return { areas: out, divs }
}

// Split the text item, not its glyphs. PDF.js search offsets refer to the
// concatenation of all strings. Every source character occurs exactly once.
export function divide(content: PageText, breaks: Map<Item, { at: number; width: number }>) {
  if (!breaks.size) return content
  const items: PageText['items'] = []
  for (const item of content.items) {
    const cut = 'str' in item && breaks.get(item)
    if (!cut || !('str' in item)) {
      items.push(item)
      continue
    }
    const transform = item.transform.slice()
    transform[4] += cut.width
    items.push({ ...item, str: item.str.slice(0, cut.at), width: cut.width, hasEOL: false })
    items.push({ ...item, str: item.str.slice(cut.at), width: item.width - cut.width, transform })
  }
  return { ...content, items }
}

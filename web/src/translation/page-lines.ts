import { figureNumber, type Region } from './page-layout.ts'
import type { PDFPageProxy } from 'pdfjs-dist'
type PageText = Awaited<ReturnType<PDFPageProxy['getTextContent']>>
type List = Awaited<ReturnType<PDFPageProxy['getOperatorList']>>
type Item = Extract<PageText['items'][number], { str: string }>
type Glyph = { x: number; end: number; em: number; run: number }
type Run = { x: number; y: number; r: number; em: number; item: Item }
type Divider = { x: number; offset: number; item: Item }
type Box = Region
type Ops = Pick<typeof import('pdfjs-dist').OPS, 'setTextMatrix' | 'moveText' | 'setFont' | 'showText'>
// PDF.js splits text by style, not necessarily by physical glyph. Use
// printed advances only where they reproduce a complete text run.
// Identical words can repeat in a table. Accept repeated readings only
// if every width-matched occurrence gives the same glyph positions.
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
          for (let n = 0; n < g.unicode.length; n++) marks.push({ x, end, em: size * scale, run: i })
          text += g.unicode
        }
        x = end
      }
  }
  return function* breaks(t: Run) {
    const s = t.item.str
    const key = s.replace(/\s/g, '')
    if (key.length < 2) return
    let i = -1,
      base = 0,
      w = 0
    for (let at = text.indexOf(key); at >= 0; at = text.indexOf(key, at + 1)) {
      const start = marks[at]!.x
      const width = marks[at + key.length - 1]!.end - start
      if (!Number.isFinite(width) || width <= 0) continue
      if (Math.abs(width - t.item.width) > 0.2) {
        // A PDF form can scale a whole table. For a single showText,
        // its reported text matrix gives an independent scale check.
        // Never stretch the advances to fit the observed width.
        const first = marks[at]!
        const factor = t.item.transform[0]! / first.em
        if (
          marks[at + key.length - 1]!.run !== first.run ||
          !Number.isFinite(factor) ||
          factor <= 0 ||
          Math.abs(width * factor - t.item.width) > 0.2
        )
          continue
      }
      if (i >= 0) {
        for (let j = 1; j < key.length; j++)
          if (Math.abs(marks[at + j]!.x - start - (marks[i + j]!.x - base)) > 0.05) return
      } else {
        i = at
        base = start
        w = width
      }
    }
    if (i < 0) return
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

type Band = {
  start: number
  end: number
  l: number
  r: number
  busy: Uint8Array
  row: Run[]
  body: boolean
  cell?: ReturnType<typeof wrap>
  columns?: Region['columns']
}

const measure = 0.345
const single = measure + 0.035
const prose = (r: Run) => !/^https?:/i.test(r.item.str) && /\p{Script=Han}|[a-z]{3}/u.test(r.item.str)

function pixels({ data, width }: ImageData, threshold = 247) {
  return (x: number, y: number) => {
    const i = 4 * (y * width + x)
    return data[i]! < threshold || data[i + 1]! < threshold || data[i + 2]! < threshold
  }
}

// Only split at white scan lines or at the edge of a long horizontal rule.
// A table's top stroke can touch its first line of type. A rule through a
// glyph is not a safe cut, so require a clear text baseline below it.
function bands(img: ImageData, whole: Box, runs: Run[], from = 0, to = 0): Band[] {
  const { width: w, height: h } = img
  const top = Math.max(0, Math.floor(whole.y * h)),
    bottom = Math.min(h, Math.ceil(whole.b * h))
  const rows: Band[] = []
  const margin = Math.max(0, Math.round(whole.x * w))
  const pixel = pixels(img)
  const ink = to > from ? (x: number, y: number) => (x < from || x >= to) && pixel(x, y) : pixel
  // When rechecking an aligned two-column glossary, antialiasing
  // alone can touch the next rule. Keep the original pixels in
  // the previous band. Only its last, nearly white fringe is optional.
  const stem = to > from ? pixels(img, 240) : ink
  const rule = new Uint8Array(h)
  for (let y = top; y < bottom; y++) {
    let x = w >> 2
    while (x < w - (w >> 2) && ink(x, y)) x++
    if (x < w - (w >> 2)) continue
    // Only the leading edge is separable. Keep a stroke touching
    // the ink above it in the same band, including strikethroughs.
    if (y > top && !rule[y - 1]) {
      let u = margin
      while (u < w && ((u >= from && u < to) || !stem(u, y - 1))) u++
      if (u < w) continue
    }
    rule[y] = 1
  }
  for (let y = top; y < bottom;) {
    const first = y
    const busy = new Uint8Array(w)
    let a = w,
      b = 0
    while (y < bottom && rule[y] === rule[first]) {
      let any = false
      for (let x = margin; x < w; x++)
        if (ink(x, y)) {
          busy[x] = 1
          any = true
          a = Math.min(a, x)
          b = Math.max(b, x + 1)
        }
      if (!any) break
      y++
    }
    if (y === first) {
      y++
      continue
    }
    const start = first / h,
      end = y / h
    const row = runs
      .filter((t) => t.y - t.em * 0.36 > start && t.y - t.em * 0.36 < end)
      .sort((a, b) => a.x - b.x)
    const l = a / w,
      r = b / w
    const body =
      !rule[first] &&
      start > 0.07 &&
      end < 0.94 &&
      l >= 0.06 &&
      l < 0.27 &&
      r < 0.94 &&
      end - start < 0.018 &&
      end - start > 0.005 &&
      row.some((t) => t.em >= 0.0088 && t.em <= 0.018 && prose(t))
    rows.push({ start, end, l, r, busy, row, body })
  }
  return rows
}

// A single vertical rule can connect an entire glossary into one
// bitmap. Treat labels and definitions as reading pairs only when
// each key has its own ruled row and a matching prose baseline.
function glossary(img: ImageData, band: Band, links: Box[], cuts: ReturnType<typeof glyphs>) {
  const { row, start, end } = band
  if (row.length < 8 || end - start < 0.06 || links.some((l) => l.y < end && l.b > start)) return
  const keys = row.filter((t) => t.x < row[0]!.x + 0.012)
  const values = row.slice(keys.length)
  if (
    keys.length < 4 ||
    values.length < keys.length ||
    values.filter((t) => t.r - t.x > 0.21).length < 3 ||
    keys.some((t) => !prose(t) || t.r - t.x > 0.14) ||
    values.some((t) => !prose(t) || t.x - values[0]!.x > 0.012)
  )
    return
  const w = img.width,
    h = img.height
  const gap = keys.reduce((x, t) => Math.max(x, t.r), 0) + 0.003
  const ink = pixels(img)
  // Find a single, continuous hairline in the text-free gutter.
  // Suppress it only during segmentation. No pixels of a word
  // or a horizontal rule should be needed to connect the rows.
  let left = w,
    right = 0
  for (let x = Math.ceil(gap * w); x < Math.floor((values[0]!.x - 0.002) * w); x++) {
    let y = Math.round(start * h) + 1
    while (y < end * h - 1 && ink(x, y)) y++
    if (y >= end * h - 1) {
      left = Math.min(left, x)
      right = x + 1
    }
  }
  if (right <= left || right - left > 0.004 * w) return
  // One antialiased edge pixel may remain where two rules meet.
  // Stay inside the verified gap, clear of the actual letter bounds.
  left = Math.max(Math.ceil(w * gap), left - 1)
  right = Math.min(Math.floor((values[0]!.x - 0.002) * w), right + 1)
  const split = bands(img, { x: band.l, y: start, r: band.r, b: end }, row, left, right)
  let pairs = 0,
    ruled = true
  for (const s of split) {
    if (!s.row.length) {
      if (s.end - s.start > 0.004 || s.r - s.l < 0.46) return
      ruled = true
      continue
    }
    if (!s.body) return
    const key = s.row[0]!.x < gap
    if (key) {
      if (!ruled || s.row.length !== 2) return
      if (Math.abs(s.row[0]!.y - s.row[1]!.y) > Math.max(s.row[0]!.em, s.row[1]!.em) * 0.45) return
      pairs++
      ruled = false
    } else if (ruled || s.row.length !== 1) return
    // Either the full column reads in order or the entire grid stays intact.
    // A single unmeasurable row must not shrink between two large ones.
    if (Math.abs(s.row.at(-1)!.r - s.r) > 0.012) return
    s.cell = wrap(s, key ? 1 : undefined, links, cuts, left / w)
    if (!s.cell) return
  }
  if (pairs === keys.length && split.reduce((n, s) => n + s.row.length, 0) === row.length) return split
}

// Keep a chart or table intact, including its axes. Enlarge its own ink
// bounds instead of fitting the surrounding empty page. Adjacent caption
// lines, bylines and headers retain their relative positions.
function blocks(rows: Band[], links: Box[], front: boolean): Region[] {
  const areas: Region[] = []
  for (let i = 0; i < rows.length;) {
    let j = i
    const heading = (s: Band) =>
      front && s.start < 0.2 && s.row.some((t) => t.em > 0.015 && t.item.str.length >= 5)
    while (
      j + 1 < rows.length &&
      rows[j + 1]!.columns === rows[i]!.columns &&
      (rows[i]!.columns ||
        (rows[j + 1]!.start - rows[j]!.end < 0.022 &&
          (!front || heading(rows[j]!) === heading(rows[j + 1]!))))
    )
      j++
    const group = rows.slice(i, j + 1)
    const y = group[0]!.start,
      b = group.at(-1)!.end
    const anchors = links.filter((t) => y < (t.y + t.b) / 2 && (t.y + t.b) / 2 < b)
    const left = Math.min(...group.map((s) => s.l), ...anchors.map((a) => a.x))
    const right = Math.max(...group.map((s) => s.r), ...anchors.map((a) => a.r))
    const x = Math.max(0, left - 0.004),
      r = Math.min(1, right + 0.004)
    const title = heading(group[0]!)
    const columns = group[0]!.columns
    const fit = Math.max(title ? 0.405 : 0.46, r - x)
    areas.push({
      x,
      r,
      y,
      b,
      fit,
      gap: i === 0 ? 0.032 : 0.046,
      center: true,
      ...(columns ? { columns } : {}),
    })
    i = j + 1
  }
  return areas
}

// A table may contain several long passages side by side. Even a
// perfect cut through blank ink would interleave their sentences.
// Verify repeated left edges under a ruled header and reserve the
// grid as one image. The same evidence guides a double tap.
function reserveTables(rows: Band[]) {
  const rules = rows.flatMap((s, i) =>
    !s.row.length && s.r - s.l > 0.46 && s.end - s.start < 0.004 ? [i] : [],
  )
  for (let i = 0; i + 2 < rules.length; i++) {
    const first = rules[i]!,
      divider = rules[i + 1]!
    if (divider - first > 4 || divider - first < 2 || rows[first]!.columns) continue
    const header = rows[first + 1]!.row
    const edges = header.filter((t, k) => k === 0 || t.x - header[k - 1]!.r > 0.036).map((t) => t.x)
    if (edges.length < 2) continue
    const cols = edges.map((x, j) => ({ x, r: edges[j + 1] ?? rows[first]!.r }))
    for (let n = i + 2; n < rules.length; n++) {
      const a = rules[n - 1]!,
        b = rules[n]!
      const content = rows.slice(a + 1, b).flatMap((s) => s.row)
      const aligned = cols.filter((c) =>
        content.some((t) => Math.abs(t.x - c.x) < 0.01 && t.r - t.x > 0.12 && t.r < c.r + 0.006),
      )
      if (
        aligned.length < 2 ||
        Math.abs(rows[b]!.l - rows[first]!.l) > 0.014 ||
        Math.abs(rows[b]!.r - rows[first]!.r) > 0.014
      )
        break
      for (const s of rows.slice(n === i + 2 ? first : a + 1, b + 1)) {
        s.body = false
        s.columns = cols
      }
    }
  }
}

// When a narrow row heading repeats beside long answers, give it its own
// line. Independent aligned values and additional columns disqualify it.
function labelGutters(rows: Band[]) {
  const found = new Map<Band, number>()
  for (const s of rows) {
    if (!s.body) continue
    const k = s.row.findIndex(
      (t, j) => j > 0 && t.x - s.row[j - 1]!.r > 0.043 && t.x < 0.45 && s.r - t.x > 0.36,
    )
    if (k > 0 && s.row.slice(k).some((t) => t.r - t.x > 0.21 && prose(t))) found.set(s, k)
  }
  const aligned = new Map<Band, number>()
  for (const [s, k] of found)
    for (const [other, m] of found) {
      if (
        s !== other &&
        Math.abs(s.l - other.l) < 0.014 &&
        Math.abs(s.row[k]!.x - other.row[m]!.x) < 0.01
      ) {
        aligned.set(s, k)
        break
      }
    }
  return aligned
}

function wrap(
  s: Band,
  label: number | undefined,
  links: Box[],
  cuts: ReturnType<typeof glyphs>,
  divider = 1,
) {
  const { start: y, end: b, r, busy, row } = s
  const w = busy.length
  const throughLink = (x: number) => links.some((t) => t.y < b && y < t.b && t.x < x && x < t.r)
  let l = s.l
  let items = row
  const areas: Region[] = []
  if (label) {
    const mid = (row[label - 1]!.r + row[label]!.x) / 2
    const k = Math.floor(mid * w)
    if (busy[k] || busy[k - 1] || throughLink(mid)) return
    const next = busy.indexOf(1, k)
    if (next < 0) return
    items = row.slice(label)
    areas.push({ x: l, r: Math.min(mid, divider), y, b, fit: 0.4 })
    l = next / w
  }
  if (
    !items.length ||
    items[0]!.x > l + 0.012 ||
    items.at(-1)!.r < r - 0.012 ||
    items.some((t, k) => k && t.x - items[k - 1]!.r > 0.034)
  )
    return
  // A wide paragraph needs a slightly longer line than a single column.
  // The physical gap and the PDF advance must both support each break.
  let cut = 0,
    score = Infinity,
    split: Divider | undefined
  if (r - l > single) {
    const bound = Math.max(single, (r - l) * 0.64)
    const consider = (x: number, d?: Divider) => {
      if (x < r - bound || x > l + bound || score <= Math.abs((l + r) / 2 - x)) return
      let k = Math.round(x * w)
      if (busy[k] && busy[k - 1]) {
        if (!busy[k + 1]) k++
        else if (!busy[k - 2]) k--
        else return
      }
      if (throughLink(x) || throughLink(k / w)) return
      cut = k / w
      score = Math.abs((l + r) / 2 - x)
      split = d
    }
    for (const [j, item] of items.entries()) {
      const n = items[j + 1]
      if (
        n &&
        item.r <= n.x + 0.001 &&
        /\s|\p{Script=Han}/u.test(item.item.str.at(-1)! + n.item.str[0]!) &&
        !/^[，。！？；：、）】》」”]/.test(n.item.str)
      )
        consider((n.x + item.r) / 2)
      if (prose(item) && item.r > r - bound && item.x < l + bound)
        for (const d of cuts(item)) consider(d.x, d)
    }
    if (!cut) return
  }
  const fit = Math.max(measure, cut - l, r - (cut || l))
  areas.push({ x: l, r: cut || r, y, b, fit, gap: 0.023 })
  if (cut) areas.push({ x: cut, r, y, b, fit, gap: 0.019 })
  return { areas, split, wrapped: !!cut }
}

// A vertical imprint in an otherwise empty margin must not bind
// dozens of prose lines into a single graphic. Require a rotated
// text run and a completely blank gutter before reserving it.
export function sideNote(img: ImageData, runs: Run[], links: Box[], stamp: Box | undefined) {
  if (!stamp || stamp.r > 0.08 || stamp.x < 0 || stamp.x >= stamp.r || stamp.b - stamp.y < 0.18) return
  const { width: w, height: h, data } = img
  let a = w,
    b = 0,
    y = h,
    bot = 0
  for (let q = 0; q < h; q++)
    for (let x = 0; x < Math.ceil((stamp.r + 0.018) * w); x++) {
      const i = (q * w + x) * 4
      if (data[i]! >= 247 && data[i + 1]! >= 247 && data[i + 2]! >= 247) continue
      a = Math.min(a, x)
      b = Math.max(b, x + 1)
      y = Math.min(y, q)
      bot = Math.max(bot, q + 1)
    }
  const end = (b + 1) / w
  if (
    !b ||
    y / h < stamp.y - 0.01 ||
    bot / h > stamp.b + 0.01 ||
    end > stamp.r + 0.007 ||
    a / w < stamp.x - 0.008 ||
    runs.some((t) => t.x < end) ||
    links.some((l) => l.x < end)
  )
    return
  return {
    x: Math.max(a - 1, 0) / w,
    r: end,
    y: Math.max(0, y - 1) / h,
    b: Math.min(h, bot + 1) / h,
    margin: true,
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
  const rows = bands(img, whole, runs).flatMap((band) => glossary(img, band, links, cuts) ?? [band])
  if (!rows.length) return
  reserveTables(rows)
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
  let pending = 0,
    wrapped = 0
  const labels = labelGutters(rows)
  const strong = (s?: Band) => s?.body && s.row.some((t) => t.r - t.x > 0.23 && prose(t))
  const mixed = (s: Band) =>
    s.row.filter(prose).reduce((n, t) => n + (t.item.str.match(/\p{Script=Han}/gu)?.length ?? 0), 0) >=
    10
  const first = front
    ? rows.findIndex(
        (s, i) =>
          (strong(s) &&
            strong(rows[i + 1]) &&
            s.start > 0.1 &&
            Math.abs(s.l - rows[i + 1]!.l) < 0.012) ||
          (s.l < 0.2 && s.body && figureNumber(s.row[0]?.item.str ?? '') !== undefined),
      )
    : 0
  const margins = rows
    .filter(strong)
    .map((r) => r.l)
    .sort((a, b) => a - b)
  const rail = margins[Math.floor(margins.length / 2)] ?? 0
  for (const [i, s] of rows.entries()) {
    if (!s.body || first < 0 || i < first) continue
    const prev = rows[i - 1],
      next = rows[i + 1]
    if (!s.cell && !strong(s) && !mixed(s)) {
      if (s.r - s.l > 0.42) continue
      if (
        Math.abs(s.l - rail) > 0.02 &&
        !(strong(prev) && s.start - prev!.end < 0.018) &&
        !(strong(next) && next!.start - s.end < 0.015)
      )
        continue
    }
    const line = s.cell ?? wrap(s, labels.get(s), links, cuts)
    if (!line) continue
    if (line.split) divs.push(line.split)
    if (line.wrapped) wrapped++
    if (pending < i) out.push(...blocks(rows.slice(pending, i), links, front))
    const gap =
      prev && pending === i ? Math.max(0.019, Math.min(0.06, (s.start - prev.end) * 2.8)) : 0.03
    line.areas[0]!.gap = gap
    out.push(...line.areas)
    pending = i + 1
  }
  if (pending < rows.length) out.push(...blocks(rows.slice(pending), links, front))
  const masthead = front && whole.y < 0.2 && whole.b < 0.45 && out.length > 1
  const wanted = rows.filter((s) => strong(s) && s.r - s.l > single).length
  if (!masthead && (!wrapped || wrapped < wanted * 0.78) && !rows.some((s) => s.columns || s.cell))
    return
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

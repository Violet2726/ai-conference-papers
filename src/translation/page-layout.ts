// Coordinates in PDF space are fractions of the full page (including both
// halves of a spread). Screen space is CSS pixels on the rendered surface.
export type Point = { x: number; y: number }
type Text = Point & { width: number; height: number; n: number }
export type Region = Point & { r: number; b: number; fit?: number; gap?: number }
const full: Region = { x: 0, y: 0, r: 1, b: 1 }

function belowTitle(first: number, last: number, lines: Uint8Array, body: Text[], mid: number) {
  // A centred author line can have whitespace between two names. Keep it
  // with the spanning material above the first sustained pair of columns.
  const h = lines.length
  for (let y = first; y < Math.min(h * 0.35, last); y++) {
    if (lines[y]) continue
    let end = y
    while (end < last && !lines[end]) end++
    if (end - y > h * 0.017 && y > first + 4) {
      const early = body.filter(
        (i) => i.y >= first / h && i.y <= y / h && (i.x < 0.22 || (i.x > mid && i.x < mid + 0.11)),
      )
      if (early.length < 3) return Math.floor((y + end) / 2)
      break
    }
    y = end
  }
  return first
}

// A table may have a very quiet centre. Accept only a continuous gutter
// between substantial text runs, bounded above and below by white rows.
// Use pixels for non-text ink, and PDF.js runs for word and label edges.
export function regions(img: ImageData, text: Text[]): Region[] {
  const { width: w, height: h, data } = img
  let left = w,
    right = 0,
    top = h,
    bottom = 0
  const ink = new Uint8Array(w * h),
    line = new Uint8Array(h)
  for (let y = 0; y < h; y++)
    for (let x = 0; x < w; x++) {
      const i = 4 * (y * w + x)
      if (data[i]! > 248 && data[i + 1]! > 248 && data[i + 2]! > 248) continue
      ink[y * w + x] = line[y] = 1
      left = Math.min(left, x)
      right = Math.max(right, x + 1)
      top = Math.min(top, y)
      bottom = y + 1
    }
  if (bottom <= top) return [full]
  const x = Math.max(0, Math.min(left - 3, w * 0.16)) / w,
    r = Math.min(w, Math.max(right + 3, w * 0.84)) / w
  const body = text.filter((i) => i.width > 0.135 && i.n > 4 && i.y > 0.08 && i.y < 0.94)
  let best = 0,
    a = 0,
    b = 0,
    mid = 0.5
  if (body.length >= 10)
    for (let col = Math.round(0.48 * w); col <= Math.round(0.52 * w); col++) {
      const m = col / w
      const crossed = new Uint8Array(h)
      for (const i of text) {
        if (
          (i.x < m - 0.002 && i.x + i.width > m + 0.002) ||
          ((i.y < 0.09 || i.y > 0.9) && Math.abs(i.x + i.width / 2 - 0.5) < 0.04)
        )
          crossed.fill(
            1,
            Math.max(0, Math.floor((i.y - i.height * 0.8) * h)),
            Math.max(0, Math.ceil(i.y * h)),
          )
      }
      let from = top
      for (let y = top; y <= bottom;) {
        const start = y
        let wide = false
        while (y < bottom && line[y]) {
          const p = y * w + col
          if (ink[p - 1] || ink[p] || ink[p + 1] || crossed[y]) wide = true
          y++
        }
        if (wide || start === bottom) {
          if (start - from > h * 0.2) {
            from = belowTitle(from, start, line, body, m)
            const rows = body.filter((i) => i.y >= from / h && i.y <= start / h)
            const count = Math.min(
              rows.filter((i) => i.x < 0.28 && i.x + i.width <= m + 0.002).length,
              rows.filter((i) => i.x >= m - 0.002 && i.x < 0.67).length,
            )
            const score = (start - from) / h - Math.abs(m - 0.5)
            if (score > best && count >= 5) {
              best = score
              mid = m
              a = from
              b = start
            }
          }
          from = y
        }
        if (start === bottom) break
        while (y < bottom && !line[y]) y++
      }
    }
  const result: Region[] = []
  const part = (left: number, right: number, start: number, end: number) => {
    while (start < end && !line[start]) start++
    while (end > start && !line[end - 1]) end--
    if (end > start)
      result.push({ x: left, r: right, y: Math.max(0, (start - 1) / h), b: Math.min(1, (end + 1) / h) })
  }
  if (best) {
    part(x, r, top, a)
    part(x, mid, a, b)
    part(mid, r, a, b)
    part(x, r, b, bottom)
  } else part(x, r, top, bottom)
  return result
}

type Tile = Region & { left: number; top: number; width: number; height: number; side: number }
function distance(n: number, lo: number, hi: number) {
  return Math.max(0, lo - n, n - hi)
}
export function pageLayout(width: number, ratio: number, halves?: Region[][]) {
  const tiles: Tile[] = []
  const sides = halves ?? [[full]]
  const portion = width / sides.length
  const padding = halves ? Math.min(14, portion * 0.036) : 0
  const heights = sides.map((sections, side) => {
    let top = 0
    for (const [index, area] of sections.entries()) {
      const x = (side + area.x) / sides.length,
        r = (side + area.r) / sides.length
      const usable = portion - padding * 2
      const w = area.fit ? Math.min(usable, ((area.r - area.x) * usable) / area.fit) : usable
      const h = (ratio * w * (area.b - area.y)) / (r - x)
      top += index === 0 ? padding : area.gap !== undefined ? portion * area.gap : padding * 1.75
      tiles.push({ ...area, x, r, left: side * portion + padding, top, width: w, height: h, side })
      top += h
    }
    return top + padding
  })
  const height = Math.max(...heights)
  function tileAt({ x, y }: Point, screen = false) {
    let chosen = tiles[0]!,
      best = Infinity
    for (const t of tiles) {
      const d = screen
        ? distance(x, t.side * portion, (t.side + 1) * portion) + distance(y, t.top, t.top + t.height)
        : distance(x, t.x, t.r) + distance(y, t.y, t.b)
      if (d < best) {
        chosen = t
        best = d
      }
    }
    return chosen
  }
  function onPage(point: Point) {
    const t = tileAt(point, true)
    const unit = (p: number) => Math.max(0, Math.min(1, p))
    return {
      x: unit(t.x + unit((point.x - t.left) / t.width) * (t.r - t.x)),
      y: unit(t.y + unit((point.y - t.top) / t.height) * (t.b - t.y)),
    }
  }
  function onScreen(point: Point) {
    const t = tileAt(point)
    return {
      x: t.left + ((point.x - t.x) * t.width) / (t.r - t.x),
      y: t.top + ((point.y - t.y) * t.height) / (t.b - t.y),
    }
  }
  return { width, height, heights, tiles, tileAt, onScreen, onPage }
}
export type PageLayout = ReturnType<typeof pageLayout>

import { isWebURL } from '../../../contracts/catalog.ts'
import type { Match } from '../../../contracts/catalog.ts'

// Contract offsets count Unicode code points. Prefer a cluster of distinct
// matches to an isolated word, then prefer direct hits to expanded variants.
export function excerpt(text: string, matches: Match[], compact: boolean, full = false) {
  if (full) return { text, marks: matches }
  const sorted = [...matches].sort((a, b) => a.start - b.start)
  const span = compact ? 47 : 124
  let anchor = sorted[0]?.start ?? 0,
    best = 0,
    exact = 0
  const distinct = new Set(sorted.map((m) => m.term)).size
  for (const [i, hit] of sorted.entries()) {
    const terms = new Set<string>(),
      direct = new Set<string>()
    for (let j = i; j < sorted.length; j++) {
      const later = sorted[j]!
      if (later.start >= hit.start + span) break
      if (later.end > hit.start + span) continue
      terms.add(later.term)
      if (!later.expanded) direct.add(later.term)
    }
    if (terms.size > best || (terms.size === best && direct.size > exact)) {
      best = terms.size
      exact = direct.size
      anchor = hit.start
      if (exact === distinct) break
    }
  }
  const limit = compact ? 20 : 49
  const units = Array.from(text)
  let begin = Math.max(0, anchor - limit)
  if (begin) {
    for (let i = anchor - 1; i >= begin; i--) {
      if (/[。！？]/u.test(units[i]!) && i < anchor - 2) {
        begin = i + 1
        break
      }
      if (/[.!?]\s/u.test(units.slice(i, i + 2).join('')) && i < anchor - 3) {
        begin = i + 2
        break
      }
    }
    while (begin < anchor && !/[\s\p{Script=Han}。！？]/u.test(units[begin - 1]!)) begin++
  }
  // Only mount a few lines for the two-line preview. Keep the anchor and
  // complete formulas, even when a cut would land inside a TeX command.
  let end = Math.min(units.length, begin + (compact ? 192 : 320))
  while (end < units.length && !/[\s\p{Script=Han}]/u.test(units[end]!)) end++
  for (const formula of formulaRanges(text, true)) {
    if (formula.start < begin && begin < formula.end)
      begin = formula.end <= anchor ? formula.end : formula.start
    if (formula.start < end && end < formula.end) end = formula.end
  }
  while (begin < anchor && /\s/u.test(units[begin]!)) begin++
  const prefix = begin ? '… ' : ''
  const shift = prefix.length - begin
  return {
    text: prefix + units.slice(begin, end).join('') + (end < units.length ? '…' : ''),
    marks: sorted
      .filter((m) => m.start >= begin && m.end <= end)
      .map((m) => ({ ...m, start: m.start + shift, end: m.end + shift })),
  }
}

// KaTeX contains parallel visual and accessible trees. When a selection
// touches a formula, take its exact source once, delimiters included.
// Prose stays selectable word by word. Only restore its markup for a
// complete group. Work on a clone so the user's selection does not change.
export function texSelection(s: Selection) {
  if (!s.rangeCount || s.isCollapsed) return
  const range = s.getRangeAt(0).cloneRange()
  const formula = (node: Node) =>
    (node instanceof Element ? node : node.parentElement)?.closest('span.tex')
  const start = formula(range.startContainer),
    end = formula(range.endContainer)
  if (start) range.setStartBefore(start)
  if (end) range.setEndAfter(end)
  const fragment = range.cloneContents()
  const rendered = fragment.querySelectorAll<HTMLElement>('span.tex, .tex-prose')
  if (!rendered.length) return
  for (const eq of rendered) {
    if (eq.classList.contains('tex') || eq.textContent?.length === Number(eq.dataset.length))
      eq.replaceWith(eq.title)
  }
  return fragment.textContent
}

interface Formula {
  index: number
  end: number
  body: string
  display: boolean
}

// Dollar signs can delimit formulas or denote money. Parse each balanced
// span before marking, linking, clipping or typesetting any part of it.
export function* mathSpans(text: string): Generator<Formula> {
  if (text.length > 100000) return
  const start = /(?<!\\)(?:\$\$?|\\[[(])/g
  let match: RegExpExecArray | null
  while ((match = start.exec(text))) {
    const left = match[0]
    const right = left === '\\(' ? '\\)' : left === '\\[' ? '\\]' : left
    const display = left === '$$' || left === '\\['
    const from = start.lastIndex
    const end = Math.min(text.length, from + (display ? 1800 : 900) + 1)
    let depth = 0
    let plain = ''
    for (let i = from; i < end; i++) {
      const ch = text[i]!
      if (ch === '\n' || (ch === '\\' && text[i + 1] === '\n')) break
      if (!depth && text.startsWith(right, i)) {
        const body = text.slice(from, i)
        if (!body.trim() || /^\\+$/.test(body)) break
        // For an ambiguous dollar pair, prefer literal prices and running
        // prose to losing the spaces. Only inspect text outside TeX groups.
        if (left === '$') {
          const surface = plain.replace(/\\(?:[a-zA-Z]+|.)/g, '#')
          if (/\b[a-zA-Z]{2,}(\s+[a-z]{2,}){2}\b/.test(surface)) break
          if (
            /^\s*\d/.test(surface) &&
            (/\s+[a-zA-Z]{2,}\b/.test(surface) ||
              (!/[\\^_{}]/.test(plain) && /\d/.test(text[i + 1] ?? '')))
          )
            break
          if (/\s$/.test(body) && /^\\[a-zA-Z]/.test(text.slice(i + 1, i + 3))) break
        }
        start.lastIndex = i + right.length
        yield { index: match.index, end: start.lastIndex, body, display }
        break
      }
      if (ch === '\\') {
        if (!depth) plain += text.slice(i, i + 2)
        i++
      } else if (ch === '{') {
        depth++
      } else if (ch === '}') {
        if (!depth) break
        if (!--depth) plain += '{}'
      } else if (!depth) plain += ch
    }
  }
}

// Read only groups composed of styled text. A formula inside the group,
// an embedded address or an unknown command needs its original context.
function readProse(text: string, index: number) {
  const token =
    /\\(emph|text(?:it|bf|tt|sf|rm|sc)?|underline|mbox)[ \t]*\{|\\([%&#_{}])|\{\\(em|bf|it|tt|sf|rm|sc)[ \t]+|\}|[^{}$\\^_~%&#\n]+/gy
  token.lastIndex = index
  const nested: string[] = []
  const pieces: { index: number; end: number; style: string }[] = []
  let m: RegExpExecArray | null
  while ((m = token.exec(text)) && token.lastIndex - index <= 900) {
    if (m[1]) {
      nested.push(m[1])
    } else if (m[3]) {
      nested.push(m[3] === 'em' ? 'emph' : 'text' + m[3])
    } else if (m[0] === '}') {
      nested.pop()
      if (!nested.length) return { end: token.lastIndex, pieces }
    } else {
      if (m[0].includes('://')) return
      pieces.push({ index: m.index + (m[2] ? 1 : 0), end: token.lastIndex, style: nested.join(' ') })
    }
  }
}

interface TextRun {
  index: number
  end: number
  math?: Formula | undefined
  pieces: { index: number; end: number; style: string }[]
  symbol?: string
  url?: string
  caption?: string | undefined
}

// Only abbreviate a link when the complete printed destination is
// already valid on its own. Never substitute the author's label for it.
function texLink(text: string, start: number) {
  const match = /\\(url|href)\{[ \t]*(https:\/\/[^\s{}\\]{1,2048})[ \t]*\}/y
  match.lastIndex = start
  const m = match.exec(text)
  if (!m) return
  const url = m[2]!
  if (sourceLinks(url, []).next().value?.href !== url) return
  let end = match.lastIndex
  let caption
  if (m[1] === 'href') {
    const label = /^\{([^{}\\$\n]{1,2048})\}/.exec(text.slice(end, end + 2050))
    if (!label) return
    end += label[0].length
    const name = label[1]!.trim()
    if (name !== url) {
      if (name.includes('://')) return
      caption = name
    }
  }
  const index = start + m[0].indexOf(url)
  return { end, url, caption, pieces: [{ index, end: index + url.length, style: '' }] }
}

function* textRuns(text: string, formulas: Formula[]): Generator<TextRun> {
  if (text.length > 100000 || !/[\\*]/.test(text)) return
  // Keep source offsets for emphasis just as for TeX. Scientific
  // suffixes (A*), multiplication, code, URLs and math stay literal.
  const commands =
    /(?<!\\)(?:\{\\(?:em|bf|it|tt|sf|rm|sc)[ \t]+|\\(?:[a-zA-Z]+[ \t]*\{|(?:times|textasciitilde)(?![a-zA-Z])|[%&#_])|(?<![\p{L}\p{N}_*])(\*{1,2})([\p{L}\p{N}][^*\n`$\\{}]*?)(?<!\s)\1(?![\p{L}\p{N}_*]))/gu
  const literal = /(?:https?:\/\/[^\s{}]+|`[^`\n]+`)/gi
  let reserved = literal.exec(text)
  let m: RegExpExecArray | null
  while ((m = commands.exec(text))) {
    const start = m.index
    while (reserved && literal.lastIndex <= start) reserved = literal.exec(text)
    if (reserved && reserved.index <= start) continue
    const math = formulas.find((f) => f.index <= start && start < f.end)
    if (m[1]) {
      if (math || m[2]!.includes('://')) continue
      const width = m[1].length
      const end = commands.lastIndex
      yield {
        index: start,
        end,
        pieces: [{ index: start + width, end: end - width, style: width === 2 ? 'textbf' : 'emph' }],
      }
      continue
    }
    if (!m[0].startsWith('{') && !m[0].endsWith('{')) {
      if (math) continue
      const end = commands.lastIndex
      if (
        m[0] === '\\times' &&
        !/\d\s*$/.test(text.slice(Math.max(0, start - 8), start)) &&
        !/^\s*\d/.test(text.slice(end, end + 8))
      )
        continue
      yield {
        index: start,
        end,
        symbol: m[0] === '\\times' ? '×' : m[0] === '\\textasciitilde' ? '~' : m[0][1]!,
        pieces: [],
      }
      continue
    }
    if (!math && (m[0] === '\\url{' || m[0] === '\\href{')) {
      const link = texLink(text, start)
      if (link) {
        commands.lastIndex = link.end
        yield { index: start, ...link }
      }
      continue
    }
    const prose = readProse(text, start)
    if (!prose?.pieces.length) continue
    if (math && (math.display || math.body.trim() !== text.slice(start, prose.end))) continue
    const index = math?.index ?? start
    const end = math?.end ?? prose.end
    commands.lastIndex = end
    yield { index, end, math, pieces: prose.pieces }
  }
}

function formulaRanges(text: string, prose = false) {
  let previous = 0,
    point = 0
  const formulas = [...mathSpans(text)]
  const spans = prose
    ? [...formulas, ...[...textRuns(text, formulas)].filter((run) => !run.math)].sort(
        (a, b) => a.index - b.index,
      )
    : formulas
  return spans.map((m) => {
    const start = point + Array.from(text.slice(previous, m.index)).length
    point = start + Array.from(text.slice(m.index, m.end)).length
    previous = m.end
    return { start, end: point }
  })
}

// A name remains one unit even if only one part needed accent folding.
// In titles keep expansions distinct. Each abstract hit remains a jump stop.
export function fragments(text: string, matches: Match[] = []) {
  const parts: { text: string; mark: boolean; expanded?: boolean }[] = []
  if (!matches.length) return [{ text, mark: false, expanded: false }]
  const chars = Array.from(text)
  const ranges = [...matches].sort((a, b) => a.start - b.start || b.end - a.end)
  // A mark boundary inside a TeX expression would split it before typesetting.
  const formulas = ['title', 'abstract'].includes(ranges[0]!.field) ? formulaRanges(text) : []
  let head = 0
  for (const hit of ranges) {
    let { start, end } = hit
    if (start < 0 || end > chars.length || start >= end || chars.slice(start, end).join('') !== hit.text)
      continue
    for (const formula of formulas) {
      if (formula.start < start && start < formula.end) start = formula.start
      if (formula.start < end && end < formula.end) end = formula.end
    }
    const last = parts.at(-1)
    const gap = chars.slice(head, start).join('')
    if (
      last?.mark &&
      (start < head ||
        (last.expanded === hit.expanded && hit.field === 'title' && /^[\s\u2010\u2011-]*$/u.test(gap)) ||
        (hit.field === 'author' && /^\s*$/u.test(gap)))
    ) {
      if (!hit.expanded) last.expanded = false
      if (end > head) last.text += chars.slice(head, end).join('')
    } else {
      if (gap) parts.push({ text: gap, mark: false })
      parts.push({ text: chars.slice(start, end).join(''), mark: true, expanded: hit.expanded })
    }
    head = Math.max(head, end)
  }
  if (head < chars.length) parts.push({ text: chars.slice(head).join(''), mark: false })
  return parts
}

// Keep explicit HTTPS destinations visible. Never turn a label or a
// formula into a link.
function* sourceLinks(text: string, formulas: Formula[]) {
  const urls = /(?<![\p{L}\p{N}/@])https:\/\/[^\s<>"'{}\\[\]‘’“”]+/giu
  for (const m of text.matchAll(urls)) {
    // Some published abstracts contain literal Markdown, duplicate addresses
    // without a separator, or a space in the middle of a repository path.
    const rest = text.slice(m.index + m[0].length)
    if (text[m.index - 1] === '[' && rest.startsWith('](')) continue
    let href = m[0].replace(/[.,;:!?，。；：！？]+$/u, '')
    if (/https?:\/\//iu.test(href.slice(8)) || /^\\[_#%]/u.test(rest)) continue
    if (href.endsWith('/') && /^\s+[\w.-]+\/[\w.-]+/u.test(rest)) continue
    const extra = (href.match(/\)/g)?.length ?? 0) - (href.match(/\(/g)?.length ?? 0)
    if (extra < 0 || (extra && !href.endsWith(')'.repeat(extra)))) continue
    if (extra) href = href.slice(0, -extra)
    if (!isWebURL(href) || !/^https:\/\/[a-z0-9.-]+\.[a-z]{2,}(?:[/?#]|$)/iu.test(href)) continue
    if (formulas.some((f) => f.index <= m.index && m.index < f.end)) continue
    yield { index: m.index, end: m.index + href.length, href }
  }
}

export function richText(text: string, matches: Match[] = [], links = false) {
  type Parts = ReturnType<typeof fragments>
  const out: (
    | Parts[number]
    | {
        parts: (Parts[number] & { style?: string })[]
        href?: string
        caption?: string
        source?: string
        length?: number
      }
  )[] = []
  const formulas = [...mathSpans(text)]
  const runs = [...textRuns(text, formulas), ...(links ? sourceLinks(text, formulas) : [])].sort(
    (a, b) => a.index - b.index,
  )
  let offset = 0,
    point = 0
  let consumed = 0
  function take(end: number, begin = offset) {
    const slice = text.slice(begin, end)
    const from = point + Array.from(text.slice(offset, begin)).length
    const next = from + Array.from(slice).length
    const local = matches
      .filter((m) => m.start >= from && m.end <= next)
      .map((m) => ({ ...m, start: m.start - from, end: m.end - from }))
    consumed += local.length
    offset = end
    point = next
    return fragments(slice, local)
  }
  for (const run of runs) {
    if (run.index < offset) continue
    const start = point + Array.from(text.slice(offset, run.index)).length
    const end = start + Array.from(text.slice(run.index, run.end)).length
    if (matches.some((m) => (m.start < start && m.end > start) || (m.start < end && m.end > end)))
      continue
    if (offset < run.index) out.push(...take(run.index))
    if ('href' in run) out.push({ href: run.href, parts: take(run.end) })
    else {
      const before = consumed
      const parts = run.pieces.flatMap((piece) =>
        take(piece.end, piece.index).map((p) => ({ ...p, style: piece.style })),
      )
      if (run.symbol) parts.push({ text: run.symbol, style: '', mark: false, expanded: false })
      const source = text.slice(run.index, run.end)
      // Hits on the markup itself must remain searchable.
      if (matches.filter((m) => m.start >= start && m.end <= end).length > consumed - before) {
        offset = run.index
        point = start
        consumed = before
        out.push(...take(run.end))
      } else {
        const caption = run.caption ? ' (' + run.caption + ')' : ''
        out.push({
          source,
          parts,
          ...(links && run.url ? { href: run.url } : {}),
          ...(caption ? { caption } : {}),
          length: parts.reduce((a, b) => a + b.text.length, caption.length),
        })
        offset = run.end
        point = end
      }
    }
  }
  if (offset < text.length) out.push(...take(text.length))
  return out
}

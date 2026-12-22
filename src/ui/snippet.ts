import { isWebURL } from '../data/types.ts'
import type { Match } from '../data/types.ts'

// Contract offsets count Unicode code points. Prefer a cluster of distinct
// matching terms over an earlier, isolated occurrence of a common word.
export function excerpt(text: string, matches: Match[], compact: boolean, full = false) {
  if (full || !matches.length) return { text, marks: matches }
  const sorted = [...matches].sort((a, b) => a.start - b.start)
  const span = compact ? 47 : 124
  let anchor = sorted[0]!.start,
    best = 0
  const distinct = new Set(sorted.map((m) => m.term)).size
  for (const [i, hit] of sorted.entries()) {
    const terms = new Set<string>()
    for (let j = i; j < sorted.length; j++) {
      const later = sorted[j]!
      if (later.start >= hit.start + span) break
      if (later.end <= hit.start + span) terms.add(later.term)
    }
    if (terms.size > best) {
      best = terms.size
      anchor = hit.start
      if (best === distinct) break
    }
  }
  const limit = compact ? 20 : 49
  const units = Array.from(text)
  if (anchor <= limit) return { text, marks: sorted }
  let begin = anchor - limit
  for (let i = anchor - 1; i >= begin; i--) {
    if (/[.!?。]\s/u.test(units.slice(i, i + 2).join('')) && i < anchor - 3) {
      begin = i + 2
      break
    }
  }
  while (begin < anchor && !/\s/u.test(units[begin - 1]!)) begin++
  while (begin < anchor && /\s/u.test(units[begin]!)) begin++
  return {
    text: '… ' + units.slice(begin).join(''),
    marks: sorted
      .filter((m) => m.start >= begin)
      .map((m) => ({ ...m, start: m.start - begin + 2, end: m.end - begin + 2 })),
  }
}

// KaTeX contains parallel visual and accessible trees. When a selection
// intersects a rendered formula, take its exact source once, delimiters included.
// Work on a clone so the user's selection does not change.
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
  const equations = fragment.querySelectorAll<HTMLSpanElement>('span.tex')
  if (!equations.length) return
  for (const eq of equations) eq.replaceWith(eq.title)
  return fragment.textContent
}

export const latex =
  /\$\$([^\n]{1,1800}?)\$\$|\\\[([^\n]{1,1800}?)\\\]|\\\(([^\n]{1,900}?)\\\)|(?<!\\)\$([^$\n]{1,900}?)\$/g

// Search offsets are code points. Group adjacent title hits without changing
// the original text, matching evidence, or the number of abstract jump stops.
export function fragments(text: string, matches: Match[] = []) {
  const parts: { text: string; mark: boolean; expanded?: boolean }[] = []
  if (!matches.length) return [{ text, mark: false, expanded: false }]
  const chars = Array.from(text)
  const ranges = [...matches].sort((a, b) => a.start - b.start || b.end - a.end)
  // A mark boundary inside a TeX expression would split it before typesetting.
  let previous = 0,
    point = 0
  const formulas =
    text.length <= 100000 && ['title', 'abstract'].includes(ranges[0]!.field)
      ? Array.from(text.matchAll(latex), (m) => {
          const start = point + Array.from(text.slice(previous, m.index)).length
          previous = m.index + m[0].length
          point = start + Array.from(m[0]).length
          return { start, end: point }
        })
      : []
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
        (hit.field === 'title' && /^[\s\u2010\u2011-]*$/u.test(gap)) ||
        (hit.field === 'author' && /^\s*$/u.test(gap)))
    ) {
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

// Keep the literal URL visible. Only link explicit HTTPS references, never
// turn a label, a math expression or the middle of a match into a link.
export function linkedText(text: string, matches: Match[] = []) {
  type Parts = ReturnType<typeof fragments>
  const out: (Parts[number] | { href: string; parts: Parts })[] = []
  const urls = /(?<![\p{L}\p{N}/@])https:\/\/[^\s<>"'{}\\[\]‘’“”]+/giu
  const formulas = [...text.matchAll(latex)]
  let offset = 0,
    point = 0
  function take(end: number) {
    const slice = text.slice(offset, end)
    const next = point + Array.from(slice).length
    const local = matches
      .filter((m) => m.start >= point && m.end <= next)
      .map((m) => ({ ...m, start: m.start - point, end: m.end - point }))
    offset = end
    point = next
    return fragments(slice, local)
  }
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
    if (formulas.some((f) => f.index <= m.index && m.index < f.index + f[0].length)) continue
    const start = point + Array.from(text.slice(offset, m.index)).length
    const end = start + Array.from(href).length
    if (matches.some((h) => (h.start < start && h.end > start) || (h.start < end && h.end > end)))
      continue
    if (offset < m.index) out.push(...take(m.index))
    out.push({ href, parts: take(m.index + href.length) })
  }
  if (offset < text.length) out.push(...take(text.length))
  return out
}

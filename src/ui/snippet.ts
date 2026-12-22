import type { Match } from '../data/types.ts'

// Contract offsets count Unicode code points. Prefer a cluster of distinct
// matching terms over an earlier, isolated occurrence of a common word.
export function excerpt(text: string, matches: Match[], compact: boolean, full = false) {
  if (full || !matches.length) return { text, marks: matches }
  const sorted = [...matches].sort((a, b) => a.start - b.start)
  const span = compact ? 47 : 124
  const anchor = sorted
    .map((m) => ({
      at: m.start,
      weight: new Set(
        sorted.filter((v) => v.start >= m.start && v.end - m.start <= span).map((v) => v.term),
      ).size,
    }))
    .sort((a, b) => b.weight - a.weight || a.at - b.at)[0]!.at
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
  const formulas =
    ranges[0]?.field === 'title' && text.length <= 100000
      ? Array.from(text.matchAll(latex), (m) => {
          const start = Array.from(text.slice(0, m.index)).length
          return { start, end: start + Array.from(m[0]).length }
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
    if (hit.field === 'title' && last?.mark && /^[\s\u2010\u2011-]*$/u.test(gap)) {
      if (end > head) last.text += chars.slice(head, end).join('')
    } else {
      if (start < head) continue
      if (gap) parts.push({ text: gap, mark: false })
      parts.push({ text: chars.slice(start, end).join(''), mark: true, expanded: hit.expanded })
    }
    head = Math.max(head, end)
  }
  if (head < chars.length) parts.push({ text: chars.slice(head).join(''), mark: false })
  return parts
}

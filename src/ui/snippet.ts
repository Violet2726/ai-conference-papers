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

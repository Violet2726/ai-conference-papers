import { fieldPhrase } from '../data/query.ts'
import type { Card, CardMarks, Match } from '../data/types.ts'

// Local lists use literal substring search. Preserve the original offsets
// (lowercasing an entire string can change its length) and keep fields separate.
export function listFilter(text: string) {
  const literal = text.trim().replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  return literal ? new RegExp(literal, 'iu') : undefined
}
export function inList(card: Card, filter: RegExp, note?: string) {
  return (
    filter.test(card.title) ||
    filter.test(card.venue + ' ' + card.year) ||
    card.authors.some((a) => filter.test(a)) ||
    (!!note && filter.test(note))
  )
}
export function listMarks(card: Card, filter?: RegExp): CardMarks {
  const result: CardMarks = { titleHits: [], authorHits: [], topicHits: [] }
  if (!filter) return result
  const pattern = new RegExp(filter, 'giu')
  function mark(text: string, author?: number) {
    let last = 0,
      point = 0
    for (const m of text.matchAll(pattern)) {
      const start = point + Array.from(text.slice(last, m.index)).length
      point = start + Array.from(m[0]).length
      last = m.index + m[0].length
      const hit: Match = { field: 'title', text: m[0], term: m[0], start, end: point, expanded: false }
      if (author === undefined) result.titleHits.push(hit)
      else result.authorHits.push({ ...hit, field: 'author', author_index: author })
    }
  }
  mark(card.title)
  card.authors.forEach(mark)
  return result
}

export type SearchField = '' | 'explore' | 'title' | 'author' | 'abstract'

// The selector is a projection of the query, never a second set of filters.
export function searchInput(q: string, explore = false): { field: SearchField; text: string } {
  if (explore) return { field: 'explore', text: q }
  const match = /^(title|abstract):"([^"]+)"$/u.exec(q)
  return match ? { field: match[1] as SearchField, text: match[2]! } : { field: '', text: q }
}

export function searchText(field: SearchField, value: string) {
  const raw = value.trim()
  if (!field || !raw || field === 'explore' || field === 'author') return raw
  return fieldPhrase(field, raw)
}

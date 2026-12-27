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
export function localMarks(text: string, filter?: RegExp, field: Match['field'] = 'title') {
  const hits: Match[] = []
  if (!filter) return hits
  let last = 0,
    point = 0
  for (const m of text.matchAll(new RegExp(filter, 'giu'))) {
    const start = point + Array.from(text.slice(last, m.index)).length
    point = start + Array.from(m[0]).length
    last = m.index + m[0].length
    hits.push({ field, text: m[0], term: m[0], start, end: point, expanded: false })
  }
  return hits
}
export function listMarks(card: Card, filter?: RegExp): CardMarks {
  return {
    titleHits: localMarks(card.title, filter),
    authorHits: filter
      ? card.authors.flatMap((a, author_index) =>
          localMarks(a, filter, 'author').map((m) => ({ ...m, author_index })),
        )
      : [],
    topicHits: [],
  }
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

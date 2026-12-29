import { fieldPhrase, scriptedName } from '../data/query.ts'
import type { Card, CardMarks, Match } from '../data/types.ts'

// Local lists use literal substring search. Preserve the original offsets
// (lowercasing an entire string can change its length) and keep fields separate.
export function listFilter(text: string) {
  const literal = text.trim().replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  if (!literal) return
  const plain = new RegExp(literal, 'iu')
  const name = scriptedName(text.trim())
  const title = name ? new RegExp(literal + '|' + name.spelling.source, 'iu') : plain
  return { plain, title }
}
type LocalFilter = NonNullable<ReturnType<typeof listFilter>>
export function inList(card: Card, { plain, title }: LocalFilter, note?: string) {
  return (
    title.test(card.title) ||
    plain.test(card.venue + ' ' + card.year) ||
    card.authors.some((a) => plain.test(a)) ||
    (!!note && plain.test(note))
  )
}
export function localMarks(text: string, filter?: LocalFilter, field: Match['field'] = 'title') {
  const hits: Match[] = []
  if (!filter) return hits
  const pattern = field === 'title' ? filter.title : filter.plain
  let last = 0,
    point = 0
  for (const m of text.matchAll(new RegExp(pattern, 'giu'))) {
    const start = point + Array.from(text.slice(last, m.index)).length
    point = start + Array.from(m[0]).length
    last = m.index + m[0].length
    hits.push({ field, text: m[0], term: m[0], start, end: point, expanded: false })
  }
  return hits
}
export function listMarks(card: Card, filter?: LocalFilter): CardMarks {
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

// Only collapse a complete, unambiguous name. Keep the query verbatim so an
// unchanged submission or a shared search repeats the same phrase.
function printedName(source: string) {
  if (!/[\^_]/.test(source)) return
  const name = scriptedName(source.replace(/[$\\(){}^_]/g, ''))
  if (!name || name.spelling.exec(source)?.[0] !== source) return
  const digits = source.includes('^') ? '⁰¹²³⁴⁵⁶⁷⁸⁹' : '₀₁₂₃₄₅₆₇₈₉'
  return name.prefix + name.number.replace(/\d/g, (d) => digits[Number(d)]!) + name.suffix
}

// The selector is a projection of the query, never a second set of filters.
export function searchInput(
  q: string,
  explore = false,
): { field: SearchField; text: string; source?: string } {
  if (explore) return { field: 'explore', text: q }
  const match = /^(title|abstract):"([^"]+)"$/u.exec(q)
  if (!match) return { field: '', text: q }
  const field = match[1] as SearchField
  const text = match[2]!
  const label = field === 'title' && printedName(text)
  return label ? { field, text: label, source: q } : { field, text }
}

export function searchText(field: SearchField, value: string, source?: string) {
  const raw = value.trim()
  if (!field || !raw || field === 'explore' || field === 'author') return raw
  if (source && field === 'title' && searchInput(source).text === raw) return source
  return fieldPhrase(field, raw)
}

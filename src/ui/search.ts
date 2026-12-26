import { CatalogFailure } from '../data/types.ts'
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
  // Quotes delimit literal phrases. Preserve scientific suffixes inside the text.
  const literal = raw.replace(/[\s"]+/gu, ' ').trim()
  return `${field}:"${literal}"`
}

const punctuation = new Set([
  'syntax',
  'no_tokens',
  'field',
  'prefix',
  'unsupported_syntax',
  'too_many_atoms',
  'invalid_identifier',
])

type Lookup<T> = (value: string) => Promise<T>
type Matches = { hits: { card: { title: string } }[] }
const flat = (s: string) => s.normalize('NFKC').toLowerCase().replace(/\s+/gu, ' ').trim()

// Only search-box submissions take this path. URLs, SDK reviews, previous
// searches and filters always use the submitted grammar.
export async function searchFromBox<T extends Matches>(
  value: string,
  pasted: boolean,
  lookup: Lookup<T>,
): Promise<T> {
  if (!/\s/u.test(value) || Array.from(value).length > 504 || !/[\p{L}\p{N}]/u.test(value))
    return lookup(value)
  if (/^(?:doi\s*:|10\.\d{4,}|openreview:|arxiv:)|:\/\//iu.test(value)) return lookup(value)
  // Field names are case-sensitive. "Seeing the Abstract: ..." is a title.
  if (/(?:^|\s)-?(?:title|abstract|author|topic):/u.test(value)) return lookup(value)

  const phrase = searchText('title', value)
  const fullTitle = (page: T) => page.hits.some(({ card }) => flat(card.title) === flat(value))
  // A full title may contain query operators. Only prefer the title
  // interpretation after checking it against an actual record.
  const candidate = pasted ? await lookup(phrase) : undefined
  if (candidate && fullTitle(candidate)) return candidate
  try {
    return await lookup(value)
  } catch (error) {
    if (!(
      error instanceof CatalogFailure &&
      error.code === 'INVALID_QUERY' &&
      punctuation.has(error.message)
    ))
      throw error
    const page = candidate ?? (await lookup(phrase))
    if (fullTitle(page)) return page
    throw error
  }
}

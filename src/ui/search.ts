import { CatalogFailure } from '../data/types.ts'

export type SearchField = '' | 'title' | 'author' | 'abstract'

// The selector is a projection of the query, never a second set of filters.
export function searchInput(q: string): { field: SearchField; text: string } {
  const match = /^(title|author|abstract):"([^"*]+)"$/u.exec(q)
  return match ? { field: match[1] as SearchField, text: match[2]! } : { field: '', text: q }
}

export function searchText(field: SearchField, value: string) {
  const raw = value.trim()
  if (!field || !raw) return raw
  // As in Query.for_title(), quotes and stars are word boundaries in the index.
  const literal = raw.replace(/[\s"*]+/gu, ' ').trim()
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
// searches and filters always use the unmodified v1 grammar.
export async function searchFromBox<T extends Matches>(
  value: string,
  pasted: boolean,
  lookup: Lookup<T>,
): Promise<T> {
  if (!/\s/u.test(value) || Array.from(value).length > 504 || !/[\p{L}\p{N}]/u.test(value))
    return lookup(value)
  if (/^(?:doi\s*:|10\.\d{4,}|openreview:)|:\/\//iu.test(value)) return lookup(value)
  // v1 field names are case-sensitive. "Seeing the Abstract: ..." is a title.
  if (/(?:^|\s)-?(?:title|abstract|author|topic):/u.test(value)) return lookup(value)

  const operators = /(?:^|\s)(?:OR(?=\s|$)|-\S)|[\p{L}\p{N}]{3,}\*(?=\s|$)/u.test(value)
  const phrase = searchText('title', value)
  const fullTitle = (page: T) => page.hits.some(({ card }) => flat(card.title) === flat(value))
  // A complete title may rank below newer papers that repeat the same
  // words. Prefer a title lookup only after confirming a whole-field paste
  // against a published title. Typed keywords keep their original meaning.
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
    if (
      operators ||
      (value.match(/"/g)?.length ?? 0) % 2 ||
      error.message === 'field' ||
      !/\S+\s+\S+\s+\S+/u.test(value)
    )
      throw error
    return page
  }
}

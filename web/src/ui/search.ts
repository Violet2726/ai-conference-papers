import { fieldPhrase } from '../../../contracts/query.ts'
import type { Card, CardMarks, Match } from '../../../contracts/catalog.ts'

// Local lists use literal substring search. Preserve the original offsets
// (lowercasing an entire string can change its length) and keep fields separate.
export function listFilter(text: string) {
  const literal = text.trim().replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  if (!literal) return
  const plain = new RegExp(literal, 'iu')
  // Library filtering is a literal search over the text the reader sees.
  // It never expands a query, opens the catalog or changes a ranking.
  const typed = text.trim().toLowerCase()
  const numeric = /[0-9⁰¹²³⁴⁵⁶⁷⁸⁹₀-₉]/.test(typed)
  const explicit = /[⁰¹²³⁴⁵⁶⁷⁸⁹₀-₉]/.test(typed)
  function* printed(title: string) {
    if (!numeric || !/[\^_]/.test(title)) return
    for (const match of title.matchAll(
      /(?<![\p{L}\p{N}\\])(?:[a-zA-Z0-9_{}^$-]|\\[()])+(?![\p{L}\p{N}])/gu,
    )) {
      const label = printedName(match[0])?.toLowerCase()
      if (label && (explicit ? label : label.normalize('NFKC')) === typed) yield match
    }
  }
  const title = (value: string) => plain.test(value) || !printed(value).next().done
  return { plain, title, printed }
}
type LocalFilter = NonNullable<ReturnType<typeof listFilter>>
export function inList(card: Card, { plain, title }: LocalFilter, note?: string) {
  return (
    title(card.title) ||
    plain.test(card.venue + ' ' + card.year) ||
    card.authors.some((a) => plain.test(a)) ||
    (!!note && plain.test(note))
  )
}
export function localMarks(text: string, filter?: LocalFilter, field: Match['field'] = 'title') {
  const hits: Match[] = []
  if (!filter) return hits
  const matches = Array.from(text.matchAll(new RegExp(filter.plain, 'giu')))
  if (field === 'title') {
    matches.push(...filter.printed(text))
    matches.sort((a, b) => a.index - b.index || b[0].length - a[0].length)
  }
  let last = 0,
    point = 0
  for (const m of matches) {
    if (m.index < last) continue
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
  const label = source
    .replace(/\$([^$]+)\$|\\\(([^()]+)\\\)/gu, '$1$2')
    .replace(/\{([\^_](?:\{\d+\}|\d))\}/gu, '$1')
    .replace(/([\^_])(?:\{(\d+)\}|(\d)(?!\d))/gu, (_, sign, group, digit) => {
      const glyphs = sign === '^' ? '⁰¹²³⁴⁵⁶⁷⁸⁹' : '₀₁₂₃₄₅₆₇₈₉'
      return String(group ?? digit).replace(/\d/g, (d) => glyphs[Number(d)]!)
    })
  if (!/^[0-9]*[a-z][a-z0-9⁰¹²³⁴⁵⁶⁷⁸⁹₀-₉-]*$/iu.test(label) || !/[a-z].*[a-z]/iu.test(label)) return
  return label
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

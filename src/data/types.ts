/** Ordinals are an implementation detail and never leave the reader. */
export const CONTRACT = 5
export const facets = ['venues', 'years', 'tracks', 'topics', 'presentations'] as const
export type Facet = (typeof facets)[number]
export const searchFields = ['title', 'abstract', 'topic', 'author'] as const
export const sorts = ['relevance', 'year', 'oldest', 'title'] as const
export type Sort = (typeof sorts)[number]
export type Query = {
  q: string
  editions: string[]
  venues: string[]
  years: number[]
  tracks: string[]
  topics: string[]
  presentations: string[]
  author: string
  sort: Sort
  expand: boolean
  explore: boolean
  include_inactive: boolean
  with_abstract: boolean
}
export type WireQuery = Pick<Query, 'q' | 'editions' | 'expand' | 'sort'> & Partial<Query>
export type Filters = Record<Facet, Record<string, number>>
export type Scope = { editions: number; records: number; abstracts: number }
export type Pin = { snapshot: string; release: string }
export type Edition = {
  key: string
  venue: string
  year: number
  records: number
  observed_on: string
  coverage: {
    abstract: number
    pdf_url: number
    doi: number
    openreview_id: number
    topic: number
    presentation: number
  }
  gap: string | null
  inactive: number
  status: string
  tracks: Record<string, number>
}
export type Entry = {
  role: string
  path: string
  sha256: string
  bytes: number
  max_decoded_bytes: number
  records: number
  first?: string
  last?: string
  bucket?: number
  edition?: string
}
export type Manifest = {
  contract: typeof CONTRACT
  observed_on: string
  release: string
  synthetic: boolean
  page_size: number
  records: number
  editions: Edition[]
  files: Entry[]
}
export type CatalogInfo = Omit<Manifest, 'files'> & { snapshot: string }
export type Lexicon = {
  unicode: string
  exceptions: Record<string, string>
  greek: Record<string, string>
  forms: Record<string, string>
  aliases: Record<string, string[]>
  inflections: Record<string, string>
  related: Record<string, string[]>
  author_spellings: Record<string, string[]>
  stop: string[]
}
export interface Card {
  id: string
  venue: string
  year: number
  title: string
  authors: string[]
  track: string | null
  topic: string | null
  presentation: string | null
  status: string
}
export function minimal(card: Card): Card {
  const { id, venue, year, title, authors, track, topic, presentation, status } = card
  return { id, venue, year, title, authors: [...authors], track, topic, presentation, status }
}
export interface Paper extends Card {
  abstract: string | null
  url: string
  pdf_url: string | null
  doi: string | null
  openreview_id: string | null
  relations: unknown[]
  evidence: {
    source: string
    locator: string
    observed_on: string
    doi_unresolved_on?: string
    publication: string | null
    metadata: string
    preprint?: string
    abstract: {
      provider:
        | 'archive'
        | 'proceedings'
        | 'openreview'
        | 'arxiv'
        | 'program'
        | 'semanticscholar'
        | 'openalex'
        | 'publisher_pdf'
        | 'synthetic'
      locator: string
      observed_on: string
      transform: 'normalized_plain_text'
    } | null
    missing: Record<string, string>
    notice: string | null
    effective_on: string | null
  }
}
export type Match = {
  field: (typeof searchFields)[number]
  term: string
  expanded: boolean
  start: number
  end: number
  text: string
  author_index?: number
}
export type Evidence = Match | { field: 'identifier'; term: string }
export type CardMarks = { titleHits: Match[]; authorHits: Match[]; topicHits: Match[] }
export type Hit = { card: Card; hasAbstract: boolean } & CardMarks
export type Detail = { paper: Paper; matches: Evidence[]; abstractHits: Match[] }
export type Page = {
  query: Query
  rankable: boolean
  multipleYears: boolean
  total: number
  publicTotal: number
  scope: Scope
  facets: Filters
  warnings: string[]
  terms?: string[]
  unmatched?: string[]
  expansions?: Record<string, string>
  hits: Hit[]
  offset: number
  limit: number
  position: number | null
}
export type Review = {
  kind: 'review'
  contract: typeof CONTRACT
  snapshot: string
  query: WireQuery
  selection: 'all' | 'selected'
  created_at: string
  ids?: string[]
  reason?: string
}
export type Poll = {
  q: Query
  fromInput?: 'text' | 'paste'
  offset: number
  limit: number
  firstVisible?: number
  // Stable paper ID for a saved route, zero-based rank for an adjacent read.
  anchor?: string | number
  omit?: string[]
  only?: string[]
}
export type Report = {
  count: number
  matched: string[]
  missing: string[]
  duplicate: string[]
  outside: string[]
}
export class CatalogFailure extends Error {
  readonly code: string
  constructor(code: string, detail = '') {
    super(detail || code)
    this.name = 'CatalogFailure'
    this.code = code
  }
}
export function fail(code: string, detail = ''): never {
  throw new CatalogFailure(code, detail)
}
export function ensure(v: unknown, detail: string): asserts v {
  if (!v) fail('INTEGRITY_FAILED', detail)
}
export function isObject(x: unknown): x is Record<string, unknown> {
  return x !== null && typeof x === 'object' && !Array.isArray(x)
}
export function known<T>(m: Record<string, T>, k: string): T | undefined {
  return Object.hasOwn(m, k) ? m[k] : undefined
}
export const isPin = (x: unknown): x is string => typeof x === 'string' && /^[a-f0-9]{64}$/.test(x)
export const isId = (x: unknown): x is string =>
  typeof x === 'string' &&
  x.length <= 160 &&
  /^[a-z][a-z0-9]{1,15}-[0-9]{4}-[A-Za-z0-9_-][\w.-]*$/.test(x)
export const isWebURL = (x: unknown): x is string => {
  if (typeof x !== 'string' || !/^https:\/\/[^\s\\]+$/i.test(x)) return false
  try {
    const u = new URL(x)
    return !u.username && !u.password && !!u.hostname
  } catch {
    return false
  }
}
export const compareUnicode = (a: string, b: string) => {
  if (a === b) return 0
  for (let i = 0; i < a.length && i < b.length;) {
    const n = a.codePointAt(i)!,
      m = b.codePointAt(i)!
    if (n !== m) return n - m
    i += n > 65535 ? 2 : 1
  }
  return a.length - b.length
}

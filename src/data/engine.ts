import { facets, ensure, fail, isObject, minimal, CatalogFailure } from './types.ts'
import type {
  Query,
  Facet,
  Filters,
  Lexicon,
  Scope,
  Poll,
  Page,
  Report,
  Review,
  Detail,
  Hit,
  Card,
} from './types.ts'
import {
  fieldPhrase,
  identifier,
  normalize,
  parse,
  queryFrom,
  scriptedName,
  titleCandidate,
} from './query.ts'
import { cardMarks, explain, prepare, promoteTitles, score } from './matching.ts'
import type { Pattern } from './matching.ts'
import { pooled } from './snapshot.ts'
import type { Store } from './snapshot.ts'

type ColumnKey = 'edition' | 'status' | 'track' | 'topic' | 'presentation'
type RawFacets = {
  columns: Record<ColumnKey, number[]> & { title_words: number[]; abstract_words: number[] }
  values: Record<ColumnKey, (string | null)[]>
}
type Columns = {
  edition: number[]
  status: string[]
  abstract_words: number[]
  title_words: number[]
  years: number[]
  venues: string[]
  tracks: string[]
  topics: string[]
  presentations: string[]
}
type Results = {
  q: Query
  order: number[]
  scope: Scope
  counts: Filters
  warnings: string[]
  terms?: string[]
  unmatched?: string[]
  expansions?: Record<string, string>
  pattern: Pattern
  groups: Uint8Array | undefined
}
const inactive = new Set(['withdrawn', 'retracted'])
const blank = (): Record<string, number> => Object.create(null)
function increment(c: Record<string, number>, value: string | number) {
  c[value] = (c[value] ?? 0) + 1
}

// Cards have independently verified hashes. If full details are unavailable,
// keep titles usable and surface the error when the reader requests the paper.
function missingDetails(error: unknown) {
  if (error instanceof CatalogFailure && ['DATA_INCOMPLETE', 'INTEGRITY_FAILED'].includes(error.code))
    return null
  throw error
}

export class Engine {
  readonly store: Store
  private cols?: Columns
  private last?: { key: string; result: Results }
  private knownIDs = new Map<string, number>()
  constructor(store: Store) {
    this.store = store
  }
  async columns(signal?: AbortSignal) {
    if (this.cols) return this.cols
    const { editions, records } = this.store.manifest
    const { values, columns: c } = await this.store.root<RawFacets>('facets', signal)
    ensure(
      isObject(c) &&
        isObject(values) &&
        editions.length === values.edition?.length &&
        editions.every((e, i) => values.edition[i] === e.key),
      'editions',
    )
    for (const name of ['edition', 'status', 'track', 'topic', 'presentation'] as const) {
      const domain = values[name]?.length
      ensure(
        Array.isArray(c[name]) &&
          c[name].length === records &&
          c[name].every((v) => Number.isInteger(v) && v >= 0 && v < domain),
        'facets.' + name,
      )
    }
    for (const key of ['title_words', 'abstract_words'] as const)
      ensure(
        Array.isArray(c[key]) &&
          c[key].length === records &&
          c[key].every((n) => Number.isInteger(n) && n >= 0 && n <= 16384),
        key,
      )
    const expand = (name: 'status' | 'track' | 'topic' | 'presentation') =>
      c[name].map((idx) => values[name][idx] || '__unknown__')
    const venues = editions.map((e) => e.key.split('/')[0]!)
    const cols: Columns = {
      edition: c.edition,
      abstract_words: c.abstract_words,
      title_words: c.title_words,
      status: expand('status'),
      tracks: expand('track'),
      topics: expand('topic'),
      presentations: expand('presentation'),
      years: c.edition.map((i) => editions[i]!.year),
      venues: c.edition.map((i) => venues[i]!),
    }
    this.cols = cols
    return cols
  }
  async resolve(id: string, signal?: AbortSignal) {
    const n = this.knownIDs.get(id)
    if (n !== undefined) return n
    const a = await this.store.find('id:' + id, signal)
    if (a.length > 1) fail('AMBIGUOUS_ID')
    if (a.length) this.knownIDs.set(id, a[0]!)
    return a[0]
  }
  private async idSet(ids: string[], signal?: AbortSignal) {
    return new Set(await pooled(ids, 8, (id) => this.resolve(id, signal)))
  }
  private async lexicon(signal?: AbortSignal) {
    const lexicon = await this.store.root<Lexicon>('lexicon', signal)
    ensure(
      isObject(lexicon?.aliases) &&
        isObject(lexicon?.greek) &&
        isObject(lexicon?.forms) &&
        isObject(lexicon?.exceptions) &&
        isObject(lexicon?.inflections) &&
        isObject(lexicon?.related) &&
        isObject(lexicon?.author_spellings) &&
        Array.isArray(lexicon?.stop),
      'lexicon',
    )
    return lexicon
  }
  private async titleMatches(value: string, signal?: AbortSignal) {
    const lexicon = await this.lexicon(signal)
    const key = normalize(value, lexicon).trim().replace(/\s+/gu, ' ')
    return this.store.find('title:' + key, signal)
  }
  private async evaluate(
    q: Query,
    signal?: AbortSignal,
    fromInput?: Poll['fromInput'],
  ): Promise<Results> {
    let key = JSON.stringify(q)
    if (!fromInput && this.last?.key === key) return this.last.result
    const { records, editions } = this.store.manifest
    const locked = new Set(q.editions)
    if (q.editions.some((k) => !editions.some((e) => e.key === k)))
      fail('INVALID_QUERY', 'unknown_edition')
    const frozen = editions.map((e) => !locked.size || locked.has(e.key))
    const allowed = editions.filter(
      (e, i) =>
        frozen[i] &&
        (!q.venues.length || q.venues.includes(e.key.split('/')[0]!)) &&
        (!q.years.length || q.years.includes(e.year)),
    )
    if (!allowed.length) fail('INVALID_QUERY', 'empty_scope')
    const inBox = fromInput && Array.from(q.q).length <= 504
    const candidate = titleCandidate(q, inBox && fromInput === 'paste')
    const phrase = candidate ? await this.titleMatches(candidate, signal) : []
    if (inBox && phrase.length && candidate === q.q) {
      q = { ...q, q: fieldPhrase('title', candidate) }
      key = JSON.stringify(q)
    }
    const uniqueTitle = phrase.length === 1 ? phrase[0] : undefined
    const route = phrase.length ? null : identifier(q.q)
    let exact: number | undefined
    if (route) {
      const ids = await this.store.find(route.key, signal)
      if (!ids.length && !route.optional) fail('NOT_FOUND')
      if (ids.length > 1) fail('AMBIGUOUS_ID')
      exact = ids[0]
    }
    const single = exact ?? uniqueTitle
    // Term blocks depend on the lexicon and postings directory, not on
    // decoding the facet columns. Overlap the two reads on a cold search.
    // If a filter is present, validate it before loading any term blocks.
    const filters = this.columns(signal).then((cols) => {
      const selected = new Map<Facet, Set<string | number>>()
      for (const f of facets)
        if (q[f].length) {
          const values = new Set<string | number>(cols[f])
          if (q[f].some((k) => !values.has(k))) fail('INVALID_QUERY', 'unknown_filter:' + f)
          selected.set(f, new Set<string | number>(q[f]))
        }
      return { cols, selected }
    })
    const termsForQuery = async () => {
      const [lexicon] = await Promise.all([
        (q.q && exact === undefined) || q.author ? this.lexicon(signal) : undefined,
        (q.q && single === undefined) || q.author ? this.store.directory('postings', signal) : null,
        facets.some((f) => q[f].length) ? filters : undefined,
      ])
      const expression = lexicon
        ? parse(q, lexicon, exact !== undefined, phrase.length ? candidate : undefined)
        : { groups: [[]], negative: [], author: [], exploration: [] }
      // Only a unique full title can skip postings. Author and scope still apply.
      const ranking = uniqueTitle === undefined ? expression : { ...expression, groups: [[]] }
      const [prepared, titles] = await Promise.all([
        prepare(this.store, ranking, signal),
        q.sort === 'title' ? this.store.root<number[]>('titles', signal) : null,
      ])
      return { lexicon, expression, ranking, prepared, titles }
    }
    const [{ cols, selected }, { lexicon, expression, ranking, prepared, titles }] = await Promise.all([
      filters,
      termsForQuery(),
    ])
    const scope = {
      editions: allowed.length,
      records: allowed.reduce((a, e) => a + e.records, 0),
      abstracts: allowed.reduce((a, e) => a + e.coverage.abstract, 0),
    }
    if (titles)
      ensure(
        Array.isArray(titles) && titles.length === records && titles.every(Number.isInteger),
        'titles',
      )
    signal?.throwIfAborted()
    const groups = expression.groups.length > 1 ? new Uint8Array(records) : undefined
    const { scores, terms, unmatched } = score(ranking, prepared, cols, groups)
    if (uniqueTitle !== undefined) {
      const atom = expression.groups[0]![0]!
      prepared.variants.set(atom, [{ words: atom.terms, expanded: false }])
    }
    const counts: Filters = {
        years: blank(),
        venues: blank(),
        tracks: blank(),
        topics: blank(),
        presentations: blank(),
      },
      order: number[] = []
    const checks = [...selected.entries()]
    loop: for (let n = single ?? 0; n < (single === undefined ? records : single + 1); n++) {
      if (
        scores[n]! < 0 ||
        !frozen[cols.edition[n]!] ||
        (q.with_abstract && !cols.abstract_words[n]) ||
        (exact === undefined && !q.include_inactive && inactive.has(cols.status[n]!))
      )
        continue
      let miss: Facet | undefined
      for (const [f, v] of checks)
        if (!v.has(cols[f][n]!)) {
          if (miss) continue loop
          miss = f
        }
      if (miss) {
        increment(counts[miss], cols[miss][n]!)
        continue
      }
      order.push(n)
      for (const f of facets) increment(counts[f], cols[f][n]!)
    }
    // Resolve only a manual miss. Once the source spelling is known, run the
    // ordinary title search so links, highlights, replay and export all agree.
    if (inBox && !q.explore && !order.length && single === undefined) {
      const name = scriptedName(/^title:"([^"]+)"$/.exec(q.q)?.[1] ?? q.q)
      if (name) {
        const titleQuery = (text: string) => ({ ...q, q: fieldPhrase('title', text) })
        const probe = await this.evaluate(titleQuery(name.parts), signal)
        if (probe.order.length && probe.order.length <= this.store.manifest.page_size) {
          const cards = await this.listCards(probe.order, probe.order.slice(0, 1), signal)
          const forms = new Set(cards.map((c) => name.spelling.exec(c.title)?.[0]))
          const [form] = forms
          if (form && forms.size === 1) return this.evaluate(titleQuery(form), signal)
        }
      }
    }
    const warnings: string[] = []
    if (exact !== undefined && !order.length) warnings.push('OUTSIDE_SCOPE')
    if (exact !== undefined && inactive.has(cols.status[exact]!)) warnings.push('INACTIVE')
    if (scope.abstracts < scope.records) warnings.push('LIMITED_ABSTRACT_COVERAGE')
    const expansions = Object.fromEntries(
      expression.groups
        .flat()
        .filter((a) => a.alias.length)
        .map((a) => [a.terms.join(' '), a.alias.join(' ')]),
    )
    if (Object.keys(expansions).length) warnings.push('EXPANDED')
    const dir = q.sort === 'oldest' ? 1 : -1,
      rank = q.sort === 'relevance'
    if (rank) promoteTitles(ranking, prepared, order, cols.title_words, scores)
    order.sort((a, b) =>
      titles
        ? titles[a]! - titles[b]! || a - b
        : (rank ? scores[b]! - scores[a]! : 0) || dir * (cols.years[a]! - cols.years[b]!) || a - b,
    )
    const result = {
      q,
      order,
      counts,
      warnings,
      scope,
      groups,
      ...(expression.exploration.length ? { terms, unmatched } : {}),
      ...(Object.keys(expansions).length ? { expansions } : {}),
      pattern: { expression, variants: prepared.variants, exact: exact !== undefined, lexicon },
    }
    this.last = { key, result }
    return result
  }
  // Each 32-paper detail block already contains the compact records. Fetch
  // only one representation per block. Subsequent visible rows reuse the
  // verified detail block for links, snippets and match offsets.
  private async listCards(indices: number[], priority: number[], signal?: AbortSignal): Promise<Card[]> {
    if (!priority.length) return this.store.rows('cards', indices, signal)
    const block = (n: number) => Math.floor(n / this.store.manifest.page_size)
    // A contiguous page of at most one block's length can touch just
    // two blocks. Reuse their details instead of also fetching the
    // complete card directory for the tail of the same page.
    const contiguous =
      indices.length <= this.store.manifest.page_size && indices.every((n, i) => n === indices[0]! + i)
    const primary = new Set((contiguous ? indices : priority).map(block))
    const front = indices.filter((n) => primary.has(block(n)))
    const rest = indices.filter((n) => !primary.has(block(n)))
    const [rows, compact] = await Promise.all([
      this.store
        .rows('details', front, signal)
        .then((items) => items.map(minimal))
        .catch(missingDetails)
        .then((items) => items ?? this.store.rows('cards', front, signal)),
      this.store.rows('cards', rest, signal),
    ])
    const byOrdinal = new Map(front.map((n, i) => [n, rows[i]!]))
    let i = 0
    return indices.map((n) => byOrdinal.get(n) ?? compact[i++]!)
  }
  private async hits(
    indices: number[],
    data: Card[],
    result: Results,
    signal?: AbortSignal,
  ): Promise<Hit[]> {
    const cols = await this.columns(signal)
    return data.map((card, i) => {
      const n = indices[i]!
      this.knownIDs.set(card.id, n)
      return {
        card,
        hasAbstract: !!cols.abstract_words[n],
        ...cardMarks(card, result.pattern, result.groups?.[n]),
      }
    })
  }
  async search(input: Poll, signal?: AbortSignal): Promise<Page> {
    const { anchor, omit, only, limit, offset } = input
    if (!Number.isInteger(offset) || offset < 0 || !Number.isInteger(limit) || limit < 1 || limit > 100)
      fail('INVALID_ARGUMENT', 'page')
    const q = queryFrom(input.q)
    // Browsing needs facets and the visible detail directory independently.
    // For text searches, determine whether anything matched before fetching rows.
    const [result, details] = await Promise.all([
      this.evaluate(q, signal, input.fromInput),
      !q.q && !q.author && input.firstVisible
        ? this.store.directory('details', signal).catch(missingDetails)
        : undefined,
    ])
    let order = result.order
    if (omit?.length) {
      const ignored = await this.idSet(omit, signal)
      order = order.filter((n) => !ignored.has(n))
    }
    if (only) {
      const selected = await this.idSet(only, signal)
      order = order.filter((n) => selected.has(n))
    }
    let position = -1
    if (typeof anchor === 'number') {
      if (!Number.isSafeInteger(anchor) || anchor < 0 || anchor >= order.length)
        fail('INVALID_ARGUMENT', 'position')
      position = anchor
    } else if (anchor) {
      const target = await this.resolve(anchor, signal)
      if (target !== undefined) position = order.indexOf(target)
    }
    const start =
      position >= 0
        ? Math.floor(position / limit) * limit
        : Math.min(offset, Math.max(0, Math.floor((order.length - 1) / limit) * limit))
    const indices = order.slice(start, start + limit)
    // On a direct link the item to read can be anywhere on the page. Its
    // verified detail also supplies its card, including for a single-ID query.
    const priority = position >= 0 ? [order[position]!] : indices.slice(0, input.firstVisible ?? 0)
    const data = await this.listCards(indices, details === null ? [] : priority, signal)
    const hits = await this.hits(indices, data, result, signal)
    const { expression } = result.pattern
    const { years } = await this.columns(signal)
    return {
      query: result.q,
      rankable: !!expression.author.length || expression.groups.some((g) => g.length > 0),
      multipleYears: order.some((n) => years[n] !== years[order[0]!]),
      total: order.length,
      publicTotal: result.order.length,
      scope: result.scope,
      facets: result.counts,
      warnings: result.warnings,
      ...(result.expansions ? { expansions: result.expansions } : {}),
      ...(result.terms ? { terms: result.terms, unmatched: result.unmatched ?? [] } : {}),
      hits,
      offset: start,
      limit,
      position: position < 0 ? null : position,
    }
  }
  async detail(id: string, query?: Query, signal?: AbortSignal): Promise<Detail> {
    const n = await this.resolve(id, signal)
    if (n === undefined) fail('NOT_FOUND')
    const [row] = await this.store.rows('details', [n], signal)
    ensure(row?.id === id, 'identity')
    const result = query ? await this.evaluate(queryFrom(query), signal) : null
    return {
      paper: row,
      ...(result && result.order.includes(n)
        ? explain(row, result.pattern)
        : { matches: [], abstractHits: [] }),
    }
  }
  async reviewHits(ids: string[], q: Query, signal?: AbortSignal) {
    // The verified subset has an explicit order independent of result rank.
    const result = await this.evaluate(queryFrom(q), signal)
    const ns = await pooled(ids, 8, (id) => this.resolve(id, signal))
    const valid = ns.filter((n) => n !== undefined)
    ensure(valid.length === ids.length, 'identity')
    return this.hits(valid, await this.store.rows('cards', valid, signal), result, signal)
  }
  async review(doc: Review, signal?: AbortSignal): Promise<Report> {
    if (doc.snapshot !== this.store.pin.snapshot) fail('SNAPSHOT_MISMATCH')
    const result = await this.evaluate(queryFrom(doc.query), signal)
    const out: Report = {
      count: result.order.length,
      matched: [],
      missing: [],
      duplicate: [],
      outside: [],
    }
    if (doc.selection === 'all') return out
    const unique = new Set<string>(),
      allowed = new Set(result.order)
    const ids = doc.ids || []
    const ord = await pooled(ids, 8, (k) => this.resolve(k, signal))
    ids.forEach((id, i) => {
      if (unique.has(id)) {
        out.duplicate.push(id)
        return
      }
      unique.add(id)
      const n = ord[i]
      if (n === undefined) out.missing.push(id)
      else if (!allowed.has(n)) out.outside.push(id)
      else out.matched.push(id)
    })
    return out
  }
  async exportPage(query: Query, offset: number, limit: number, signal?: AbortSignal) {
    const result = await this.evaluate(queryFrom(query), signal)
    const n = result.order.slice(offset, offset + limit)
    return { total: result.order.length, items: await this.store.rows('details', n, signal) }
  }
}

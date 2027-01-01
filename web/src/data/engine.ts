import { ensure, fail, minimal, CatalogFailure } from '../../../contracts/catalog.ts'
import type {
  Query,
  Filters,
  Scope,
  Poll,
  Page,
  Report,
  Review,
  Detail,
  Hit,
  Card,
  Paper,
} from '../../../contracts/catalog.ts'
import { queryFrom } from '../../../contracts/query.ts'
import { Core } from '../../../paperdata/reader/core.ts'
import { checkCard, checkPaper } from '../../../contracts/manifest.ts'
import { type Store } from '../../../paperdata/reader/snapshot.ts'

type Window = { only?: number[]; omit?: number[]; ordinal?: number; position?: number; clamp?: boolean }
type Results = {
  query: Query
  order: number[]
  scope: Scope
  facets: Filters
  warnings: string[]
  terms: string[]
  unmatched: string[]
  expansions: Record<string, string>
  total: number
  publicTotal: number
  offset: number
  rankable: boolean
  multipleYears: boolean
  position: number | null
  exact: boolean
}

// Cards have independently verified hashes. If full details are unavailable,
// keep titles usable and surface the error when the reader requests the paper.
function missingDetails(error: unknown) {
  if (error instanceof CatalogFailure && ['DATA_INCOMPLETE', 'INTEGRITY_FAILED'].includes(error.code))
    return null
  throw error
}

// One complete selection fits between membership verification and opening
// its cards. Each missing ID would otherwise revisit a lookup bucket.
const knownLimit = 5000

export class Engine {
  readonly store: Store
  readonly core: Promise<Core>
  private readonly knownIDs = new Map<string, number>()

  constructor(store: Store, module?: WebAssembly.Module) {
    this.store = store
    this.core = Core.open(store, module)
  }

  private remember(id: string, n: number) {
    this.knownIDs.delete(id)
    if (this.knownIDs.size >= knownLimit) this.knownIDs.delete(this.knownIDs.keys().next().value!)
    this.knownIDs.set(id, n)
  }

  private async resolve(ids: string[], signal?: AbortSignal) {
    const output = ids.map((id) => this.knownIDs.get(id))
    const missing = ids.flatMap((_, i) => (output[i] === undefined ? [i] : []))
    const core = await this.core
    for (let start = 0; start < missing.length; start += 5000) {
      const positions = missing.slice(start, start + 5000)
      const keys = positions.map((i) => 'id:' + ids[i])
      const result = await core.request<number[][]>({ op: 'lookup', keys }, signal)
      for (const [i, ordinals] of result.entries()) {
        if (ordinals.length > 1) fail('AMBIGUOUS_ID')
        const pos = positions[i]!
        const n = ordinals[0]
        if (n !== undefined) {
          this.remember(ids[pos]!, n)
          output[pos] = n
        }
      }
    }
    return output
  }

  private async window(input: Poll, signal?: AbortSignal) {
    const { only, omit, anchor } = input
    const w: Window = { clamp: true }
    if (typeof anchor === 'number') {
      if (!Number.isSafeInteger(anchor) || anchor < 0) fail('INVALID_ARGUMENT', 'position')
      w.position = anchor
    }
    if (only || omit?.length || typeof anchor === 'string') {
      const numbers = await this.resolve(
        [...(only ?? []), ...(omit ?? []), ...(typeof anchor === 'string' ? [anchor] : [])],
        signal,
      )
      const i = only?.length ?? 0
      const j = i + (omit?.length ?? 0)
      if (only) w.only = numbers.slice(0, i).filter((n) => n !== undefined)
      if (omit?.length) w.omit = numbers.slice(i, j).filter((n) => n !== undefined)
      if (numbers[j] !== undefined) w.ordinal = numbers[j]
    }
    return w
  }

  private async evaluate(input: Poll, signal?: AbortSignal): Promise<Results> {
    const core = await this.core
    const { q, offset, limit, fromInput } = input
    const [result] = await Promise.all([
      this.window(input, signal).then((window) =>
        core.request<Results>({ op: 'rank', query: q, input: fromInput, offset, limit, window }, signal),
      ),
      core.request({ op: 'prime', roles: ['facets'] }, signal),
    ])
    return result
  }

  private async papersAt(ns: number[], signal?: AbortSignal) {
    const items: Paper[] = []
    const core = await this.core
    for (let start = 0; start < ns.length; start += 100) {
      const ordinals = ns.slice(start, start + 100)
      const rows = await core.request<unknown[]>({ op: 'records', role: 'details', ordinals }, signal)
      ensure(rows.length === ordinals.length, 'details')
      for (const row of rows) {
        checkPaper(row)
        items.push(row)
      }
    }
    return items
  }

  // Each 32-paper detail block already contains the compact records. Fetch
  // only one representation per block. Subsequent visible rows reuse the
  // verified detail block for links, snippets and match offsets.
  private async listHits(
    indices: number[],
    priority: number[],
    query: Query,
    signal?: AbortSignal,
  ): Promise<Hit[]> {
    if (!priority.length) return this.hits('cards', indices, query, signal)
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
      this.hits('details', front, query, signal)
        .catch(missingDetails)
        .then((items) => items ?? this.hits('cards', front, query, signal)),
      this.hits('cards', rest, query, signal),
    ])
    const byOrdinal = new Map(front.map((n, i) => [n, rows[i]!]))
    let i = 0
    return indices.map((n) => byOrdinal.get(n) ?? compact[i++]!)
  }

  private async hits(role: 'cards' | 'details', indices: number[], query: Query, signal?: AbortSignal) {
    const core = await this.core
    const hits: Hit[] = []
    for (let i = 0; i < indices.length; i += 100) {
      const ordinals = indices.slice(i, i + 100)
      const rows = await core.request<(Omit<Hit, 'card'> & { paper: Card })[]>(
        { op: 'hits', role, query, ordinals, card: true, marks: true },
        signal,
      )
      ensure(rows.length === ordinals.length, role)
      rows.forEach(({ paper, hasAbstract, titleHits, topicHits, authorHits }, j) => {
        if (role === 'details') checkPaper(paper)
        else checkCard(paper)
        this.remember(paper.id, ordinals[j]!)
        hits.push({ card: minimal(paper), hasAbstract, titleHits, topicHits, authorHits })
      })
    }
    return hits
  }

  async search(input: Poll, signal?: AbortSignal): Promise<Page> {
    const { limit, offset } = input
    if (!Number.isInteger(offset) || offset < 0 || !Number.isInteger(limit) || limit < 1 || limit > 100)
      fail('INVALID_ARGUMENT', 'page')
    const q = queryFrom(input.q)
    const [result, details] = await Promise.all([
      this.evaluate({ ...input, q }, signal),
      !q.q && !q.author && input.firstVisible
        ? this.core
            .then((core) => core.request({ op: 'prime', roles: ['details'] }, signal))
            .catch(missingDetails)
        : undefined,
    ])
    const {
      query,
      order,
      position,
      total,
      publicTotal,
      scope,
      facets,
      warnings,
      rankable,
      multipleYears,
      expansions,
      terms,
      unmatched,
    } = result
    const priority =
      position !== null ? [order[position - result.offset]!] : order.slice(0, input.firstVisible ?? 0)
    const hits = await this.listHits(order, details === null ? [] : priority, query, signal)
    return {
      query,
      rankable,
      multipleYears,
      total,
      publicTotal,
      scope,
      facets,
      warnings,
      ...(Object.keys(expansions).length ? { expansions } : {}),
      ...(terms.length || unmatched.length ? { terms, unmatched } : {}),
      hits,
      offset: result.offset,
      limit,
      position,
    }
  }

  async papers(ids: string[], signal?: AbortSignal): Promise<Paper[]> {
    const ns = (await this.resolve(ids, signal)).filter((n) => n !== undefined)
    if (ns.length !== ids.length) fail('NOT_FOUND')
    const rows = await this.papersAt(ns, signal)
    ensure(
      rows.every((row, i) => row.id === ids[i]),
      'identity',
    )
    return rows
  }

  async detail(id: string, query?: Query, signal?: AbortSignal): Promise<Detail> {
    const [ordinal] = await this.resolve([id], signal)
    if (ordinal === undefined) fail('NOT_FOUND')
    if (query) {
      const core = await this.core
      const rank = await core.request<Results>(
        { op: 'rank', query: queryFrom(query), window: { ordinal }, limit: 1 },
        signal,
      )
      if (rank.position !== null) {
        const [hit] = await core.request<Detail[]>(
          { op: 'hits', role: 'details', query: rank.query, ordinals: [ordinal], marks: true },
          signal,
        )
        ensure(hit?.paper.id === id, 'identity')
        checkPaper(hit.paper)
        return { paper: hit.paper, matches: hit.matches, abstractHits: hit.abstractHits }
      }
    }
    const [paper] = await this.papersAt([ordinal], signal)
    ensure(paper?.id === id, 'identity')
    return { paper, matches: [], abstractHits: [] }
  }

  async reviewHits(ids: string[], q: Query, signal?: AbortSignal) {
    const query = queryFrom(q)
    const valid = (await this.resolve(ids, signal)).filter((n) => n !== undefined)
    ensure(valid.length === ids.length, 'identity')
    // A file can interleave thousands of papers from unrelated editions.
    // Load each card block together and return the submitted order.
    const order = valid.map((n, i) => ({ n, i })).sort((a, b) => a.n - b.n)
    const cards = await this.hits(
      'cards',
      order.map(({ n }) => n),
      query,
      signal,
    )
    const hits: Hit[] = []
    order.forEach(({ i }, j) => {
      const hit = cards[j]!
      ensure(hit.card.id === ids[i], 'identity')
      hits[i] = hit
    })
    return hits
  }

  async review(doc: Review, signal?: AbortSignal): Promise<Report> {
    if (doc.snapshot !== this.store.pin.snapshot) fail('SNAPSHOT_MISMATCH')
    if ((doc.selection === 'selected') !== Array.isArray(doc.ids)) fail('INVALID_REVIEW')
    const core = await this.core
    const { count, matched, missing, duplicate, outside, ordinals } = await core.request<
      Report & { ordinals: number[] }
    >({ op: 'review', query: queryFrom(doc.query), ids: doc.ids }, signal)
    ensure(matched.length === ordinals.length, 'identity')
    for (let i = 0; i < Math.min(matched.length, knownLimit); i++)
      this.remember(matched[i]!, ordinals[i]!)
    return { count, matched, missing, duplicate, outside }
  }

  async exportPage(query: Query, offset: number, limit: number, signal?: AbortSignal) {
    const result = await (
      await this.core
    ).request<Results>({ op: 'rank', query: queryFrom(query), offset, limit }, signal)
    return { total: result.total, items: await this.papersAt(result.order, signal) }
  }
}

import type { Query, Review } from '../../../contracts/catalog.ts'
import { CONTRACT, fail, isObject, isPin, isId, facets } from '../../../contracts/catalog.ts'
import { queryFrom, wireQuery } from '../../../contracts/query.ts'

function encoded(v: string) {
  return encodeURIComponent(v)
    .replace(/%20/g, '+')
    .replace(/[!'()*]/g, (ch) => '%' + ch.charCodeAt(0).toString(16).toUpperCase())
}
export function searchPath(snapshot: string, q: Query, paper?: string): string {
  const pairs: string[] = []
  const add = (k: string, v: string | number) => pairs.push(k + '=' + encoded(String(v)))
  add('s', snapshot)
  if (q.q) add('q', q.q)
  for (const name of ['editions', ...facets] as const)
    for (const item of q[name]) add(name.slice(0, -1), item)
  if (q.author) add('author', q.author)
  if (q.sort !== 'relevance') add('sort', q.sort)
  if (q.expand) add('expand', 1)
  if (q.explore) add('explore', 1)
  if (q.include_inactive) add('include_inactive', 1)
  if (q.with_abstract) add('with_abstract', 1)
  if (paper) add('paper', paper)
  return '/#/search?' + pairs.join('&')
}
export function parseSearch(params: URLSearchParams) {
  const input: Record<string, unknown> = {}
  for (const key of new Set(params.keys())) {
    const values = params.getAll(key)
    if (['edition', 'venue', 'year', 'track', 'topic', 'presentation'].includes(key)) {
      input[key + 's'] =
        key === 'year' ? values.map((v) => (/^\d{4}$/.test(v) ? Number(v) : NaN)) : values
      continue
    }
    if (values.length !== 1) fail('INVALID_QUERY', 'repeated_key')
    const value = values[0]!
    if (['author', 'sort', 'q'].includes(key)) input[key] = value
    else if (
      key === 'include_inactive' ||
      key === 'expand' ||
      key === 'explore' ||
      key === 'with_abstract'
    ) {
      if (!['0', '1'].includes(value)) fail('INVALID_QUERY', 'invalid_flag')
      input[key] = value === '1'
    } else if (!['s', 'paper', 'page'].includes(key)) fail('INVALID_QUERY', 'unknown_field')
  }
  const pin = params.get('s'),
    paper = params.get('paper')
  if (pin !== null && !isPin(pin)) fail('INVALID_QUERY', 'invalid_snapshot')
  if (paper !== null && !isId(paper)) fail('INVALID_QUERY', 'invalid_identifier')
  const page = Number(params.get('page') ?? 1)
  if (!Number.isSafeInteger(page) || page < 1 || page > 1000000) fail('INVALID_QUERY', 'page')
  return { q: queryFrom(input), pin, paper, page }
}
const allowed = new Set([
  'kind',
  'contract',
  'snapshot',
  'query',
  'selection',
  'created_at',
  'ids',
  'reason',
])
export function parseReview(data: unknown): Review {
  if (
    !isObject(data) ||
    Object.keys(data).some((k) => !allowed.has(k)) ||
    data.kind !== 'review' ||
    data.contract !== CONTRACT ||
    !isPin(data.snapshot) ||
    typeof data.created_at !== 'string' ||
    !Number.isFinite(Date.parse(data.created_at)) ||
    !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$/.test(data.created_at) ||
    (data.selection !== 'all' && data.selection !== 'selected')
  )
    return fail('INVALID_REVIEW')
  const doc: Review = {
    kind: 'review',
    contract: CONTRACT,
    snapshot: data.snapshot,
    selection: data.selection,
    query: wireQuery(queryFrom(data.query)),
    created_at: data.created_at,
  }
  if (data.selection === 'all') {
    if ('ids' in data) fail('INVALID_REVIEW')
  } else {
    if (
      !Array.isArray(data.ids) ||
      data.ids.length < 1 ||
      data.ids.length > 5000 ||
      !data.ids.every(isId)
    )
      return fail('INVALID_REVIEW')
    doc.ids = data.ids
  }
  if ('reason' in data) {
    if (typeof data.reason !== 'string' || [...data.reason].length > 512) fail('INVALID_REVIEW')
    doc.reason = data.reason
  }
  return doc
}
export function review(snapshot: string, query: Query, ids?: string[]): Review {
  return parseReview({
    kind: 'review',
    contract: CONTRACT,
    snapshot,
    query: wireQuery(query),
    selection: ids ? 'selected' : 'all',
    created_at: new Date().toISOString(),
    ...(ids ? { ids } : {}),
  })
}

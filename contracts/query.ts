import { compareUnicode, facets, fail, isObject, sorts } from './catalog.ts'
import type { Query, Sort, WireQuery } from './catalog.ts'

export function emptyQuery(): Query {
  return {
    q: '',
    editions: [],
    venues: [],
    years: [],
    tracks: [],
    topics: [],
    presentations: [],
    author: '',
    sort: 'relevance',
    expand: false,
    explore: false,
    include_inactive: false,
    with_abstract: false,
  }
}
const filterFields = ['editions', 'venues', 'years', 'tracks', 'topics', 'presentations'] as const
const invalid = (why: string): never => fail('INVALID_QUERY', why)
const trim = (value: string) => value.replace(/[\ufeff\x85]/g, ' ').trim()
const cleanText = (t: unknown, n: number): string => {
  if (
    typeof t !== 'string' ||
    Array.from(t).length > n ||
    /[\x00-\x08\v\f\x0e-\x1f\ud800-\udfff]/u.test(t)
  )
    return invalid('invalid_text')
  return trim(t)
}
function filterList(key: string, v: unknown): unknown[] {
  if (!Array.isArray(v) || v.length > 128) return invalid('invalid_filter:' + key)
  return [...new Set(v)]
}
export function queryFrom(raw: unknown): Query {
  const q = emptyQuery()
  if (!isObject(raw) || Object.keys(raw).some((k) => !Object.hasOwn(q, k)))
    return invalid('unknown_field')
  if ('q' in raw) q.q = cleanText(raw.q, 512)
  if ('author' in raw) q.author = cleanText(raw.author, 160)
  for (const key of filterFields) {
    if (!(key in raw)) continue
    if (key === 'years') {
      q.years = filterList(key, raw[key])
        .map((v) =>
          typeof v === 'number' && Number.isInteger(v) && v >= 1900 && v <= 2200
            ? v
            : invalid('invalid_filter:years'),
        )
        .sort((a, b) => a - b)
      continue
    }
    const values = filterList(key, raw[key]).map((v) => {
      if (
        typeof v !== 'string' ||
        !v ||
        Array.from(v).length > 512 ||
        /[\u0000-\u001f\ud800-\udfff]/u.test(v)
      )
        return invalid('invalid_filter:' + key)
      if (key === 'venues' || key === 'editions') {
        const slug = v.toLowerCase().replaceAll(' ', '')
        return slug || invalid('invalid_filter:' + key)
      }
      return v
    })
    q[key] = [...new Set(values)].sort(compareUnicode)
  }
  if ('sort' in raw) {
    if (!sorts.includes(raw.sort as Sort)) return invalid('invalid_option')
    q.sort = raw.sort as Sort
  }
  for (const k of ['expand', 'explore', 'include_inactive', 'with_abstract'] as const)
    if (k in raw) {
      const value = raw[k]
      if (typeof value !== 'boolean') return invalid('invalid_option')
      q[k] = value
    }
  return q
}
export function wireQuery(q: Query): WireQuery {
  const w: WireQuery = { q: q.q, editions: q.editions, sort: q.sort, expand: q.expand }
  for (const k of facets) if (q[k].length) Object.assign(w, { [k]: q[k] })
  if (q.author) w.author = q.author
  if (q.explore) w.explore = true
  if (q.include_inactive) w.include_inactive = true
  if (q.with_abstract) w.with_abstract = true
  return w
}

export function fieldPhrase(field: 'title' | 'abstract', value: string) {
  const literal = value.replace(/[\s"]+/gu, ' ').trim()
  return `${field}:"${literal}"`
}

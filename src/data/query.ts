import { compareUnicode, facets, fail, isObject, known, searchFields, sorts } from './types.ts'
import type { Lexicon, Query, Sort, WireQuery } from './types.ts'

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

export const PAPER_ID = /^([A-Za-z][a-zA-Z0-9]{1,15})-(\d{4})-([A-Za-z0-9_-][\w.-]*)$/
const forum = /^[-_A-Za-z0-9]{8,14}$/
const doi = /^10\.\d{4,9}\/[^\s<>\x00-\x1f\x7f-\x9f]+$/u
const arxiv = /^[0-9]{2}(?:0[1-9]|1[0-2])\.[0-9]{4,5}(?:v[1-9][0-9]*)?$/
// Generic links only address the local index. The snapshot determines which hosts match.
const publicHost = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$/
export function identifier(text: string): { key: string; optional: boolean } | null {
  const target = (key: string, optional = false) => ({ key, optional })
  text = trim(text)
  const id = text.match(PAPER_ID)
  if (id) return target('id:' + id[1]!.toLowerCase() + '-' + id[2] + '-' + id[3])
  if (/^[a-z][a-z0-9]{1,15}-\d{4}-/i.test(text)) return invalid('invalid_identifier')
  if (/^(doi\s*:|10\.\d{4,})/i.test(text)) {
    const d = text.replace(/^doi\s*:\s*/i, '')
    return doi.test(d) ? target('doi:' + d.toLowerCase()) : invalid('invalid_doi')
  }
  if (/^arxiv:/i.test(text)) {
    const code = text.slice(text.indexOf(':') + 1).trim()
    return arxiv.test(code) ? target('arxiv:' + code) : invalid('invalid_identifier')
  }
  if (/^openreview:/i.test(text)) {
    const f = text.slice(text.indexOf(':') + 1).trim()
    return forum.test(f) ? target('or:' + f) : invalid('invalid_identifier')
  }
  if (/^(?:[a-z]+:\/\/|(?:dx\.)?doi\.org\/|openreview\.net\/|arxiv\.org\/)/i.test(text)) {
    // Do not let URL resolve a dot segment into another paper's path.
    const raw = text.includes('://') ? text : 'https://' + text
    const link = /^https?:\/\/([a-z0-9.-]+)(\/[^?#]*)(?:\?([^#]+))?$/i.exec(raw)
    if (!link) return invalid('invalid_link')
    const host = link[1]!.toLowerCase()
    const query = link[3] ?? ''
    let path: string, code: string
    try {
      path = decodeURIComponent(link[2]!)
      code = query.startsWith('id=') ? decodeURIComponent(query.slice(3)) : ''
    } catch {
      return invalid('invalid_link')
    }
    if (
      /[\s\\\x00-\x1f\x7f-\x9f]/u.test(path) ||
      path.split('/').some((part) => part === '.' || part === '..')
    )
      return invalid('invalid_link')
    if (host === 'openreview.net' && (path === '/pdf' || path === '/forum') && forum.test(code))
      return target('or:' + code)
    if (query || host === 'openreview.net') return invalid('invalid_link')
    if (host === 'doi.org' || host === 'dx.doi.org')
      return doi.test(path.slice(1))
        ? target('doi:' + path.slice(1).toLowerCase())
        : invalid('invalid_link')
    if (host === 'arxiv.org') {
      const ref = /^\/(abs|pdf)\/([^/]+)\/?$/.exec(path)
      if (!ref) return invalid('invalid_link')
      const code = ref[1] === 'pdf' ? ref[2]!.replace(/\.pdf$/, '') : ref[2]!
      return arxiv.test(code) ? target('arxiv:' + code) : invalid('invalid_link')
    }
    if (host === 'dblp.org' && path.startsWith('/rec/')) path = path.replace(/\.html$/, '')
    if (host.length <= 253 && publicHost.test(host) && path.replaceAll('/', ''))
      return target('url:' + host + path.replace(/\/+$/, ''))
    return invalid('invalid_link')
  }
  return forum.test(text) ? target('or:' + text, true) : null
}

export type Atom = {
  terms: string[]
  fields: number
  prefix: boolean
  alias: string[]
  inflection: string
  support?: string[][]
}
export type Expression = {
  groups: Atom[][]
  negative: Atom[]
  author: string[][]
  exploration: string[]
}
const tokenRE =
  /[\p{L}\p{Nl}\p{No}]\*(?![\p{L}\p{N}])|[\p{L}\p{N}][\p{L}\p{N}\u0300-\u036f]*(?:(?:\+\+|#)(?![\p{L}\p{N}]))?/gu
const fold = (ch: string, lex: Lexicon) => known(lex.exceptions, ch) ?? ch.toLowerCase()
export function normalize(x: string, lex: Lexicon) {
  return Array.from(x.normalize('NFKC'), (ch) => fold(ch, lex)).join('')
}
const token = (s: string, lex: Lexicon) => known(lex.greek, s) ?? known(lex.forms, s) ?? s
export function words(x: string, lex: Lexicon) {
  return (normalize(x, lex).match(tokenRE) ?? []).map((t) => token(t, lex))
}
export type Token = { s: string; start: number; end: number }
export function spans(value: string, lex: Lexicon): Token[] {
  if (!value) return []
  if (/^[\x00-\x7f]+$/.test(value))
    return [...value.toLowerCase().matchAll(tokenRE)].map((m) => ({
      s: token(m[0], lex),
      start: m.index,
      end: m.index + m[0].length,
    }))
  // The original and NFKC forms share NFKD coordinates. Map folded
  // UTF-16 boundaries back to scalar offsets, including compositions.
  const original: number[] = [],
    start: number[] = [],
    end: number[] = []
  let index = 0
  for (const ch of value) {
    for (const _ of ch.normalize('NFKD')) original.push(index)
    index++
  }
  let offset = 0,
    norm = ''
  for (const ch of value.normalize('NFKC')) {
    const part = fold(ch, lex)
    const next = offset + Array.from(ch.normalize('NFKD')).length
    for (let j = 0; j < part.length; j++) {
      start.push(original[offset]!)
      end.push(original[next - 1]! + 1)
    }
    offset = next
    norm += part
  }
  return [...norm.matchAll(tokenRE)].map((m) => ({
    s: token(m[0], lex),
    start: start[m.index]!,
    end: end[m.index + m[0].length - 1]!,
  }))
}
export function titleCandidate(q: Query, pasted = false): string | undefined {
  const value = q.q
  if (!value || q.explore) return
  const quoted = /^title:"([^"]+)"$/u.exec(value)
  if (quoted) return quoted[1]
  if (!/\s/u.test(value) || /(?:^|\s)-?(?:title|abstract|topic|author):/u.test(value)) return
  // Ordinary keyword queries stay broad. A known literal can disambiguate
  // punctuation, a query operator or a long title.
  if (
    pasted ||
    value.split(/\s+/u).length > 24 ||
    /[:()"*]|(?:^|\s)(?:-|(?:OR|[^\p{L}\p{N}_\s]+)(?:\s|$))/u.test(value)
  )
    return value
}

// A printed model name can straddle a TeX run. The spaced form is
// only a probe for the existing positional index, never proof of a name.
export function scriptedName(value: string) {
  const compact = value.normalize('NFKC')
  // Leave room for the longest marked-up name and its title:"..." wrapper.
  if (compact.length > 495) return
  const parts = /^([0-9]*[a-z]+)([0-9]+)([a-z]*)$/i.exec(compact)
  if (!parts) return
  const [, prefix = '', number = '', suffix = ''] = parts
  if (prefix.length === 1 && !suffix) return
  const upper = /[⁰¹²³⁴⁵⁶⁷⁸⁹]/.test(value)
  const lower = /[₀-₉]/.test(value)
  if (upper && lower) return
  const sign = upper ? '\\^' : lower ? '_' : '[\\^_]'
  const group = '\\{' + number + '\\}'
  const digits = sign + (number.length === 1 ? '(?:' + group + '|' + number + ')' : group)
  const index = '(?:' + digits + '|\\{' + digits + '\\})'
  const inline = (body: string) => '(?:\\$' + body + '\\$|\\\\\\(' + body + '\\\\\\))'
  const marked = [inline(prefix + index), prefix + inline(index), prefix + index]
  const spelling = new RegExp(
    '(?<![\\p{L}\\p{N}$\\\\])(?:' + marked.join('|') + ')' + suffix + '(?![\\p{L}\\p{N}$])',
    'iu',
  )
  return { parts: [prefix, number, suffix].filter(Boolean).join(' '), spelling, prefix, number, suffix }
}

export function fieldPhrase(field: 'title' | 'abstract', value: string) {
  const literal = value.replace(/[\s"]+/gu, ' ').trim()
  return `${field}:"${literal}"`
}

export function parse(q: Query, lex: Lexicon, exact = false, literal?: string): Expression {
  const value = exact ? '' : q.q
  const author = [...new Set(words(q.author, lex))].map((word) => [
    word,
    ...(known(lex.author_spellings, word) ?? []),
  ])
  if (q.author && (author.length < 1 || author.length > 24)) return invalid('invalid_author')
  if (literal)
    return {
      groups: [[{ terms: words(literal, lex), fields: 1, prefix: false, alias: [], inflection: '' }]],
      negative: [],
      author,
      exploration: [],
    }
  if (q.explore && value) {
    const exploration = words(value, lex)
    const content = [...new Set(exploration)].filter((word) => !lex.stop.includes(word))
    if (!content.length) return invalid('no_tokens')
    if (content.length > 48) return invalid('too_many_atoms')
    const atoms = content.map((word) => {
      const inflection = known(lex.inflections, word) ?? ''
      return {
        terms: [word],
        fields: 7,
        prefix: false,
        inflection,
        support:
          content.length > 1
            ? (known(lex.related, word)?.map((term) => {
                const other = known(lex.inflections, term)
                return other ? [term, other] : [term]
              }) ?? [])
            : [],
        alias: q.expand ? (known(lex.aliases, word) ?? known(lex.aliases, inflection) ?? []) : [],
      }
    })
    return { groups: [atoms], negative: [], author, exploration }
  }
  const atoms = new Map<string, Atom>()
  const groups: Atom[][] = [[]],
    negative: Atom[] = []
  const re = /(-?)(?:([A-Za-z]+):)?(?:"([^"]*)"|([^\s"]+))(?=$|\s)/uy
  let i = 0,
    count = 0
  while (i < value.length) {
    if (/\s/u.test(value[i]!)) {
      i++
      continue
    }
    re.lastIndex = i
    const m = re.exec(value)
    if (!m) return invalid('syntax')
    i = re.lastIndex
    if (m[0] === 'OR') {
      if (!groups.at(-1)!.length || groups.length >= 8) return invalid('or_group')
      groups.push([])
      continue
    }
    const [, neg, label, quote, plain] = m
    const f = label ? searchFields.findIndex((k) => k === label) : null
    if (f === -1) return invalid('field')
    const text = (plain ?? quote)!
    if (plain !== undefined && /[():]/.test(text)) return invalid('unsupported_syntax')
    const terms = words(text, lex)
    const prefix =
      plain !== undefined && text.split('*').length - 1 > terms.filter((t) => t.endsWith('*')).length
    if (!terms.length) return invalid('no_tokens')
    if (
      prefix &&
      (plain === undefined ||
        text.indexOf('*') !== text.length - 1 ||
        terms.length !== 1 ||
        [...terms[0]!].length < 3)
    )
      return invalid('prefix')
    if (++count > 24) return invalid('too_many_atoms')
    const alias =
      q.expand && terms.length === 1 && !neg && !prefix && quote === undefined && f !== 3
        ? (known(lex.aliases, terms[0]!) ?? [])
        : []
    const atom: Atom = { terms, fields: f === null ? 15 : 1 << f, prefix, alias, inflection: '' }
    const key = JSON.stringify(atom)
    // Keep the original order for title and phrase checks. Repetitions
    // share the same atom so their frequency never inflates the score.
    const item = atoms.get(key) ?? atom
    atoms.set(key, item)
    const dest = neg ? negative : groups.at(-1)!
    dest.push(item)
  }
  if (groups.length > 1 && !groups.at(-1)!.length) return invalid('or_group')
  if (negative.length && !groups[0]!.length && !q.venues.length && !q.editions.length && !q.years.length)
    return invalid('exclusion_needs_scope')
  return { groups, negative, author, exploration: [] }
}

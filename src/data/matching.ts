import { compareUnicode, ensure, fail, isObject, known, searchFields } from './types.ts'
import type { Card, CardMarks, Detail, Lexicon, Match, Paper } from './types.ts'
import type { Store } from './snapshot.ts'
import { pooled } from './snapshot.ts'
import { spans } from './query.ts'
import type { Atom, Expression, Token } from './query.ts'

type Variant = { words: string[]; expanded: boolean }
export type Variants = Map<Atom, Variant[]>
export type Prepared = { variants: Variants; positions: Map<string, Float64Array> }

export async function prepare(store: Store, expr: Expression, signal?: AbortSignal): Promise<Prepared> {
  const atoms = [...expr.groups.flat(), ...expr.negative]
  const variants: Variants = new Map()
  const positions = new Map<string, Float64Array>()
  if (!atoms.length && !expr.author.length) return { variants, positions }
  const index = await store.directory('postings', signal)
  const wanted = new Set(expr.author)
  const prefixes = new Map<string, Set<string>>()
  for (const atom of atoms) {
    if (atom.prefix) {
      prefixes.set(atom.terms[0]!, new Set())
      continue
    }
    const variantsForAtom = [{ words: atom.terms, expanded: false }]
    if (atom.alias.length) variantsForAtom.push({ words: atom.alias, expanded: true })
    variants.set(atom, variantsForAtom)
    for (const w of [...atom.terms, ...atom.alias]) wanted.add(w)
  }
  const covers = (w: string, lo: string, hi: string) =>
    compareUnicode(w, lo) >= 0 && compareUnicode(w, hi) <= 0
  const subset = index.filter((x) => {
    const lo = x.first!,
      hi = x.last!
    for (const w of wanted) if (covers(w, lo, hi)) return true
    for (const prefix of prefixes.keys())
      if (lo.startsWith(prefix) || covers(prefix, lo, hi)) return true
    return false
  })
  const deltas = new Map<string, number[][]>()
  // Preserve directory order when the same posting list spans multiple files.
  for (let offset = 0; offset < subset.length; offset += 5) {
    const chunks = await pooled(subset.slice(offset, offset + 5), 5, (e) => store.read(e, signal))
    for (const chunk of chunks) {
      ensure(isObject(chunk), 'posting block')
      if (prefixes.size)
        for (const k of Object.keys(chunk)) {
          for (const [prefix, terms] of prefixes) {
            if (k.startsWith(prefix)) {
              terms.add(k)
              wanted.add(k)
              if (terms.size > 32) fail('INVALID_QUERY', 'too_many_prefix_terms')
            }
          }
        }
      for (const w of wanted) {
        const list = known(chunk, w)
        if (list === undefined) continue
        ensure(Array.isArray(list) && list.length > 0, 'postings')
        if (!deltas.has(w)) deltas.set(w, [])
        deltas.get(w)!.push(list)
      }
    }
  }
  for (const atom of atoms)
    if (atom.prefix)
      variants.set(
        atom,
        [...prefixes.get(atom.terms[0]!)!].map((w) => ({ words: [w], expanded: false })),
      )
  for (const word of wanted) {
    const lists = deltas.get(word) ?? [],
      n = lists.reduce((sum, d) => sum + d.length, 0)
    const p = new Float64Array(n)
    let k = 0,
      previous = -1
    for (const list of lists) {
      let value = 0
      for (const delta of list) {
        value += delta
        ensure(
          Number.isSafeInteger(delta) &&
            delta >= 0 &&
            value > previous &&
            value < store.manifest.records * 65536,
          'postings',
        )
        p[k++] = value
        previous = value
      }
    }
    positions.set(word, p)
  }
  return { positions, variants }
}

const weight = [6, 1, 2, 2]
const baseScore = Array.from(
  { length: 32 },
  (_, mask) =>
    weight.reduce((sum, w, i) => sum + (mask & (1 << i) ? 100 * w : 0), 0) + (mask & 16 ? 5 : 0),
)
function computeVariant(
  words: string[],
  field: number | null,
  posts: Prepared['positions'],
  n: number,
): Uint8Array {
  const lists = words.map((w) => posts.get(w)!)
  let pivot = 0
  for (let i = 1; i < lists.length; i++) if (lists[i]!.length < lists[pivot]!.length) pivot = i
  const checks = lists
    .map((array, i) => ({ array, i, at: 0 }))
    .filter((x) => x.i !== pivot)
    .sort((a, b) => a.array.length - b.array.length)
  const masks = new Uint8Array(n)
  // Packed offsets exceed 2^32 on the full corpus. Keep arithmetic in Number.
  outer: for (const p of lists[pivot]!) {
    const head = p - pivot,
      local = head % 65536,
      f = Math.floor(local / 16384),
      pos = local % 16384
    if (
      head < 0 ||
      (field !== null && f !== field) ||
      pos + lists.length > 16384 ||
      (f === 3 && (pos % 32) + lists.length > 32)
    )
      continue
    for (const check of checks) {
      const need = head + check.i
      while (check.at < check.array.length && check.array[check.at]! < need) check.at++
      if (check.array[check.at] !== need) continue outer
    }
    const doc = Math.floor(head / 65536)
    masks[doc] = masks[doc]! | (1 << f) | (local === 0 ? 16 : 0)
  }
  return masks
}
function atomScores(atom: Atom, b: Prepared, n: number) {
  const scores = new Uint16Array(n)
  for (const alt of b.variants.get(atom)!) {
    const mask = computeVariant(alt.words, atom.field, b.positions, n)
    for (let i = 0; i < n; i++) {
      const code = mask[i]!
      if (code) scores[i] = Math.max(scores[i]!, baseScore[code]! + (alt.expanded ? 0 : 10))
    }
  }
  return scores
}
// Only the original terms can constitute a whole title. The length column
// rules out longer titles without fetching a card for each candidate.
export function promoteTitles(
  expr: Expression,
  prepared: Prepared,
  order: number[],
  lengths: number[],
  scores: Int32Array,
) {
  if (expr.groups.length !== 1 || expr.negative.length) return
  const group = expr.groups[0]!
  if (group.some((a) => a.prefix || (a.field !== null && a.field !== 0))) return
  const terms = group.flatMap((a) => a.terms)
  if (terms.length < 2 || !order.some((n) => lengths[n] === terms.length)) return
  const hits = computeVariant(terms, 0, prepared.positions, lengths.length)
  for (const n of order) {
    if (lengths[n] === terms.length && hits[n]! & 16) scores[n] = 32768
  }
}
function sameAuthor(words: string[], b: Prepared) {
  const signed = words.map((w) => b.positions.get(w)!).sort((a, c) => a.length - c.length)
  const people = new Set<number>()
  for (const p of signed[0]!) if (p % 65536 >= 49152) people.add(Math.floor(p / 32))
  for (const list of signed.slice(1)) {
    const next = new Set<number>()
    for (const p of list)
      if (p % 65536 >= 49152 && people.has(Math.floor(p / 32))) next.add(Math.floor(p / 32))
    for (const s of people) if (!next.has(s)) people.delete(s)
  }
  return new Set(Array.from(people, (s) => Math.floor(s / 2048)))
}
export function score(expr: Expression, b: Prepared, n: number, groups?: Uint8Array) {
  const result = new Int32Array(n)
  if (expr.groups[0]!.length) {
    result.fill(-1)
    for (const [index, group] of expr.groups.entries()) {
      const partial = new Int32Array(n)
      for (const atom of group) {
        const part = atomScores(atom, b, n)
        for (let i = 0; i < n; i++)
          partial[i] = part[i] && partial[i]! >= 0 ? partial[i]! + part[i]! : -1
      }
      for (let i = 0; i < n; i++) {
        result[i] = Math.max(result[i]!, partial[i]!)
        // The query grammar allows at most eight OR groups. A partial match
        // in an unsuccessful group is not a reason to mark a search result.
        if (groups && partial[i]! >= 0) groups[i] = groups[i]! | (1 << index)
      }
    }
  }
  if (expr.author.length) {
    const allowed = sameAuthor(expr.author, b)
    for (let i = 0; i < n; i++) if (!allowed.has(i)) result[i] = -1
  }
  for (const atom of expr.negative) {
    const excluded = atomScores(atom, b, n)
    for (let i = 0; i < n; i++) if (excluded[i]) result[i] = -1
  }
  return result
}
type FieldValue = { value: string; tokens: Token[]; author?: number | undefined }
function* occurrences(s: FieldValue, alt: Variant, field: Match['field']): Generator<Match> {
  let chars: string[] | undefined
  for (let pos = 0; pos < s.tokens.length; pos++) {
    if (s.tokens[pos]!.s !== alt.words[0] || !alt.words.every((w, k) => s.tokens[pos + k]?.s === w))
      continue
    const start = s.tokens[pos]!.start,
      end = s.tokens[pos + alt.words.length - 1]!.end
    chars ??= Array.from(s.value)
    const hit: Match = {
      field,
      term: alt.words.join(' '),
      expanded: alt.expanded,
      start,
      end,
      text: chars.slice(start, end).join(''),
    }
    if (s.author !== undefined) hit.author_index = s.author
    yield hit
  }
}
// SDK evidence contains the first occurrence per term and field.
function findMatch(s: FieldValue, alt: Variant, field: Match['field']): Match | undefined {
  return occurrences(s, alt, field).next().value
}
export type Pattern = { expression: Expression; variants: Variants; exact: boolean; lexicon: Lexicon }
// Compute marks from the compact card, including in split view where the
// abstract may never be loaded. Only mark authors satisfying the name filter.
export function cardMarks(
  card: Pick<Card, 'title' | 'authors' | 'topic'>,
  pattern: Pattern,
  groups = 1,
): CardMarks {
  const { expression, variants, lexicon } = pattern
  if (!expression.groups[0]?.length && !expression.author.length)
    return { titleHits: [], authorHits: [], topicHits: [] }
  const atoms = expression.groups.flatMap((group, i) => (groups & (1 << i) ? group : []))
  function hits(value: string | null, field: 'title' | 'topic' | 'author', author?: number) {
    const name = field === 'author' ? expression.author : []
    const index = searchFields.indexOf(field)
    const relevant = atoms.filter((a) => a.field === null || a.field === index)
    if (!value || (!relevant.length && !name.length)) return []
    const source = { value, tokens: spans(value, lexicon), author }
    const out: Match[] = []
    for (const atom of relevant) {
      for (const alt of variants.get(atom)!) out.push(...occurrences(source, alt, field))
    }
    if (name.length && name.every((w) => source.tokens.some((token) => token.s === w))) {
      for (const word of name)
        out.push(...occurrences(source, { words: [word], expanded: false }, field))
    }
    return out
  }
  return {
    titleHits: hits(card.title, 'title'),
    topicHits: hits(card.topic, 'topic'),
    authorHits: card.authors.flatMap((a, i) => hits(a, 'author', i)),
  }
}
export function explain(
  p: Pick<Paper, 'id' | 'title' | 'abstract' | 'topic' | 'authors'>,
  pattern: Pattern,
): Pick<Detail, 'matches' | 'abstractHits'> {
  const abstractHits: Match[] = []
  if (pattern.exact) return { matches: [{ field: 'identifier', term: p.id }], abstractHits }
  const { expression, variants, lexicon } = pattern
  if (!expression.groups[0]?.length && !expression.author.length) return { matches: [], abstractHits }
  const parse = (value: string) => ({ value, tokens: spans(value, lexicon) })
  const byAuthor = p.authors.map((v, i) => ({ ...parse(v), author: i }))
  const fields: FieldValue[][] = [
    [parse(p.title)],
    [parse(p.abstract || '')],
    [parse(p.topic || '')],
    byAuthor,
  ]
  const out: Match[] = []
  const seen = new Set<string>()
  groups: for (const group of expression.groups) {
    const block: Match[] = []
    const repeated = new Map<Match, Match[]>()
    for (const atom of group) {
      const size = block.length
      for (const alt of variants.get(atom)!) {
        for (const [index, sources] of fields.entries()) {
          if (atom.field !== null && atom.field !== index) continue
          for (const source of sources) {
            const all = occurrences(source, alt, searchFields[index]!)
            const m = all.next().value
            if (m) {
              block.push(m)
              if (m.field === 'abstract') repeated.set(m, [m, ...all])
              break
            }
          }
        }
      }
      if (block.length === size) continue groups
    }
    for (const m of block) {
      const key = JSON.stringify(m)
      if (!seen.has(key)) {
        out.push(m)
        if (m.field === 'abstract') abstractHits.push(...repeated.get(m)!)
        seen.add(key)
      }
    }
  }
  if (expression.author.length) {
    const a = byAuthor.find((s) => expression.author.every((t) => s.tokens.some((tok) => tok.s === t)))
    if (a)
      for (const word of expression.author)
        out.push(findMatch(a, { words: [word], expanded: false }, 'author')!)
  }
  return { matches: out, abstractHits }
}

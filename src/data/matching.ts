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
  const atoms = [...new Set([...expr.groups.flat(), ...expr.negative])]
  const variants: Variants = new Map()
  const positions = new Map<string, Float64Array>()
  if (!atoms.length && !expr.author.length) return { variants, positions }
  const index = await store.directory('postings', signal)
  const wanted = new Set(expr.author.flat())
  const prefixes = new Map<string, Set<string>>()
  for (const atom of atoms) {
    if (atom.prefix) {
      prefixes.set(atom.terms[0]!, new Set())
      continue
    }
    const variantsForAtom = [{ words: atom.terms, expanded: false }]
    if (atom.inflection) variantsForAtom.push({ words: [atom.inflection], expanded: true })
    if (atom.alias.length) variantsForAtom.push({ words: atom.alias, expanded: true })
    variants.set(atom, variantsForAtom)
    for (const family of atom.support ?? []) for (const word of family) wanted.add(word)
    for (const variant of variantsForAtom) for (const w of variant.words) wanted.add(w)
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

type Lengths = { title_words: number[]; abstract_words: number[] }

// Shift the shortest posting list and advance each other list monotonically.
// Report one aggregate per paper. A phrase cannot span fields or people.
function occurrencesByPaper(
  words: string[],
  fields: number,
  posts: Prepared['positions'],
  visit: (doc: number, title: number, abstract: number, metadata: number) => void,
) {
  const lists = words.map((w) => posts.get(w)!)
  let pivot = 0
  for (let i = 1; i < lists.length; i++) if (lists[i]!.length < lists[pivot]!.length) pivot = i
  const checks = lists
    .map((array, i) => ({ array, i, at: 0 }))
    .filter((x) => x.i !== pivot)
    .sort((a, b) => a.array.length - b.array.length)
  let previous = -1,
    title = 0,
    abstract = 0,
    metadata = 0
  // The full packed positions exceed 32 bits. Use Number until split.
  outer: for (const p of lists[pivot]!) {
    const head = p - pivot,
      local = head % 65536,
      f = Math.floor(local / 16384),
      pos = local % 16384
    if (
      head < 0 ||
      !(fields & (1 << f)) ||
      pos + words.length > 16384 ||
      (f === 3 && (pos % 32) + words.length > 32)
    )
      continue
    for (const check of checks) {
      const need = head + check.i
      while (check.at < check.array.length && check.array[check.at]! < need) check.at++
      if (check.array[check.at] !== need) continue outer
    }
    const doc = Math.floor(head / 65536)
    if (doc !== previous) {
      if (previous >= 0) visit(previous, title, abstract, metadata)
      previous = doc
      title = abstract = metadata = 0
    }
    if (f === 0) title++
    else if (f === 1) abstract++
    else metadata |= 1 << f
  }
  if (previous >= 0) visit(previous, title, abstract, metadata)
}

function factors(lengths: number[], weight: number, b: number) {
  let sum = 0,
    max = 0
  for (const length of lengths) {
    sum += length
    if (length > max) max = length
  }
  const mean = sum / lengths.length || 1
  return Float64Array.from({ length: max + 1 }, (_, i) => weight / (1 - b + (b * i) / mean))
}

function* phrases(expr: Expression, group: Atom[]) {
  const byWord = new Map(group.map((atom) => [atom.terms[0]!, atom]))
  const sequence = expr.exploration.length ? expr.exploration.map((word) => byWord.get(word)) : group
  const seen = new Set<string>()
  for (let i = 1; i < sequence.length; i++) {
    const a = sequence[i - 1],
      b = sequence[i]
    if (!a || !b || a.prefix || b.prefix || a.terms.length !== 1 || b.terms.length !== 1) continue
    const fields = a.fields & b.fields & 3
    const key = JSON.stringify([a, b])
    if (fields && !seen.has(key)) {
      seen.add(key)
      yield { words: [a.terms[0]!, b.terms[0]!], fields, quarters: 1 }
    }
  }
  if (sequence.length < 2) return
  const words: string[] = []
  let fields = 3
  for (const atom of sequence) {
    if (!atom || atom.prefix) return
    words.push(...atom.terms)
    fields &= atom.fields
  }
  if (fields) yield { words, fields, quarters: 2 }
}

export function promoteTitles(
  expr: Expression,
  prepared: Prepared,
  order: number[],
  lengths: number[],
  scores: Int32Array,
) {
  if (expr.exploration.length || expr.groups.length !== 1 || expr.negative.length) return
  const group = expr.groups[0]!
  if (group.some((a) => a.prefix || !(a.fields & 1))) return
  const terms = group.flatMap((a) => a.terms)
  if (!terms.length || !order.some((n) => lengths[n] === terms.length)) return
  occurrencesByPaper(terms, 1, prepared.positions, (doc) => {
    if (lengths[doc] === terms.length) scores[doc] = 2147483647
  })
}

function bylineScores(author: string[][], b: Prepared, n: number) {
  let people: Map<number, number> | undefined
  for (const spellings of author) {
    const matches = new Map<number, number>()
    for (const [index, word] of spellings.entries()) {
      for (const position of b.positions.get(word)!) {
        if (position % 65536 < 49152) continue
        const person = Math.floor(position / 32)
        if (people && !people.has(person)) continue
        const rank = (index === 0 ? 2 : 0) | Number(position % 32 < author.length)
        matches.set(person, Math.max(matches.get(person) ?? -1, rank))
      }
    }
    if (people) for (const [person, value] of matches) matches.set(person, value & people.get(person)!)
    people = matches
    if (!people.size) break
  }
  const result = new Uint8Array(n)
  if (people)
    for (const [person, rank] of people) {
      const doc = Math.floor(person / 2048)
      result[doc] = Math.max(result[doc]!, rank + 1)
    }
  return result
}

export function score(expr: Expression, b: Prepared, lengths: Lengths, groups?: Uint8Array) {
  const n = lengths.title_words.length
  const result = new Int32Array(n)
  const terms: string[] = [],
    unmatched: string[] = []
  const text = !!expr.groups[0]!.length
  if (text) {
    const titleNorm = factors(lengths.title_words, 4, 0.3),
      abstractNorm = factors(lengths.abstract_words, 1, 0.7)
    const points = new Uint32Array(n)
    const information = (count: number) =>
      count ? Math.max(1, Math.round(1000 * Math.log((n + 1) / (count + 0.5)))) : 0
    function evaluate(variants: Variant[], fields: number) {
      points.fill(0)
      let count = 0
      for (const variant of variants) {
        const scale = variant.expanded ? 2550 : 3000
        occurrencesByPaper(variant.words, fields, b.positions, (doc, title, abstract, mask) => {
          const f =
            title * titleNorm[lengths.title_words[doc]!]! +
            abstract * abstractNorm[lengths.abstract_words[doc]!]! +
            Number(!!(mask & 4)) +
            Number(!!(mask & 8))
          if (!points[doc]) count++
          points[doc] = Math.max(points[doc]!, 1, Math.round((scale * f) / (f + 2)))
        })
      }
      if (!count) return 0
      const idf = information(count)
      for (let i = 0; i < n; i++)
        if (points[i]) points[i] = Math.max(1, Math.round((points[i]! * idf) / 1000))
      return idf
    }
    function clause(atom: Atom) {
      const variants = b.variants.get(atom)!
      if (!atom.alias.length) return evaluate(variants, atom.fields)
      // The acronym and its definition each have their own document
      // frequency. Their union contributes one unit of query coverage.
      evaluate(
        variants.filter((v) => v.words !== atom.alias),
        atom.fields,
      )
      const short = points.slice()
      evaluate([{ words: atom.alias, expanded: false }], atom.fields)
      let count = 0
      for (let i = 0; i < n; i++) {
        points[i] = points[i]! + short[i]!
        if (points[i]) count++
      }
      return information(count)
    }
    result.fill(-1)
    for (const [index, group] of expr.groups.entries()) {
      const partial = new Int32Array(n),
        coverage = expr.exploration.length ? new Int32Array(n) : null
      let mass = 0
      for (const atom of new Set(group)) {
        const idf = clause(atom)
        if (coverage) {
          ;(idf ? terms : unmatched).push(atom.terms[0]!)
          mass += idf
          if (!idf) continue
          for (let i = 0; i < n; i++) if (points[i]) coverage[i] = coverage[i]! + idf
          // Only the original clause affects admission or full coverage.
          // Compare each related family at 65% of the original IDF.
          const best = atom.support?.length ? points.slice() : points
          for (const family of atom.support ?? []) {
            const forms = family.map((word, i) => ({ words: [word], expanded: i > 0 }))
            const other = evaluate(forms, atom.fields)
            if (!other) continue
            for (let i = 0; i < n; i++) {
              if (!points[i]) continue
              const value = Math.floor((points[i]! * 13 * idf + 10 * other) / (20 * other))
              if (value > best[i]!) best[i] = value
            }
          }
          for (let i = 0; i < n; i++) partial[i] = partial[i]! + best[i]!
        } else {
          for (let i = 0; i < n; i++)
            partial[i] = points[i] && partial[i]! >= 0 ? partial[i]! + points[i]! : -1
        }
      }
      if (coverage)
        for (let i = 0; i < n; i++) {
          if (!mass || 5 * coverage[i]! < mass) partial[i] = -1
          else if (coverage[i] === mass) partial[i] = partial[i]! + mass
        }
      for (const pair of phrases(expr, group)) {
        if (!evaluate([{ words: pair.words, expanded: false }], pair.fields)) continue
        for (let i = 0; i < n; i++)
          if (partial[i]! >= 0 && points[i])
            partial[i] = partial[i]! + Math.round((pair.quarters * points[i]!) / 4)
      }
      for (let i = 0; i < n; i++) {
        result[i] = Math.max(result[i]!, partial[i]!)
        if (groups && partial[i]! >= 0) groups[i] = groups[i]! | (1 << index)
      }
    }
  }
  if (expr.author.length) {
    const byline = bylineScores(expr.author, b, n)
    for (let i = 0; i < n; i++) {
      if (!byline[i]) result[i] = -1
      else if (!text) result[i] = byline[i]!
    }
  }
  for (const atom of expr.negative)
    for (const variant of b.variants.get(atom)!)
      occurrencesByPaper(variant.words, atom.fields, b.positions, (doc) => {
        result[doc] = -1
      })
  return { scores: result, terms, unmatched }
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
function authorMatches(source: FieldValue, choices: string[][]) {
  const matches: Match[] = []
  let quality = 3
  for (const forms of choices) {
    let index = -1
    const word = forms.find((form) => {
      index = source.tokens.findIndex((tok) => tok.s === form)
      return index >= 0
    })
    if (!word) return null
    const expanded = word !== forms[0]
    quality &= (expanded ? 0 : 2) | Number(index < choices.length)
    matches.push(occurrences(source, { words: [word], expanded }, 'author').next().value!)
  }
  return { quality, matches }
}
function* evidence(variants: Variants, atom: Atom): Generator<Variant> {
  yield* variants.get(atom)!
  for (const family of atom.support ?? []) {
    for (const word of family) yield { words: [word], expanded: true }
  }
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
    const relevant = atoms.filter((a) => a.fields & (1 << index))
    if (!value || (!relevant.length && !name.length)) return []
    const source = { value, tokens: spans(value, lexicon), author }
    const out: Match[] = []
    for (const atom of relevant) {
      for (const alt of evidence(variants, atom)) out.push(...occurrences(source, alt, field))
    }
    if (name.length) out.push(...(authorMatches(source, name)?.matches ?? []))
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
      for (const alt of evidence(variants, atom)) {
        for (const [index, sources] of fields.entries()) {
          if (!(atom.fields & (1 << index))) continue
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
      if (block.length === size && !expression.exploration.length) continue groups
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
    let best = -1
    let selected: Match[] = []
    for (const person of byAuthor) {
      const found = authorMatches(person, expression.author)
      if (found && found.quality > best) {
        selected = found.matches
        best = found.quality
      }
    }
    for (const hit of selected) if (!seen.has(JSON.stringify(hit))) out.push(hit)
  }
  return { matches: out, abstractHits }
}

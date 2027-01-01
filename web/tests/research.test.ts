import { mathSpans } from '../src/data/math.ts'
import { prepareLocal } from '../src/data/local.ts'
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { queryFrom } from '../../contracts/query.ts'
import type { Card, Paper, Match } from '../../contracts/catalog.ts'
import { readFile } from 'node:fs/promises'
import { Engine } from '../src/data/engine.ts'
import { Store } from '../../paperdata/reader/snapshot.ts'
import { excerpt, fragments, richText } from '../src/ui/snippet.ts'
import { searchText, searchInput, listFilter, listMarks, inList } from '../src/ui/search.ts'
import { notebook } from '../src/library/notebook.ts'

await prepareLocal()

test('notation keeps the original UTF-16 selection after formatting', () => {
  const source = '🧮 $11.25%$ followed by $x$'
  const [percent, x] = [...mathSpans(source)]
  assert.equal(percent?.index, 3)
  assert.equal(percent?.latex, '11.25\\%')
  assert.equal(source.slice(percent!.index, percent!.end), '$11.25%$')
  assert.equal(source.slice(x!.index, x!.end), '$x$')
  assert.deepEqual([...mathSpans(source + '\ud800')], [])
})

const sample = async (path: string) => new Uint8Array(await readFile('../.checks/example/' + path))
const engine = new Engine(
  await Store.open(sample, JSON.parse(await readFile('../.checks/example.json', 'utf8'))),
)
const core = await engine.core

test('the field selector is a reversible projection of a single phrase', () => {
  for (const field of ['title', 'abstract'] as const) {
    const raw = '  A* "study" OR -specific:\r\nWhose (C++) model? '
    const q = searchText(field, raw)
    assert.equal(q, field + ':"A* study OR -specific: Whose (C++) model?"')
    const input = searchInput(q)
    assert.equal(input.field, field)
    assert.equal(searchText(input.field, input.text), q)
    const ast = core.scalar<{ groups: { terms: string[] }[][]; excluded: unknown[] }>({
      op: 'parse',
      query: queryFrom({ q }),
    })
    assert.equal(ast.groups.length, 1)
    assert.equal(ast.groups[0]!.length, 1)
    assert.equal(ast.excluded.length, 0)
    assert.deepEqual(ast.groups[0]![0]!.terms, [
      'a*',
      'study',
      'or',
      'specific',
      'whose',
      'c++',
      'model',
    ])
  }
  for (const q of [
    'title:"RAG" -survey',
    'title:hallucination RAG',
    'C#',
    'title:"a" OR title:"b"',
    'author:"Wei Li" abstract:review',
  ]) {
    assert.deepEqual(searchInput(q), { field: '', text: q })
  }
})

test('Markdown notes retain attribution even when sources are missing, without activating pasted content', async () => {
  const card: Card = {
    id: 'acl-2025-x',
    title: 'A [paper] <tag>',
    year: 2025,
    venue: 'ACL',
    track: 'Long',
    topic: null,
    presentation: null,
    authors: ['X Li', 'Y Lee'],
    status: 'published',
  }
  const source = {
    ...card,
    url: 'https://aclanthology.org/test/',
    doi: '10.1000/example',
    evidence: {},
  } as Paper
  const snapshot = 'a'.repeat(64)
  const file = notebook(
    [
      {
        card,
        source,
        snapshot,
        note: 'First line\r\n![image](https://example.org/a.png)\n<script>alert(1)</script>',
      },
      {
        card: { ...card, id: 'acl-2024-y' },
        snapshot: 'b'.repeat(64),
        note: '独立笔记\n【机器译文 · #T40804c3e3ff23cba550de624 · 原文第 12 页】\n“表格检索 𝛼”',
        source: undefined,
      },
    ],
    'Private notes',
  )
  const text = await file.text()
  assert.ok(text.includes('https://doi.org/10.1000/example'))
  const fallback = {
    ...source,
    url: 'https://dblp.org/rec/conf/test/Paper25',
    evidence: { ...source.evidence, doi_unresolved_on: '2026-12-26' },
  }
  const note = await notebook([{ card, source: fallback, snapshot, note: 'Follow up' }], 'Notes').text()
  assert.ok(note.includes(fallback.url))
  assert.ok(!note.includes('doi.org/'))
  assert.match(text, /X Li, Y Lee/)
  assert.match(text, /ACL 2025 · Long/)
  assert.ok(text.includes(snapshot) && text.includes('b'.repeat(64)))
  assert.ok(text.includes('acl-2024-y') && text.includes('独立笔记'))
  assert.ok(text.includes('【机器译文 · 原文第 12 页】') && text.includes('“表格检索 𝛼”'))
  assert.ok(!text.includes('T40804c3e3ff23cba550de624'))
  assert.doesNotMatch(text, /<script>|!\[image]|<tag>/)
})

// Project scalar offsets from the shared tokenizer over difficult typesetting.
// The full catalog tests below the API verify the query's actual selection.
function markedTerms(text: string, field: 'title' | 'abstract', terms: string[]): Match[] {
  const scalars = Array.from(text)
  return core
    .scalar<[string, number, number][]>({ op: 'spans', text })
    .filter(([word]) => terms.includes(word))
    .map(([term, start, end]) => ({
      term,
      field,
      start,
      end,
      text: scalars.slice(start, end).join(''),
      expanded: false,
    }))
}

test('title marks keep repeated matches and preserve the original Unicode title', () => {
  const title = '🧠 Retrieval-Augmented Generation and Other Generation'
  const hits = markedTerms(title, 'title', ['retrieval', 'augmented', 'generation'])
  const chunks = fragments(title, hits)
  assert.deepEqual(
    chunks.filter((x) => x.mark).map((x) => x.text),
    ['Retrieval-Augmented Generation', 'Generation'],
  )
  assert.equal(chunks.map((x) => x.text).join(''), title)
  assert.deepEqual(
    fragments(title, [{ ...hits[0]!, text: 'wrong' }]).filter((x) => x.mark),
    [],
  )
})

test('typesetting stays intact and separate abstract hits keep their jump targets', () => {
  const hit = (text: string, start: number, field: Match['field'] = 'title'): Match => ({
    field,
    text,
    start,
    end: start + Array.from(text).length,
    expanded: false,
    term: text,
  })
  const math = '🧪 $x^2$ and $y$: x'
  const fragmentsInTitle = fragments(math, [hit('x', 3), hit('2', 5), hit('x', 17)])
  assert.deepEqual(
    fragmentsInTitle.filter((x) => x.mark).map((x) => x.text),
    ['$x^2$', 'x'],
  )
  assert.equal(fragmentsInTitle.map((x) => x.text).join(''), math)
  const abstract = fragments('one two', [hit('one', 0, 'abstract'), hit('two', 4, 'abstract')])
  assert.deepEqual(
    abstract.filter((x) => x.mark).map((x) => x.text),
    ['one', 'two'],
  )
})

test('money stays literal alongside real formulas, nested text and escaped delimiters', () => {
  const s = String.raw`$15 billion in fees, often in $35 increments. $18/hour vs $60. $8 trillion. ($<$100m) and $\texttt{$A^2$Bench}$, \$1.60. \(x^2\) \[ x + y \] $$a+b$$`
  const spans = [...mathSpans(s)]
  assert.deepEqual(
    spans.map((m) => s.slice(m.index, m.end)),
    ['$<$', '$\\texttt{$A^2$Bench}$', '\\(x^2\\)', '\\[ x + y \\]', '$$a+b$$'],
  )
  assert.deepEqual(
    spans.map((m) => m.display),
    [false, false, false, true, true],
  )
  assert.deepEqual(
    [...mathSpans('$20 – $30, then $\\geq$720p and $ 1.7\\times$')].map((m) => m.body),
    ['\\geq', ' 1.7\\times'],
  )
  assert.deepEqual([...mathSpans('$' + 'a'.repeat(901) + '$\n$bad{z$')], [])
})

test('a short preview keeps complete TeX, Unicode offsets and the strongest passage', () => {
  const match = (start: number, text: string, expanded = false): Match => ({
    field: 'abstract',
    term: text,
    expanded,
    start,
    end: start + Array.from(text).length,
    text,
  })
  const line = 'Early phrase. ' + '🧪 text '.repeat(32)
  const equation = '$\\text{several parts of a long equation with evidence inside}$'
  const text = line + equation + ' followed by more. ' + 'extra '.repeat(80)
  const at = Array.from(line).length + equation.indexOf('evidence')
  const marks = [match(0, 'Early', true), match(at, 'evidence')]
  for (const compact of [true, false]) {
    const segment = excerpt(text, marks, compact)
    assert.equal(segment.marks.length, 1)
    assert.ok(segment.text.endsWith('…'))
    assert.deepEqual(
      fragments(segment.text, segment.marks)
        .filter((p) => p.mark)
        .map((p) => p.text),
      [equation],
    )
    assert.deepEqual(excerpt(text, marks, compact, true), { text, marks })
    const edge = excerpt('x '.repeat(compact ? 89 : 150) + equation + ' then extra words.', [], compact)
    assert.ok(edge.text.includes(equation))
  }
  const byline = fragments('Zoë Smith', [
    { ...match(0, 'Zoë', true), field: 'author' },
    { ...match(4, 'Smith'), field: 'author' },
  ])
  assert.deepEqual(
    byline.map((p) => p.text),
    ['Zoë Smith'],
  )
  const direct = { ...match(0, 'DPO'), field: 'title' as const }
  const expanded = { ...match(4, 'Direct', true), field: 'title' as const }
  const chunks = fragments('DPO Direct', [{ ...direct, expanded: true }, direct, expanded])
  assert.deepEqual(
    chunks.filter((x) => x.mark).map((x) => [x.text, x.expanded]),
    [
      ['DPO', false],
      ['Direct', true],
    ],
  )
})

test('only complete query groups contribute marks on compact cards, independent of the detail request', async () => {
  const args = { q: queryFrom({ q: 'author:li title:"C++" OR title:retrieval' }), offset: 0, limit: 3 }
  const result = await engine.search(args)
  const first = result.hits.find((h) => h.card.id === 'iclr-2025-a')!
  const other = result.hits.find((h) => h.card.id === 'iclr-2025-b')!
  assert.deepEqual(
    first.titleHits.map((m) => m.text),
    ['C++', 'retrieval'],
  )
  assert.deepEqual(
    first.authorHits.map((m) => m.text),
    ['Li'],
  )
  assert.deepEqual(
    other.titleHits.map((m) => m.text),
    ['retrieval'],
  )
  assert.deepEqual(other.authorHits, [])
  const partial = await engine.search({
    ...args,
    q: queryFrom({ q: 'title:retrieval author:Wei OR title:retrieval' }),
  })
  assert.deepEqual(partial.hits.find((h) => h.card.id === 'iclr-2025-b')?.authorHits, [])
  const byline = await engine.search({ ...args, q: queryFrom({ author: 'Wei Li' }) })
  assert.deepEqual(
    byline.hits.map((h) => h.card.id),
    ['iclr-2025-a'],
  )
  assert.deepEqual(
    byline.hits[0]!.authorHits.map((m) => m.author_index),
    [0, 0],
  )
})

test('abstract display includes repeated matches without changing offsets or math', () => {
  const abstract = '🧪 Memory. Dialog $memory^2$ and MEMORY.'
  const abstractHits = markedTerms(abstract, 'abstract', ['memory'])
  const parts = fragments(abstract, abstractHits)
  assert.deepEqual(
    parts.filter((h) => h.mark).map((h) => h.text),
    ['Memory', '$memory^2$', 'MEMORY'],
  )
  assert.equal(parts.map((h) => h.text).join(''), abstract)
})

test('local search is literal and does not merge author boundaries, venues, or private notes', () => {
  const card = {
    title: 'İ 🧠 C++ and c++',
    authors: ['John Li', 'Ming Zhao'],
    venue: 'ACL',
    year: 2026,
    topic: null,
  } as Card
  const term = listFilter('C++')!
  assert.ok(inList(card, term))
  assert.equal(inList(card, listFilter('Li Ming')!), false)
  assert.equal(inList(card, listFilter('Zhao ACL')!), false)
  assert.ok(inList(card, listFilter('acl 2026')!))
  assert.equal(inList(card, listFilter('private')!), false)
  assert.ok(inList(card, listFilter('PRIVATE')!, 'private note'))
  assert.ok(!inList(card, listFilter('.*')!))
  assert.ok(listFilter('C# [a-z] \\')!.plain.test('C# [a-z] \\'))
  const { titleHits } = listMarks(card, term)
  assert.deepEqual(
    fragments(card.title, titleHits)
      .filter((m) => m.mark)
      .map((m) => m.text),
    ['C++', 'c++'],
  )
  assert.deepEqual(
    listMarks(card, listFilter('Zhao')).authorHits.map((m) => [m.text, m.author_index]),
    [['Zhao', 1]],
  )
})

test('source links preserve text, literal destinations, nearby marks and punctuation', () => {
  const url = 'https://github.com/AvatarMemory/UnifiedMem'
  const second = 'https://huggingface.co/org/demo?lang=en&v=3'
  const text = '🧠 Code (' + url + '). Data: ' + second + '. Memory'
  const matches = ['github', 'UnifiedMem', 'Memory'].map((word, i) => {
    const at = i === 2 ? text.lastIndexOf(word) : text.indexOf(word)
    const start = Array.from(text.slice(0, at)).length
    return {
      field: 'abstract',
      text: word,
      term: word.toLowerCase(),
      expanded: false,
      start,
      end: start + word.length,
    } satisfies Match
  })
  const joined = richText(text, matches, true)
  assert.deepEqual(
    joined.flatMap((v) => ('href' in v ? [v.href] : [])),
    [url, second],
  )
  const parts = joined.flatMap((v) => ('parts' in v ? v.parts : [v]))
  assert.equal(parts.map((x) => x.text).join(''), text)
  assert.deepEqual(
    parts.filter((x) => x.mark).map((x) => x.text),
    ['github', 'UnifiedMem', 'Memory'],
  )
  for (const [raw, destination] of [
    [`[${url}](${url}).`, url],
    [`‘${url}‘.`, url],
    [`(${url}/versions_(v2)).`, url + '/versions_(v2)'],
  ] as const) {
    const items = richText(raw, [], true)
    assert.deepEqual(
      items.flatMap((item) => ('href' in item ? [item.href] : [])),
      [destination],
    )
    assert.equal(
      items
        .flatMap((item) => ('parts' in item ? item.parts : [item]))
        .map((x) => x.text)
        .join(''),
      raw,
    )
  }
  for (const value of [
    url + url,
    'https://github.com/ BGU-CS-VIL/TimePoint.',
    'https://github.com/https://github.com/name/repo',
    'javascript:example()',
    'http://example.org',
    'https://name@host.com',
    'https://127.0.0.1/',
    '$https://example.org$',
    'https://localhost/a',
  ]) {
    assert.ok(!richText(value, [], true).some((x) => 'href' in x))
  }
})

test('publication markup keeps source positions across styled initials and math', () => {
  const text = String.raw`Use {\em an e{\bf f}ficient} \text{method} at \textasciitilde50\% with \(\alpha_i\).`
  const start = text.indexOf('f}')
  const runs = richText(text, [
    { field: 'abstract', text: 'f', term: 'f', start, end: start + 1, expanded: false },
  ])
  const parts = runs.flatMap((run) => ('parts' in run ? run.parts : [run]))
  assert.equal(
    parts.map((p) => p.text).join(''),
    String.raw`Use an efficient method at ~50% with \(\alpha_i\).`,
  )
  assert.equal(runs.map((r) => ('parts' in r ? r.source : r.text)).join(''), text)
  assert.deepEqual(
    parts.filter((p) => p.mark).map((p) => p.text),
    ['f'],
  )
  for (const literal of [
    String.raw`{\bf missing`,
    String.raw`{\bf x_i}`,
    String.raw`\text{https://example.org}`,
  ]) {
    assert.deepEqual(richText(literal), fragments(literal))
  }
})

test('styled prose keeps exact Unicode hit offsets, adjacent links and copyable markup', () => {
  const text = String.raw`🧭 $\textbf{\textit{(i)} reliable and \textit{(ii)} robust}$ on \emph{Vision} at https://example.org/ACM, \textbf{89.2\% precision}.`
  const hits: Match[] = ['reliable', 'robust', 'Vision', 'ACM', 'precision'].map((word) => {
    const start = Array.from(text.slice(0, text.indexOf(word))).length
    return {
      field: 'abstract',
      term: word,
      expanded: false,
      text: word,
      start,
      end: start + word.length,
    }
  })
  const runs = richText(text, hits, true)
  assert.equal(runs.map((run) => ('parts' in run ? (run.source ?? run.href) : run.text)).join(''), text)
  const parts = runs.flatMap((run) => ('parts' in run ? run.parts : [run]))
  assert.equal(
    parts.map((p) => p.text).join(''),
    '🧭 (i) reliable and (ii) robust on Vision at https://example.org/ACM, 89.2% precision.',
  )
  assert.deepEqual(
    parts.filter((p) => p.mark).map((p) => p.text),
    hits.map((h) => h.text),
  )
  assert.deepEqual(
    runs.flatMap((p) => ('parts' in p && p.href ? [p.href] : [])),
    ['https://example.org/ACM'],
  )
  const preview = excerpt(text, hits.slice(1), true)
  assert.ok(preview.text.includes('$\\textbf{'))
  assert.equal(preview.marks[0]?.text, 'robust')
  for (const value of [
    String.raw`$x_i+\textbf{a phrase}$`,
    String.raw`\textbf{broken`,
    String.raw`\emph{mix $A$ with text}`,
    String.raw`\\textit{literal}`,
    String.raw`\textbf{\unknown{x}}`,
    String.raw`\textbf{https://example.org}`,
  ])
    assert.ok(!richText(value).some((x) => 'source' in x), value)
})

test('prose in inline delimiters wraps at words while operands and their offsets stay intact', () => {
  const first = '🧮 $\\textit{A $\\underline{G}$raph study}$'
  const second = '$\\textbf{Spelling out the name} (\\textbf{SON})$'
  const expression = '$\\text{All} + \\text{Some}$'
  const text = [first, second, expression].join(' / ')
  const hit = (word: string): Match => {
    const start = Array.from(text.slice(0, text.indexOf(word))).length
    return {
      field: 'abstract',
      start,
      end: start + word.length,
      expanded: false,
      term: word,
      text: word,
    }
  }
  const chunks = richText(text, [hit('G'), hit('study'), hit('SON')])
  const parts = chunks.flatMap((run) => ('parts' in run ? run.parts : [run]))
  assert.equal(
    parts.map((p) => p.text).join(''),
    '🧮 A Graph study / Spelling out the name (SON) / ' + expression,
  )
  assert.equal(chunks.map((r) => ('parts' in r ? r.source : r.text)).join(''), text)
  assert.deepEqual(
    parts.filter((p) => p.mark).map((p) => p.text),
    ['G', 'study', 'SON'],
  )
  const initial = parts.find((p) => p.text === 'G')!
  assert.ok('style' in initial && initial.style === 'textit underline')
  // A match on syntax must retain the whole original expression.
  const raw = richText(text, [hit('underline')])
  assert.deepEqual(
    raw.flatMap((chunk) => ('mark' in chunk && chunk.mark ? [chunk.text] : [])),
    [first.slice(3)],
  )
})

test('prose symbols and link commands preserve source data without hiding destinations', () => {
  const url = 'https://example.org/alpha'
  const text =
    '🧪 ' +
    String.raw`10.3\% at 18\times speed on \textsc{Real-Med}. \url{${url}} \href{${url}}{Demo} after`
  const hits = ['Real-Med', 'alpha', 'after'].map((word) => {
    const start = Array.from(text.slice(0, text.indexOf(word))).length
    return {
      field: 'abstract',
      text: word,
      start,
      end: start + word.length,
      term: word,
      expanded: false,
    } satisfies Match
  })
  const runs = richText(text, hits, true)
  const groups = runs.filter((r) => 'parts' in r)
  assert.equal(runs.map((r) => ('parts' in r ? (r.source ?? r.href) : r.text)).join(''), text)
  const visible = runs.flatMap((run) => ('parts' in run ? run.parts : [run]))
  assert.deepEqual(
    visible.filter((p) => p.mark).map((p) => p.text),
    hits.map((m) => m.text),
  )
  assert.equal(
    visible.map((p) => p.text).join(''),
    '🧪 10.3% at 18× speed on Real-Med. ' + url + ' ' + url + ' after',
  )
  assert.deepEqual(groups.map((g) => g.href).filter(Boolean), [url, url])
  assert.equal(groups.at(-1)?.caption, ' (Demo)')
  assert.equal(
    richText(text).some((r) => 'href' in r),
    false,
  )
  const formula = '$50\\%$ + $2\\times 3$'
  for (const original of [
    formula,
    'https://example.org/data\\_v1',
    '\\timeseries',
    '\\\\%',
    '`10\\%`',
    '\\href{javascript:alert}{go}',
  ]) {
    assert.deepEqual(richText(original, [], true), fragments(original), original)
  }
  const raw = '\\url{' + url + '}'
  const [first] = richText(raw, [{ ...hits[0]!, start: 1, end: 4, text: 'url', term: 'url' }], true)
  assert.ok(first && 'text' in first)
})

test('styled paper phrases keep their original scalar matches and technical stars', () => {
  const raw = '🧭 *attention* and **learned policies** compete with A*.'
  const chunks = richText(raw, [
    { field: 'abstract', term: 'attention', text: 'attention', start: 3, end: 12, expanded: false },
  ])
  const groups = chunks.filter((c) => 'parts' in c)
  assert.deepEqual(
    groups.map((g) => g.source),
    ['*attention*', '**learned policies**'],
  )
  assert.equal(groups[0]!.parts[0]!.mark, true)
  assert.equal(groups[0]!.parts[0]!.style, 'emph')
  assert.equal(groups[1]!.parts[0]!.style, 'textbf')
  for (const value of [
    'A* and D*',
    'x*y*z',
    '$x *y* z$',
    '`*name*`',
    String.raw`\*literal\*`,
    'https://example.org/*ref*',
  ])
    assert.deepEqual(richText(value), fragments(value))
})

test('compact names require a marked exponent or index within one title', () => {
  for (const [input, original] of [
    ['K2VAE', '$K^2$VAE'],
    ['P2C2Net', 'P$^2$C$^2$Net'],
    ['3DGS²-TR', '3DGS$^2$-TR'],
    ['k²vae', 'K$^{2}$VAE'],
    ['abcd12', 'ABCD^{12}'],
    ['D₁₀GS', 'D$_{10}$GS'],
    ['A2dept', '$A_2$DEPT'],
    ['3DGS2', '3DGS$^2$'],
    ['Re³Syn', 'Re\\(^{3}\\)Syn'],
    ['ML²RL', 'ML${^2}$RL'],
  ] as const) {
    const filter = listFilter(input)!
    const card = { title: '🧠 ' + original + ': Testing', authors: [] } as unknown as Card
    assert.equal(inList(card, filter), true)
    const [mark] = listMarks(card, filter).titleHits
    assert.deepEqual([mark?.start, mark?.text], [2, original])
    assert.equal(inList({ ...card, title: 'Other', authors: [original] }, filter, original), false)
  }
  const filter = listFilter('K²VAE')!
  for (const other of ['K 2 VAE', 'K-2-VAE', '$K_2$VAE', 'PK$^2$VAE', 'K$^2$VAEs', '\\K^{2}VAE'])
    assert.equal(filter.title(other), false, other)
  assert.equal(listFilter('S2AM³D')!.title('S$^2$AM3D'), false)
})

test('displayed names round-trip without changing literal searches or edits', () => {
  for (const [raw, printed] of [
    ['$K^2$VAE', 'K²VAE'],
    ['P$^2$C$^2$Net', 'P²C²Net'],
    ['3DGS$^2$-TR', '3DGS²-TR'],
    ['X$_{10}$YN', 'X₁₀YN'],
    ['Re\\(^{3}\\)Syn', 'Re³Syn'],
    ['Row${^3}$', 'Row³'],
    ['Run^2: Methods', 'Run^2: Methods'],
    ['x_i', 'x_i'],
    ['$t^2$', '$t^2$'],
    ['$ML^12$RL', '$ML^12$RL'],
  ] as const) {
    const q = 'title:"' + raw + '"'
    const draft = searchInput(q)
    assert.equal(draft.text, printed)
    assert.equal(searchText(draft.field, draft.text, draft.source), q)
    assert.equal(searchText('title', 'changed', draft.source), 'title:"changed"')
    assert.equal(searchText('abstract', draft.text, draft.source), 'abstract:"' + printed + '"')
  }
})

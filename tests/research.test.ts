import assert from 'node:assert/strict'
import { test } from 'node:test'
import { CatalogFailure } from '../src/data/types.ts'
import { parse, queryFrom } from '../src/data/query.ts'
import type { Card, Paper, Match } from '../src/data/types.ts'
import { cardMarks, score, explain } from '../src/data/matching.ts'
import { fragments, linkedText } from '../src/ui/snippet.ts'
import {
  searchFromBox,
  searchText,
  searchInput,
  listFilter,
  listMarks,
  inList,
} from '../src/ui/search.ts'
import { notebook } from '../src/library/notebook.ts'

test('the field selector is a reversible projection of a single phrase', () => {
  for (const field of ['title', 'abstract'] as const) {
    const raw = '  A* "study" OR -specific:\r\nWhose (C++) model? '
    const q = searchText(field, raw)
    assert.equal(q, field + ':"A* study OR -specific: Whose (C++) model?"')
    const input = searchInput(q)
    assert.equal(input.field, field)
    assert.equal(searchText(input.field, input.text), q)
    const ast = parse(queryFrom({ q }), {
      unicode: '',
      inflections: {},
      author_spellings: {},
      stop: [],
      aliases: {},
      greek: {},
      forms: {},
      exceptions: {},
    })
    assert.equal(ast.groups.length, 1)
    assert.equal(ast.groups[0]!.length, 1)
    assert.equal(ast.negative.length, 0)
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

test('only a confirmed full title supersedes valid pasted operators', async () => {
  const paper = 'Learning Noisy OR Bayesian Networks with Max-Product Belief Propagation'
  const title = searchText('title', paper)
  const lookup = async (q: string) => ({ q, hits: q === title ? [{ card: { title: paper } }] : [] })
  assert.equal((await searchFromBox(paper, true, lookup)).q, title)
  assert.equal((await searchFromBox(paper, false, lookup)).q, paper)
  for (const q of [
    'RAG OR hallucination',
    'retrieval -survey',
    'title:hello OR author:Li',
    'total -cost',
  ])
    assert.equal((await searchFromBox(q, true, lookup)).q, q)
})

test('unrelated failures and explicitly malformed field searches are not retried as titles', async () => {
  const title =
    'RAGTruth: A Hallucination Corpus for Developing Trustworthy Retrieval-Augmented Language Models'
  const invalid = new CatalogFailure('INVALID_QUERY', 'unsupported_syntax')
  const lookup = async (q: string) => {
    if (q === title) throw invalid
    return { q, hits: [{ card: { title } }] }
  }
  assert.equal((await searchFromBox(title, false, lookup)).q, searchText('title', title))
  for (const query of [
    'title:bad:value OR token',
    'https://example.org/a wrong url',
    'doi: 10.1 check',
  ]) {
    let calls = 0
    await assert.rejects(
      searchFromBox(query, true, async () => {
        calls++
        throw invalid
      }),
      invalid,
    )
    assert.equal(calls, 1)
  }
  for (const code of ['INTEGRITY_FAILED', 'NOT_FOUND', 'DATA_INCOMPLETE', 'WORKER_STOPPED']) {
    let calls = 0
    const e = new CatalogFailure(code)
    await assert.rejects(
      searchFromBox(title, true, async () => {
        calls++
        throw e
      }),
      e,
    )
    assert.equal(calls, 1)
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
        note: '独立笔记',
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
  assert.doesNotMatch(text, /<script>|!\[image]|<tag>/)
})

test('natural title punctuation does not invoke a lowercase field', async () => {
  const titles = [
    'Seeing the Abstract: Translating the Abstract Language for Vision Language Models',
    'Divide and Abstract: Autoformalization via Decomposition and Abstraction Learning',
  ]
  for (const title of titles) {
    const item = await searchFromBox(title, true, async (q) => {
      if (q === title) throw new CatalogFailure('INVALID_QUERY', 'unsupported_syntax')
      return { q, hits: [{ card: { title } }] }
    })
    assert.equal(item.q, searchText('title', title))
  }
})

test('a pasted full title takes priority over newer papers with similar words, never a mere fragment', async () => {
  const title = 'Networks With Many Layers'
  const exact = searchText('title', title)
  const lookup = async (q: string) => ({
    q,
    hits: [
      { card: { title: q.startsWith('title:') ? title : 'An Analysis of Networks With Many Layers' } },
    ],
  })
  assert.equal((await searchFromBox(title, true, lookup)).q, exact)
  assert.equal((await searchFromBox(title, false, lookup)).q, title)
  assert.equal((await searchFromBox('Many Layers', true, lookup)).q, 'Many Layers')
})

test('title marks cover repeated terms, respect scope and preserve the original Unicode title', () => {
  const lexicon = {
    unicode: '',
    inflections: {},
    author_spellings: {},
    stop: [],
    aliases: {},
    greek: {},
    forms: {},
    exceptions: {},
  }
  const expression = parse(queryFrom({ q: 'retrieval augmented generation abstract:other' }), lexicon)
  const variants = new Map(
    expression.groups.flat().map((atom) => [atom, [{ words: atom.terms, expanded: false }]]),
  )
  const title = '🧠 Retrieval-Augmented Generation and Other Generation'
  const hits = cardMarks(
    { title, authors: [], topic: null },
    { expression, variants, lexicon, exact: false },
  ).titleHits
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

test('only complete query groups contribute marks on compact cards, independent of the detail request', () => {
  const lexicon = {
    unicode: '',
    inflections: {},
    author_spellings: {},
    stop: [],
    aliases: {},
    greek: {},
    forms: {},
    exceptions: {},
  }
  const expression = parse(
    queryFrom({ q: 'dialog topic:graph OR title:memory', author: 'Tao Zhao' }),
    lexicon,
  )
  const variants = new Map(
    expression.groups.flat().map((atom) => [atom, [{ words: atom.terms, expanded: false }]]),
  )
  const positions = new Map([
    ['dialog', new Float64Array([0, 65536])],
    ['graph', new Float64Array([65536 + 32768])],
    ['memory', new Float64Array([1, 65537])],
    ['tao', new Float64Array([49152 + 64, 65536 + 49152 + 64])],
    ['zhao', new Float64Array([49152 + 65, 65536 + 49152 + 65])],
  ])
  const groups = new Uint8Array(2)
  const scores = score(
    expression,
    { variants, positions },
    { title_words: [2, 2], abstract_words: [0, 0] },
    groups,
  )
  assert.deepEqual(
    scores,
    score(expression, { variants, positions }, { title_words: [2, 2], abstract_words: [0, 0] }),
  )
  assert.deepEqual([...groups], [2, 3])
  const pattern = { expression, variants, lexicon, exact: false }
  const card = {
    title: 'Dialog Memory',
    topic: 'Speech->Dialog',
    authors: ['Tao Li', 'Ming Zhao', 'Tao Zhao'],
  }
  const first = cardMarks(card, pattern, groups[0])
  assert.deepEqual(
    first.titleHits.map((m) => m.text),
    ['Memory'],
  )
  assert.deepEqual(first.topicHits, [])
  assert.deepEqual(
    first.authorHits.map((m) => m.author_index),
    [2, 2],
  )
  const other = cardMarks({ ...card, topic: 'Graph' }, pattern, groups[1])
  assert.deepEqual(
    other.titleHits.map((m) => m.text),
    ['Dialog', 'Memory'],
  )
  assert.deepEqual(
    other.topicHits.map((m) => m.text),
    ['Graph'],
  )
})

test('abstract display includes repeated matches without changing SDK evidence, offsets, or math', () => {
  const lexicon = {
    unicode: '',
    inflections: {},
    author_spellings: {},
    stop: [],
    aliases: {},
    greek: {},
    forms: {},
    exceptions: {},
  }
  const expression = parse(
    queryFrom({ q: 'abstract:memory OR abstract:memory OR title:nope dialog' }),
    lexicon,
  )
  const variants = new Map(
    expression.groups.flat().map((atom) => [atom, [{ words: atom.terms, expanded: false }]]),
  )
  const abstract = '🧪 Memory. Dialog $memory^2$ and MEMORY.'
  const { matches, abstractHits } = explain(
    { id: 'acl-2026-demo', title: 'A comparison', abstract, topic: null, authors: [] },
    { expression, variants, lexicon, exact: false },
  )
  assert.equal(matches.length, 1)
  assert.deepEqual(matches[0], abstractHits[0])
  assert.deepEqual(
    abstractHits.map((h) => h.text),
    ['Memory', 'memory', 'MEMORY'],
  )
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
  assert.ok(listFilter('C# [a-z] \\')!.test('C# [a-z] \\'))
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
  const joined = linkedText(text, matches)
  assert.deepEqual(
    joined.flatMap((v) => ('href' in v ? [v.href] : [])),
    [url, second],
  )
  const parts = joined.flatMap((v) => ('href' in v ? v.parts : [v]))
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
    const items = linkedText(raw)
    assert.deepEqual(
      items.flatMap((item) => ('href' in item ? [item.href] : [])),
      [destination],
    )
    assert.equal(
      items
        .flatMap((item) => ('href' in item ? item.parts : [item]))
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
    assert.ok(!linkedText(value).some((x) => 'href' in x))
  }
})

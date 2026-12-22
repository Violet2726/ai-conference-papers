import assert from 'node:assert/strict'
import { test } from 'node:test'
import { CatalogFailure } from '../src/data/types.ts'
import { parse, queryFrom } from '../src/data/query.ts'
import type { Card, Paper, Match } from '../src/data/types.ts'
import { titleHits } from '../src/data/matching.ts'
import { fragments } from '../src/ui/snippet.ts'
import { searchFromBox, searchText, searchInput } from '../src/ui/search.ts'
import { notebook } from '../src/library/notebook.ts'

test('the field selector is a reversible projection of a single v1 phrase', () => {
  for (const field of ['title', 'abstract', 'author'] as const) {
    const raw = '  A* "study" OR -specific:\r\nWhose (C++) model? '
    const q = searchText(field, raw)
    assert.equal(q, field + ':"A study OR -specific: Whose (C++) model?"')
    const input = searchInput(q)
    assert.equal(input.field, field)
    assert.equal(searchText(input.field, input.text), q)
    const ast = parse(queryFrom({ q }), {
      unicode: '',
      aliases: {},
      greek: {},
      forms: {},
      exceptions: {},
    })
    assert.equal(ast.groups.length, 1)
    assert.equal(ast.groups[0]!.length, 1)
    assert.equal(ast.negative.length, 0)
    assert.deepEqual(ast.groups[0]![0]!.terms, ['a', 'study', 'or', 'specific', 'whose', 'c++', 'model'])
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
  const source = { ...card, url: 'https://aclanthology.org/test/', doi: '10.1000/example' } as Paper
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
  const lexicon = { unicode: '', aliases: {}, greek: {}, forms: {}, exceptions: {} }
  const expression = parse(queryFrom({ q: 'retrieval augmented generation abstract:other' }), lexicon)
  const variants = new Map(
    expression.groups.flat().map((atom) => [atom, [{ words: atom.terms, expanded: false }]]),
  )
  const title = '🧠 Retrieval-Augmented Generation and Other Generation'
  const hits = titleHits({ title }, { expression, variants, lexicon, exact: false })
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

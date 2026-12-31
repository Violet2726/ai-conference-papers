import { CONTRACT, ensure, fail, isId, isObject, isPin, isWebURL } from './catalog.ts'
import type { Card, Entry, Manifest, Paper, Pin } from './catalog.ts'
export const directoryRoles = ['cards', 'details', 'postings', 'identifiers'] as const
export type Directory = (typeof directoryRoles)[number]
export const webRoles = new Set<string>([...directoryRoles, 'facets', 'lexicon', 'titles'])
const safeInt = (v: unknown): v is number => Number.isSafeInteger(v) && Number(v) >= 0
export const pathSafe = (s: unknown): s is string =>
  typeof s === 'string' && /^(?:[a-zA-Z0-9_-]+\/)+[a-zA-Z0-9_-]+\.json(?:l)?\.gz$/.test(s)
export function checkEntry(v: unknown): asserts v is Entry {
  ensure(isObject(v) && typeof v.role === 'string' && pathSafe(v.path) && isPin(v.sha256), 'entry')
  ensure(
    safeInt(v.records) &&
      safeInt(v.bytes) &&
      v.bytes > 0 &&
      safeInt(v.max_decoded_bytes) &&
      v.max_decoded_bytes > 0,
    'size',
  )
  if (webRoles.has(v.role))
    ensure(v.bytes <= 16 * 1024 * 1024 && v.max_decoded_bytes <= 64 * 1024 * 1024, 'file limit')
}
export function checkManifest(x: unknown, pin: Pin): asserts x is Manifest {
  ensure(isObject(x) && x.release === pin.release && isPin(pin.snapshot), 'manifest')
  if (x.contract !== CONTRACT) fail('CONTRACT_UNSUPPORTED')
  ensure(
    x.page_size === 32 &&
      safeInt(x.records) &&
      x.records > 0 &&
      x.records <= 5_000_000 &&
      typeof x.synthetic === 'boolean' &&
      typeof x.observed_on === 'string',
    'catalog',
  )
  ensure(Array.isArray(x.editions) && Array.isArray(x.files) && x.editions.length > 0, 'editions')
  const ids = new Set<string>(),
    roles = new Set<string>()
  let count = 0
  for (const e of x.editions) {
    ensure(
      isObject(e) &&
        typeof e.key === 'string' &&
        /^[a-z0-9]+\/\d{4}$/.test(e.key) &&
        !ids.has(e.key) &&
        typeof e.venue === 'string' &&
        Number(e.key.split('/')[1]) === e.year,
      'edition',
    )
    ensure(
      isObject(e.coverage) &&
        safeInt(e.coverage.abstract) &&
        safeInt(e.records) &&
        e.coverage.abstract <= e.records &&
        typeof e.observed_on === 'string',
      'coverage',
    )
    count += e.records
    ids.add(e.key)
  }
  ensure(count === x.records, 'count')
  for (const d of x.files) {
    checkEntry(d)
    if (webRoles.has(d.role)) {
      ensure(!roles.has(d.role), 'duplicate role')
      roles.add(d.role)
    }
  }
  for (const role of webRoles) ensure(roles.has(role), role)
}
export function checkCard(v: unknown): asserts v is Card {
  ensure(
    isObject(v) &&
      isId(v.id) &&
      typeof v.title === 'string' &&
      v.title.trim() &&
      typeof v.venue === 'string' &&
      safeInt(v.year) &&
      Array.isArray(v.authors) &&
      v.authors.every((a) => typeof a === 'string') &&
      typeof v.status === 'string',
    'card',
  )
  for (const k of ['topic', 'track', 'presentation'])
    ensure(v[k] === null || typeof v[k] === 'string', k)
}
export function checkPaper(v: unknown): asserts v is Paper {
  checkCard(v)
  const p = v as Paper
  ensure(isObject(p.evidence) && isObject(p.evidence.missing), 'evidence')
  ensure(isWebURL(p.url) && (p.pdf_url === null || isWebURL(p.pdf_url)), 'invalid_url')
  ensure(p.doi === null || typeof p.doi === 'string', 'doi')
  ensure(
    p.url === p.evidence.locator && (p.evidence.notice === null || isWebURL(p.evidence.notice)),
    'record source',
  )
  if (p.evidence.doi_unresolved_on !== undefined)
    ensure(
      p.doi &&
        p.url.startsWith('https://dblp.org/rec/conf/') &&
        /^\d{4}-\d{2}-\d{2}$/.test(p.evidence.doi_unresolved_on),
      'doi resolution',
    )
  const { abstract: credit, missing, preprint } = p.evidence
  if (p.abstract === null) {
    ensure(
      credit === null &&
        !preprint &&
        ['ambiguous', 'not_provided', 'unverified'].includes(missing.abstract ?? ''),
      'missing abstract',
    )
    return
  }
  ensure(
    typeof p.abstract === 'string' &&
      p.abstract.trim() &&
      !missing.abstract &&
      isObject(credit) &&
      Object.keys(credit).length === 4 &&
      credit.transform === 'normalized_plain_text' &&
      isWebURL(credit.locator) &&
      /^\d{4}-\d{2}-\d{2}$/.test(credit.observed_on),
    'abstract source',
  )
  const arxiv = /^https:\/\/arxiv\.org\/abs\/\d{4}\.\d{4,5}v[1-9]\d*$/
  if (preprint !== undefined) ensure(credit.provider !== 'arxiv' && arxiv.test(preprint), 'preprint')
  if (p.evidence.metadata === 'synthetic') {
    ensure(
      credit.provider === 'synthetic' &&
        credit.locator.startsWith('https://papers.example.invalid/') &&
        !preprint,
      'fixture',
    )
    return
  }
  ensure(!['withdrawn', 'retracted'].includes(p.status), 'inactive abstract')
  switch (credit.provider) {
    case 'proceedings':
    case 'archive':
      ensure(credit.locator === p.url, 'paper')
      break
    case 'publisher_pdf':
      ensure(credit.locator === p.pdf_url, 'first page')
      break
    case 'openreview':
      ensure(
        p.openreview_id && credit.locator === 'https://openreview.net/forum?id=' + p.openreview_id,
        'forum',
      )
      break
    case 'arxiv':
      ensure(arxiv.test(credit.locator), 'preprint')
      break
    case 'openalex':
      ensure(p.doi && /^https:\/\/openalex\.org\/W[0-9]+$/.test(credit.locator), 'OpenAlex')
      break
    case 'semanticscholar':
      ensure(
        p.doi && /^https:\/\/www\.semanticscholar\.org\/paper\/[0-9a-f]{40}$/.test(credit.locator),
        'Semantic Scholar',
      )
      break
    case 'program':
      ensure(p.doi && credit.locator === p.evidence.publication, 'program')
      break
    default:
      fail('INTEGRITY_FAILED', 'abstract provider')
  }
}

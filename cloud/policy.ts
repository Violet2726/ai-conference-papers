import { isObject, isId } from '../contracts/catalog.ts'
import build from './build.json' with { type: 'json' }
import type { CloudModel } from '../contracts/model.ts'
import type { Order, Source, Task, Output } from '../contracts/translation.ts'
import { hash, requireThat, uuid, Problem } from './http.ts'
import pin from '../paperdata/pin.json' with { type: 'json' }

export const MiB = 1024 ** 2,
  day = 86400000
export const maxOutput = 192 * MiB,
  maxCheckpoint = 24 * MiB
export const capacity = 10
// Optional user budgets use signed 32-bit counters. The worker checks actual
// disk and memory requirements for the selection before any model spending.
export const unbounded = 2147483647
export const limits = {
  max_pdf_bytes: 96000000,
  max_pdf_pages: unbounded,
  preview_pages: unbounded,
  max_active_jobs: capacity,
  requests: unbounded,
  input_tokens: unbounded,
  output_tokens: unbounded,
  seconds: unbounded,
}
export const publishers = [
  'openaccess.thecvf.com',
  'proceedings.neurips.cc',
  'papers.nips.cc',
  'raw.githubusercontent.com',
  'ojs.aaai.org',
  'proceedings.iclr.cc',
  'openreview.net',
  'aclanthology.org',
  'proceedings.mlr.press',
  'dl.acm.org',
  'arxiv.org',
]
export const features = {
  // Receipts are bound to this service, deployment origin and account.
  engine: build.engine,
  instance_id: '32e07b53-858d-4bd0-85e0-e07cc7066569',
  api_version: '1',
  summary: true,
  pdf: true,
  paper_source: true,
  ready: true,
  snapshot: pin.snapshot,
  target_languages: ['zh-CN'],
  limits,
}

function within(x: unknown, max: number, min = 1): x is number {
  return typeof x === 'number' && Number.isSafeInteger(x) && x >= min && x <= max
}
// Rebuild the order from public fields so unknown input, credentials or flags can
// never be spread into job records. The worker validates again with Services.
export function orderFor(raw: unknown, p: CloudModel): Order {
  requireThat(
    isObject(raw) &&
      raw.provider_id === p.id &&
      raw.model === p.model &&
      raw.target_language === 'zh-CN' &&
      raw.rights_confirmed === true &&
      isObject(raw.source),
  )
  const { kind, limits: l, source: s, outputs, pages } = raw
  requireThat(
    isObject(l) &&
      within(l.requests, kind === 'summary' ? 3 : limits.requests) &&
      within(l.seconds, limits.seconds) &&
      within(l.input_tokens, limits.input_tokens, 128) &&
      within(l.output_tokens, limits.output_tokens, 128) &&
      l.max_cost_usd == null,
    'INVALID_LIMITS',
  )
  const common = {
    target_language: 'zh-CN',
    rights_confirmed: true,
    provider_id: p.id,
    model: p.model,
    limits: {
      requests: l.requests,
      seconds: l.seconds,
      input_tokens: l.input_tokens,
      output_tokens: l.output_tokens,
    },
  } as const
  if (kind === 'summary') {
    requireThat(
      s.type === 'text' &&
        isId(s.reader_paper_id) &&
        typeof s.title === 'string' &&
        s.title.trim() &&
        s.title.length <= 1200 &&
        typeof s.abstract === 'string' &&
        s.abstract.length <= 24000 &&
        Array.isArray(outputs) &&
        outputs.length === 1 &&
        outputs[0] === 'text' &&
        pages === undefined,
    )
    return {
      ...common,
      kind,
      source: { type: 'text', reader_paper_id: s.reader_paper_id, title: s.title, abstract: s.abstract },
      outputs: ['text'],
    }
  }
  requireThat(
    kind === 'pdf' &&
      Array.isArray(outputs) &&
      outputs.length >= 1 &&
      outputs.length <= 2 &&
      outputs.every((v) => v === 'bilingual' || v === 'monolingual') &&
      new Set(outputs).size === outputs.length,
  )
  let source: Source
  if (s.type === 'paper') {
    requireThat(s.snapshot === pin.snapshot && isId(s.paper_id), 'SNAPSHOT_MISMATCH', 409)
    source = { type: 'paper', paper_id: s.paper_id, snapshot: pin.snapshot }
  } else {
    requireThat(
      s.type === 'upload' &&
        uuid(s.upload_id) &&
        (s.reader_paper_id === undefined || isId(s.reader_paper_id)),
    )
    source = {
      type: 'upload',
      upload_id: s.upload_id,
      ...(s.reader_paper_id ? { reader_paper_id: s.reader_paper_id } : {}),
    }
  }
  requireThat(
    pages === 'all' ||
      (isObject(pages) &&
        within(pages.first, limits.max_pdf_pages) &&
        within(pages.last, limits.max_pdf_pages, pages.first)),
    'INVALID_PAGE_RANGE',
  )
  return {
    ...common,
    kind,
    source,
    outputs: outputs as Output[],
    pages: pages === 'all' ? pages : { first: Number(pages.first), last: Number(pages.last) },
  }
}
export function initial(id: string, order: Order, now: number): Task {
  const { source, kind, model, provider_id, limits, outputs, target_language } = order
  const time = new Date(now).toISOString()
  return {
    id,
    engine: build.engine,
    kind,
    model,
    provider_id,
    limits,
    outputs,
    target_language,
    pages: order.pages ?? null,
    source:
      source.type === 'text'
        ? { type: 'text', reader_paper_id: source.reader_paper_id }
        : source.type === 'upload' && source.reader_paper_id
          ? { ...source, snapshot: pin.snapshot }
          : source,
    // The public catalog identifies a paper, not the publisher's file bytes.
    // The signed worker result supplies the PDF digest after intake.
    source_sha256:
      source.type === 'text'
        ? hash(JSON.stringify({ abstract: source.abstract.trim(), title: source.title.trim() }))
        : '0'.repeat(64),
    source_pages: null,
    created_at: time,
    updated_at: time,
    expires_at: null,
    progress: { stage: 'queued', percent: 0 },
    status: 'queued',
    artifact_state: 'none',
    available_outputs: [],
    usage_state: 'known',
    usage: {
      model_requests: 0,
      total_tokens: null,
      prompt_tokens: null,
      completion_tokens: null,
      unreported_requests: 0,
      estimated_cost_usd: null,
    },
    quality: null,
    error: null,
  }
}

export function pdfUrl(raw: unknown) {
  requireThat(
    typeof raw === 'string' && raw.length <= 2048 && /^https:\/\//i.test(raw) && !/[\\\s#@]/.test(raw),
    'INVALID_PDF_URL',
  )
  let url: URL
  try {
    url = new URL(raw)
  } catch {
    throw new Problem(422, 'INVALID_PDF_URL')
  }
  requireThat(
    !url.port &&
      !url.username &&
      !url.password &&
      /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/.test(url.hostname) &&
      !/\.(?:localhost|local|internal|home\.arpa)$/.test(url.hostname),
    'EGRESS_DENIED',
    403,
  )
  for (const key of url.searchParams.keys())
    requireThat(!/token|credential|password|signature|key|auth/i.test(key), 'INVALID_PDF_URL')
  if (url.hostname === 'arxiv.org' && url.pathname.startsWith('/abs/'))
    url.pathname = '/pdf/' + url.pathname.slice(5)
  if (url.hostname === 'openreview.net' && url.pathname === '/forum' && url.searchParams.has('id'))
    url.pathname = '/pdf'
  return url
}

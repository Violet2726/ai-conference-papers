import { createHash, createHmac, timingSafeEqual } from 'node:crypto'
import { isObject, isId, isPin } from '../src/data/types.ts'
import { apiBase, type CloudModel } from '../src/translation/endpoint.ts'
import type { Order, Source, Task, Output } from '../src/translation/contract.ts'
import pin from '../data-version.json' with { type: 'json' }

export const MiB = 1024 ** 2,
  day = 86_400_000
function configured(key: string, fallback: number, max: number) {
  const value = Number(process.env[key])
  return Number.isSafeInteger(value) && value > 0 && value <= max ? value : fallback
}
export const retentionDays = configured('ACP_RETENTION_DAYS', 7, 365)
export const receiptDays = retentionDays + 1
export const storageBytes = configured('ACP_STORAGE_MIB', 896, 950) * MiB
export const maxOutput = 192 * MiB
// Single signed uploads stay below the multipart threshold. The isolated
// worker reserves 10 MiB per page in a 4 GiB workspace. Session time includes
// intake, verified publication and shutdown in addition to the translation.
export const limits = {
  max_pdf_bytes: 96_000_000,
  max_pdf_pages: 400,
  preview_pages: 400,
  max_active_jobs: configured('ACP_JOB_SLOTS', 3, 10),
  requests: 4800,
  input_tokens: 5_000_000,
  output_tokens: 1_000_000,
  seconds: 2400,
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
  // Stable across deployments of this reader. The browser also binds receipts to the origin and reader ID.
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

export class Problem extends Error {
  status: number
  constructor(status: number, code: string) {
    super(code)
    this.status = status
  }
}
export function requireThat(ok: unknown, code = 'INVALID_REQUEST', status = 422): asserts ok {
  if (!ok) throw new Problem(status, code)
}
export const hash = (value: string) => createHash('sha256').update(value).digest('hex')
const equal = (a: string, b: string) =>
  isPin(a) && isPin(b) && timingSafeEqual(Buffer.from(a), Buffer.from(b))
export const uuid = (id: unknown): id is string =>
  typeof id === 'string' &&
  /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(id)

export function readers() {
  const keys = [...new Set((process.env.ACP_INVITES ?? '').trim().split(/[,\s]+/))]
  requireThat(
    keys.every(isPin) &&
      process.env.ACP_SANDBOX &&
      process.env.VERCEL_URL &&
      (process.env.BLOB_STORE_ID || process.env.BLOB_READ_WRITE_TOKEN),
    'CLOUD_UNAVAILABLE',
    503,
  )
  return keys.map((secret) => ({ id: hash('reader:' + secret).slice(0, 32), secret }))
}
export type Reader = ReturnType<typeof readers>[number]
const cookie = '__Host-acp-reader'
const sign = (reader: Reader, data: string) =>
  createHmac('sha256', reader.secret).update(data).digest('hex')
export function login(code: unknown) {
  requireThat(typeof code === 'string' && /^[a-zA-Z0-9_-]{43}$/.test(code), 'INVALID_INVITE', 401)
  const reader = readers().find((r) => equal(r.secret, hash(code)))
  requireThat(reader, 'INVALID_INVITE', 401)
  const payload = reader.id + '.' + (Date.now() + 30 * day)
  return {
    reader,
    cookie:
      cookie +
      '=' +
      payload +
      '.' +
      sign(reader, 'login:' + payload) +
      '; Path=/; Secure; SameSite=Strict; HttpOnly; Max-Age=2592000',
  }
}
export const clearCookie = cookie + '=; Path=/; Secure; SameSite=Strict; HttpOnly; Max-Age=0'
export function authenticate(request: Request, opening = false) {
  const value = request.headers
    .get('cookie')
    ?.split(/;\s*/)
    .find((p) => p.startsWith(cookie + '='))
    ?.slice(cookie.length + 1)
  const [id, until, signature] = (value ?? '').split('.')
  const reader = readers().find((r) => r.id === id)
  requireThat(
    reader &&
      Number(until) > Date.now() &&
      signature &&
      equal(signature, sign(reader, 'login:' + id + '.' + until)),
    'CLOUD_SIGN_IN',
    401,
  )
  // A stale tab must not submit a different reader's key after a cookie change.
  requireThat(opening || request.headers.get('x-acp-reader') === id, 'READER_CHANGED', 401)
  return reader
}
export function completion(reader: Reader, id: string) {
  return { owner: reader.id, id, signature: sign(reader, 'complete:' + id) }
}
export function callback(data: Record<string, unknown>) {
  const reader = readers().find((r) => r.id === data.owner)
  requireThat(
    reader &&
      uuid(data.id) &&
      isPin(data.signature) &&
      equal(data.signature, completion(reader, data.id).signature),
    'FORBIDDEN',
    403,
  )
  return { reader, id: data.id }
}

export function profile(body: Record<string, unknown>, discover = false) {
  const p = body.profile
  const key = body.key
  requireThat(
    isObject(p) &&
      typeof p.id === 'string' &&
      /^m[a-f0-9]{32}$/.test(p.id) &&
      typeof p.reasoning === 'boolean',
  )
  const base_url = apiBase(p.base_url)
  requireThat(base_url && base_url === p.base_url, 'EGRESS_DENIED', 403)
  requireThat(typeof key === 'string' && /^[!-~]{8,8192}$/.test(key), 'INVALID_PROVIDER_KEY')
  // Don't forward an invitation accidentally pasted into the model key field.
  if (key.length === 43)
    requireThat(!readers().some((r) => equal(hash(key), r.secret)), 'INVALID_PROVIDER_KEY')
  const model = discover ? 'discovery' : p.model
  requireThat(
    typeof model === 'string' &&
      model.trim() === model &&
      model.length > 0 &&
      model.length <= 200 &&
      !/[\u0000-\u001f\u007f]/.test(model) &&
      !model.includes(key) &&
      !base_url.includes(key) &&
      !p.id.includes(key),
    'INVALID_MODEL',
  )
  requireThat(
    (p.legacy_max_tokens === undefined || typeof p.legacy_max_tokens === 'boolean') &&
      (p.json_mode === undefined || typeof p.json_mode === 'boolean'),
  )
  const profile: CloudModel = {
    id: p.id,
    base_url,
    model,
    reasoning: p.reasoning,
    legacy_max_tokens: p.legacy_max_tokens === true,
    json_mode: p.json_mode !== false,
  }
  return { profile, key }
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
    kind,
    model,
    provider_id,
    limits,
    outputs,
    target_language,
    pages: order.pages ?? null,
    source: source.type === 'text' ? { type: 'text', reader_paper_id: source.reader_paper_id } : source,
    // The public catalog identifies a paper, not the publisher's file bytes.
    // The signed worker result supplies the PDF digest after intake.
    source_sha256:
      source.type === 'text'
        ? hash(JSON.stringify({ abstract: source.abstract.trim(), title: source.title.trim() }))
        : '0'.repeat(64),
    source_pages: null,
    created_at: time,
    updated_at: time,
    expires_at: new Date(now + retentionDays * day).toISOString(),
    progress: { stage: 'startup', percent: 0 },
    status: 'queued',
    artifact_state: 'none',
    available_outputs: [],
    usage_state: 'unknown',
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

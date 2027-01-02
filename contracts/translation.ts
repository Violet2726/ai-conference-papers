import { isId, isObject, isPin, fail } from './catalog.ts'
export const recentJobCount = 40
export type ModelLimits = {
  requests: number
  input_tokens: number
  output_tokens: number
  seconds: number
  max_cost_usd?: number | null
}
export type Limits = ModelLimits & {
  max_pdf_bytes: number
  max_pdf_pages: number
  preview_pages: number
  max_active_jobs: number
}
export type Capabilities = {
  instance_id: string
  engine?: string
  api_version: '1'
  summary: boolean
  pdf: boolean
  paper_source: boolean
  ready: boolean
  snapshot: string | null
  target_languages: string[]
  limits: Limits
}
export type Provider = {
  id: string
  label: string
  models: string[]
  origin: string
  requires_key: boolean
  input_usd_per_million_tokens: number | null
  output_usd_per_million_tokens: number | null
}
export type Session = {
  client_id: string
  label: string
  providers: Provider[]
  limits: Limits
  receipt_hours: number
  retention_hours: number
}
export type Upload = {
  origin?: string
  label?: string
  upload_id: string
  sha256: string
  bytes: number
  pages: number
  expires_at: string | null
}
export type Range = 'all' | { first: number; last: number }
export type Output = 'text' | 'monolingual' | 'bilingual'
export type Source =
  | { type: 'paper'; paper_id: string; snapshot: string }
  | { type: 'upload'; upload_id: string; reader_paper_id?: string }
  | { type: 'text'; title: string; abstract: string; reader_paper_id: string }
export type Order = {
  kind: 'summary' | 'pdf'
  source: Source
  provider_id: string
  model: string
  target_language: 'zh-CN'
  limits: ModelLimits
  rights_confirmed: true
  outputs: Output[]
  pages?: Range
}
export type Reason = {
  code: string
  source_pages?: number[]
  output_pages?: number[]
  fields?: string[]
  terminology_term_count?: number | null
  terminology_terms?: { src: string; tgt: string; source_rows: number; rendered_rows: number }[]
  unverified_block_count?: number | null
  unverified_source_char_share?: number | null
}
export type Task = {
  engine?: string
  profile_version?: number
  temporary_key?: boolean
  retain?: boolean
  source_origin?: string
  source_version?: 'proceedings' | 'review' | 'preprint' | 'uploaded' | 'linked'
  source_match?: 'title' | 'verified' | 'unconfirmed'
  repair_from?: string
  preprint_id?: string
  file_label?: string
  id: string
  kind: 'summary' | 'pdf'
  provider_id: string
  model: string
  target_language: string
  segments?: number
  saved_responses?: number
  resumed_from?: string
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelling' | 'cancelled'
  artifact_state: 'none' | 'available' | 'expired' | 'deleted' | 'unavailable'
  source: {
    type: string
    origin?: string
    arxiv_id?: string
    title_checked?: string
    paper_id?: string
    reader_paper_id?: string
    upload_id?: string
    snapshot?: string
  }
  source_sha256: string
  source_pages: number | null
  pages: Range | null
  created_at: string
  updated_at: string
  published_at?: string
  expires_at: string | null
  limits: ModelLimits
  progress: {
    stage?: string
    percent: number
    page?: number
    page_count?: number
    part_first?: number
    part_last?: number
    blocks_done?: number
    blocks_total?: number
  }
  outputs: Output[]
  available_outputs: Output[]
  usage_state: 'known' | 'partial' | 'unknown'
  usage: {
    model_requests: number
    total_tokens: number | null
    prompt_tokens: number | null
    completion_tokens: number | null
    unreported_requests: number
    retries?: number
    reused?: number
    metrics?: { seconds: Record<string, number>; completed: Record<string, number> }
    estimated_cost_usd: number | null
  }
  error: {
    code: string
    message: string
    stage?: string | null
    http_status?: number | null
    attempts?: number | null
  } | null
  quality: {
    level: 'checked' | 'review' | 'retained_only'
    coverage?: Partial<
      Record<'required' | 'verified' | 'retained' | 'source_pages' | 'checked_pages', number | null>
    > | null
    reasons: Reason[]
    page_mapping: { output_page: number; source_page: number }[]
    semantic_review: 'not_performed'
  } | null
}
export type History = { items: Task[]; next_cursor: string | null }
export type TextArtifact = { title: string; abstract: string; target_language: string }
export const ongoing = (t: Task) => ['queued', 'running', 'cancelling'].includes(t.status)

// The submitted ID stays on the task for provenance. A rejected association
// cannot select an edition, read a bookmark or attach a result to that paper.
export function paperOf(task: Task) {
  if (task.source_match === 'unconfirmed') return
  const { source } = task
  const id = source.type === 'paper' ? source.paper_id : source.reader_paper_id
  if (isId(id)) return id
}

const uuid = /^[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}$/i
const string = (s: unknown): s is string => typeof s === 'string' && s.length > 0 && s.length <= 4096
const number = (n: unknown): n is number => typeof n === 'number' && Number.isFinite(n) && n >= 0
function check(condition: unknown): asserts condition {
  if (!condition) fail('INVALID_SERVICE_RESPONSE')
}
export const isTaskId = (s: unknown): s is string => string(s) && uuid.test(s)
export function uuidOf(s: unknown) {
  check(isTaskId(s))
  return s
}
function limits(s: unknown): s is ModelLimits {
  return (
    isObject(s) &&
    ['requests', 'input_tokens', 'output_tokens', 'seconds'].every(
      (k) => Number.isSafeInteger(s[k]) && Number(s[k]) > 0,
    ) &&
    (s.max_cost_usd == null || number(s.max_cost_usd))
  )
}
function serviceLimits(s: unknown) {
  return (
    isObject(s) &&
    ['max_pdf_bytes', 'max_pdf_pages', 'preview_pages', 'max_active_jobs'].every(
      (k) => Number.isSafeInteger(s[k]) && number(s[k]),
    ) &&
    limits(s)
  )
}
export function capabilities(x: unknown) {
  check(
    isObject(x) &&
      x.api_version === '1' &&
      serviceLimits(x.limits) &&
      ['pdf', 'summary', 'paper_source', 'ready'].every((k) => typeof x[k] === 'boolean') &&
      (x.snapshot === null || isPin(x.snapshot)) &&
      Array.isArray(x.target_languages) &&
      x.target_languages.includes('zh-CN'),
  )
  uuidOf(x.instance_id)
  return x as Capabilities
}
export function session(x: unknown) {
  if (isObject(x) && Array.isArray(x.providers) && !x.providers.length) fail('NO_PROVIDER')
  check(
    isObject(x) &&
      string(x.client_id) &&
      string(x.label) &&
      number(x.retention_hours) &&
      number(x.receipt_hours) &&
      serviceLimits(x.limits) &&
      Array.isArray(x.providers) &&
      x.providers.length &&
      x.providers.every(
        (p) =>
          isObject(p) &&
          string(p.id) &&
          string(p.label) &&
          string(p.origin) &&
          typeof p.requires_key === 'boolean' &&
          Array.isArray(p.models) &&
          p.models.length &&
          p.models.every(string) &&
          (p.input_usd_per_million_tokens == null || number(p.input_usd_per_million_tokens)) &&
          (p.output_usd_per_million_tokens == null || number(p.output_usd_per_million_tokens)),
      ),
  )
  return x as Session
}
export function upload(x: unknown) {
  check(
    isObject(x) &&
      (x.label === undefined || string(x.label)) &&
      isPin(x.sha256) &&
      number(x.bytes) &&
      Number.isSafeInteger(x.pages) &&
      Number(x.pages) > 0 &&
      (x.expires_at === null || string(x.expires_at)),
  )
  uuidOf(x.upload_id)
  return x as Upload
}
const outputs = (
  x: unknown,
  allowed: readonly string[] = ['text', 'bilingual', 'monolingual'],
): x is Output[] =>
  Array.isArray(x) && new Set(x).size === x.length && x.every((v) => allowed.includes(v))
const nonnegativeInteger = (x: unknown): x is number => number(x) && Number.isSafeInteger(x)
const positiveInteger = (x: unknown): x is number => nonnegativeInteger(x) && x > 0
const pageNumbers = (x: unknown): x is number[] | undefined =>
  x === undefined ||
  (Array.isArray(x) && x.every((n, i) => positiveInteger(n) && (i === 0 || n > x[i - 1])))
export function reviewSignals(x: unknown): x is NonNullable<Task['quality']> {
  if (
    !isObject(x) ||
    x.semantic_review !== 'not_performed' ||
    (x.level !== 'checked' && x.level !== 'review' && x.level !== 'retained_only')
  )
    return false
  const mapping = x.page_mapping
  if (
    !Array.isArray(mapping) ||
    !mapping.every(
      (v, i) =>
        isObject(v) &&
        positiveInteger(v.source_page) &&
        v.output_page === i + 1 &&
        v.source_page === mapping[0].source_page + i,
    )
  )
    return false
  const counts = x.coverage
  if (counts != null) {
    if (!isObject(counts)) return false
    const { required, verified, retained, source_pages, checked_pages } = counts
    if (
      (retained != null && !nonnegativeInteger(retained)) ||
      (source_pages != null && source_pages !== mapping.length) ||
      (checked_pages != null &&
        (!nonnegativeInteger(checked_pages) ||
          checked_pages > mapping.length ||
          (x.level === 'checked' && checked_pages !== mapping.length))) ||
      (required != null && !nonnegativeInteger(required)) ||
      (verified != null && !nonnegativeInteger(verified))
    )
      return false
    if (
      required != null &&
      verified != null &&
      (verified > required || (x.level === 'checked' && verified !== required))
    )
      return false
  }
  const mapped = (source: unknown, output: unknown) => {
    if (!pageNumbers(source) || !pageNumbers(output)) return false
    if (
      source?.length &&
      (!mapping.length ||
        source[0]! < mapping[0].source_page ||
        source.at(-1)! > mapping.at(-1).source_page)
    )
      return false
    if (!output?.length) return true
    if (source?.length && source.length !== output.length) return false
    return output.every(
      (p, i) => p <= mapping.length && (!source?.length || mapping[p - 1].source_page === source[i]),
    )
  }
  if (!Array.isArray(x.reasons) || (x.level === 'checked' && x.reasons.length)) return false
  return x.reasons.every(
    (r) =>
      isObject(r) &&
      string(r.code) &&
      mapped(r.source_pages, r.output_pages) &&
      (r.fields === undefined || (Array.isArray(r.fields) && r.fields.every(string))) &&
      (r.terminology_term_count == null || nonnegativeInteger(r.terminology_term_count)) &&
      (r.unverified_block_count == null || nonnegativeInteger(r.unverified_block_count)) &&
      (r.unverified_source_char_share == null ||
        (number(r.unverified_source_char_share) && r.unverified_source_char_share <= 1)) &&
      (r.terminology_terms === undefined ||
        (Array.isArray(r.terminology_terms) &&
          (r.terminology_term_count == null || r.terminology_terms.length <= r.terminology_term_count) &&
          r.terminology_terms.every(
            (term) =>
              isObject(term) &&
              string(term.src) &&
              string(term.tgt) &&
              nonnegativeInteger(term.rendered_rows) &&
              positiveInteger(term.source_rows) &&
              term.rendered_rows <= term.source_rows,
          ))),
  )
}
export function task(x: unknown) {
  check(
    isObject(x) &&
      string(x.model) &&
      string(x.provider_id) &&
      x.target_language === 'zh-CN' &&
      (x.kind === 'summary' || x.kind === 'pdf') &&
      isObject(x.source) &&
      isPin(x.source_sha256) &&
      (x.source_pages == null || positiveInteger(x.source_pages)) &&
      limits(x.limits) &&
      outputs(x.outputs) &&
      outputs(x.available_outputs, x.outputs) &&
      isObject(x.progress) &&
      (x.progress.stage == null || string(x.progress.stage)) &&
      number(x.progress.percent) &&
      x.progress.percent <= 100 &&
      isObject(x.usage) &&
      nonnegativeInteger(x.usage.model_requests) &&
      nonnegativeInteger(x.usage.unreported_requests) &&
      (x.usage.total_tokens == null || nonnegativeInteger(x.usage.total_tokens)) &&
      (x.usage.prompt_tokens == null || nonnegativeInteger(x.usage.prompt_tokens)) &&
      (x.usage.completion_tokens == null || nonnegativeInteger(x.usage.completion_tokens)) &&
      (x.usage.estimated_cost_usd == null || number(x.usage.estimated_cost_usd)) &&
      string(x.created_at) &&
      (x.expires_at === null || string(x.expires_at)),
  )
  uuidOf(x.id)
  check(
    ['queued', 'running', 'cancelling', 'cancelled', 'succeeded', 'failed'].includes(String(x.status)) &&
      ['none', 'available', 'expired', 'deleted', 'unavailable'].includes(String(x.artifact_state)) &&
      ['known', 'partial', 'unknown'].includes(String(x.usage_state)),
  )
  check(
    x.pages == null ||
      x.pages === 'all' ||
      (isObject(x.pages) &&
        positiveInteger(x.pages.first) &&
        positiveInteger(x.pages.last) &&
        x.pages.first <= x.pages.last),
  )
  check(
    x.published_at === undefined ||
      (x.status === 'succeeded' &&
        string(x.published_at) &&
        Number.isFinite(Date.parse(x.published_at))),
  )
  check(x.quality == null || reviewSignals(x.quality))
  if (x.quality?.page_mapping.length) {
    const map = x.quality.page_mapping
    const range = x.pages && x.pages !== 'all' ? x.pages : null
    check(
      x.kind === 'pdf' &&
        map[0]!.source_page === (range?.first ?? 1) &&
        (range
          ? map.at(-1)!.source_page === range.last && (!x.source_pages || range.last <= x.source_pages)
          : !x.source_pages || map.length === x.source_pages),
    )
  }
  check(
    ['text', 'paper', 'upload'].includes(String(x.source.type)) && Object.values(x.source).every(string),
  )
  check(x.file_label === undefined || string(x.file_label))
  check(
    x.source_match === undefined ||
      (string(x.source_match) && ['title', 'verified', 'unconfirmed'].includes(x.source_match)),
  )
  check(
    x.source_version === undefined ||
      (string(x.source_version) &&
        ['proceedings', 'review', 'preprint', 'uploaded', 'linked'].includes(x.source_version)),
  )
  check(
    x.profile_version === undefined ||
      (Number.isSafeInteger(x.profile_version) && Number(x.profile_version) > 0),
  )
  check(x.saved_responses == null || nonnegativeInteger(x.saved_responses))
  if (x.resumed_from != null) uuidOf(x.resumed_from)
  const progress = x.progress
  if (progress.part_first != null)
    check(
      positiveInteger(progress.part_first) &&
        positiveInteger(progress.part_last) &&
        progress.part_first <= progress.part_last &&
        positiveInteger(progress.page_count),
    )
  if (progress.blocks_total != null)
    check(
      positiveInteger(progress.blocks_total) &&
        nonnegativeInteger(progress.blocks_done) &&
        progress.blocks_done <= progress.blocks_total,
    )
  const metrics = x.usage.metrics
  if (metrics != null)
    check(
      isObject(metrics) &&
        isObject(metrics.seconds) &&
        isObject(metrics.completed) &&
        Object.entries(metrics.seconds).every(([k, v]) => /^[a-z_]{1,40}$/.test(k) && number(v)) &&
        Object.entries(metrics.completed).every(
          ([k, v]) => /^[a-z_]{1,40}$/.test(k) && nonnegativeInteger(v),
        ),
    )
  check(x.usage.reused == null || nonnegativeInteger(x.usage.reused))
  check(x.usage.retries == null || nonnegativeInteger(x.usage.retries))
  check(
    x.error == null ||
      (isObject(x.error) &&
        string(x.error.code) &&
        string(x.error.message) &&
        (x.error.stage == null || string(x.error.stage)) &&
        (x.error.http_status == null ||
          (positiveInteger(x.error.http_status) &&
            x.error.http_status >= 100 &&
            x.error.http_status < 600)) &&
        (x.error.attempts == null || (positiveInteger(x.error.attempts) && x.error.attempts <= 3))),
  )
  return x as Task
}
export function publicationSeconds(item: Task) {
  if (!item.published_at) return
  const seconds = (Date.parse(item.published_at) - Date.parse(item.created_at)) / 1000
  if (Number.isFinite(seconds) && seconds >= 0) return seconds
}
export function history(x: unknown): History {
  check(isObject(x) && Array.isArray(x.items) && (x.next_cursor === null || string(x.next_cursor)))
  return { items: x.items.map(task), next_cursor: x.next_cursor }
}
export function translated(x: unknown) {
  check(
    isObject(x) &&
      string(x.title) &&
      typeof x.abstract === 'string' &&
      x.abstract.length <= 150000 &&
      x.target_language === 'zh-CN',
  )
  return x as TextArtifact
}

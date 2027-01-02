import { randomUUID } from 'node:crypto'
import { APIError, type Sandbox } from '@vercel/sandbox'
import { queueRemovals, removeCommitted } from './removals.ts'
import { isObject, isPin } from '../contracts/catalog.ts'
import { task, ongoing, type Task, type Order } from '../contracts/translation.ts'
import { database, type Tx } from './db.ts'
import { Problem, requireThat, uuid, fault, report } from './http.ts'
import { capacity, limits, maxOutput, maxCheckpoint, MiB, publishers } from './policy.ts'
import { notify, publish, type Wake, type Publish } from './queue.ts'
import { jobKey } from './models.ts'
import type { Job } from './jobs.ts'
import { deliveryFor, localTerminal } from './delivery.ts'
import { canShare } from './originals.ts'
import { boot, command, lookup, progress } from './sandbox.ts'
import {
  filesFor,
  keepFiles,
  findUpload,
  grant,
  jobPath,
  manifest,
  signedFile,
  verifyFile,
  saveProgress,
  storeText,
  inlineCheckpoint,
  resumeInput,
  persistFile,
  fileExpiry,
  type StoredFile,
  type FileInfo,
  type Kind,
} from './storage.ts'

// The supervisor leaves time for an in-flight completion, checkpoint and
// publication before the 45 minute Hobby deadline. No extra VM stays alive.
const sessionMs = 2_690_000
const softSeconds = Math.min(
  2110,
  Math.max(10, Math.floor(Number(process.env.ACP_SLICE_SECONDS) || 2110)),
)
type Step = { delay?: number; start?: () => Promise<void>; box?: Sandbox; discard?: string[] }

export function totalUsage(current: Task['usage'], prior: Task['usage'] | null): Task['usage'] {
  if (!prior) return current
  const add = (a: number | null, b: number | null) =>
    a === null && b === null ? null : (a ?? 0) + (b ?? 0)
  const merge = (name: 'seconds' | 'completed') => {
    const a = prior.metrics?.[name] ?? {},
      b = current.metrics?.[name] ?? {}
    return Object.fromEntries(
      [...new Set([...Object.keys(a), ...Object.keys(b)])].map((k) => [k, (a[k] ?? 0) + (b[k] ?? 0)]),
    )
  }
  return {
    ...(current.metrics || prior.metrics
      ? { metrics: { seconds: merge('seconds'), completed: merge('completed') } }
      : {}),
    model_requests: prior.model_requests + current.model_requests,
    total_tokens: add(prior.total_tokens, current.total_tokens),
    prompt_tokens: add(prior.prompt_tokens, current.prompt_tokens),
    completion_tokens: add(prior.completion_tokens, current.completion_tokens),
    unreported_requests: prior.unreported_requests + current.unreported_requests,
    retries: (prior.retries ?? 0) + (current.retries ?? 0),
    // A replay of an earlier replay doesn't represent a new saved completion.
    reused: Math.max(prior.reused ?? 0, current.reused ?? 0),
    estimated_cost_usd: null,
  }
}
function provenance(item: Task, origin: unknown) {
  if (item.source.type === 'paper' && typeof origin === 'string' && publishers.includes(origin)) {
    item.source_origin = origin
    item.source_version =
      origin === 'arxiv.org' ? 'preprint' : origin === 'openreview.net' ? 'review' : 'proceedings'
  }
}
function observed(job: Job, item: Task): Task {
  const before = job.task
  requireThat(
    item.id === job.id &&
      item.kind === before.kind &&
      item.provider_id === job.profile.id &&
      item.model === job.profile.model &&
      item.target_language === before.target_language &&
      (item.engine === undefined || item.engine === before.engine) &&
      item.outputs.length === before.outputs.length &&
      before.outputs.every((k) => item.outputs.includes(k)) &&
      (before.source_sha256 === '0'.repeat(64) || before.source_sha256 === item.source_sha256),
    'INVALID_RESULT',
    503,
  )
  provenance(before, item.source.origin)
  if (item.source.arxiv_id && /^\d{4}\.\d{4,5}v\d+$/.test(item.source.arxiv_id)) {
    before.preprint_id = item.source.arxiv_id
    before.source_version = 'preprint'
  }
  if (item.source_match === 'unconfirmed') before.source_match = 'unconfirmed'
  else if (!before.source_match && item.source.title_checked === 'true') before.source_match = 'title'
  const usage = totalUsage(item.usage, job.previous_usage)
  const state = usage.unreported_requests
    ? usage.model_requests > usage.unreported_requests
      ? 'partial'
      : 'unknown'
    : item.usage_state
  return {
    ...before,
    ...item,
    source: before.source,
    ...(before.source_match ? { source_match: before.source_match } : {}),
    ...(before.file_label ? { file_label: before.file_label } : {}),
    pages: before.pages,
    limits: before.limits,
    created_at: before.created_at,
    expires_at: null,
    usage,
    usage_state: state,
    progress:
      job.previous_usage && ongoing(item) && item.progress.percent < before.progress.percent
        ? { stage: 'restore', percent: before.progress.percent }
        : { ...item.progress, percent: Math.max(item.progress.percent, before.progress.percent) },
    segments: before.segments ?? 1,
    ...(before.saved_responses ? { saved_responses: before.saved_responses } : {}),
    ...(before.resumed_from ? { resumed_from: before.resumed_from } : {}),
  }
}
export function stopped(t: Task, code: string, unknown = false): Task {
  const status = code === 'TASK_CANCELLED' ? 'cancelled' : 'failed'
  return {
    ...t,
    status,
    available_outputs: [],
    quality: null,
    artifact_state: 'none',
    progress: { ...t.progress, stage: status },
    usage_state: unknown ? 'unknown' : t.usage_state,
    error: {
      code,
      message: 'Review task details before submitting another request.',
      stage: t.progress.stage ?? null,
    },
  }
}
function spec(value: unknown, max: number): FileInfo {
  requireThat(
    isObject(value) &&
      isPin(value.sha256) &&
      typeof value.bytes === 'number' &&
      Number.isSafeInteger(value.bytes) &&
      value.bytes > 0 &&
      value.bytes <= max,
    'INVALID_RESULT',
    503,
  )
  return { sha256: value.sha256, bytes: value.bytes }
}
function checkpointSpec(raw: unknown) {
  const saved = spec(raw, maxCheckpoint)
  requireThat(
    isObject(raw) && typeof raw.count === 'number' && Number.isSafeInteger(raw.count) && raw.count > 0,
    'INVALID_RESULT',
    503,
  )
  return { ...saved, count: raw.count }
}

async function prepare(tx: Tx, job: Job, attempt: string) {
  const { owner, id, request, profile } = job
  const pdf = request.kind === 'pdf'
  const own = await filesFor(tx, owner, id)
  const parent = job.task.resumed_from ?? job.task.repair_from
  const previous = parent ? await filesFor(tx, owner, parent) : []
  const checkpoint =
    own.find((f) => f.kind === 'checkpoint') ??
    (job.task.resumed_from ? previous.find((f) => f.kind === 'checkpoint') : undefined)
  const stored = own.find((f) => f.kind === 'original')
  const input =
    request.source.type === 'upload'
      ? await findUpload(tx, owner, request.source.upload_id)
      : (stored ?? previous.find((f) => f.kind === 'original'))
  requireThat(!(job.task.resumed_from || job.previous_usage) || checkpoint, 'RESUME_UNAVAILABLE', 410)
  if (parent || job.previous_usage)
    requireThat(input && input.sha256 === job.task.source_sha256, 'RESUME_UNAVAILABLE', 410)
  const lifetime = pdf ? sessionMs : 295000
  const sign = (kind: Kind | 'result', max: number) =>
    grant(jobPath(owner, id, attempt, kind), 'put', lifetime + 60000, max)
  const output: Record<string, string> = {}
  for (const k of request.outputs) if (k !== 'text') output[k] = await sign(k, maxOutput)
  const fetchOriginal = request.source.type === 'paper' && !input
  if (request.source.type === 'paper' && !stored)
    output.original = await sign('original', limits.max_pdf_bytes)
  const resume = checkpoint
    ? {
        ...(await resumeInput(tx, owner, checkpoint)),
        count: checkpoint.responses,
        source_sha256: job.task.source_sha256,
      }
    : undefined
  const source = input ? await signedFile(input, 300000) : undefined
  const offer =
    request.source.type === 'paper' && !stored && (await canShare(tx, owner, request.source.paper_id))
  const delivery = deliveryFor(id, attempt, offer)
  // Blob is a backup for a summary. A failing signer should not disable
  // the authenticated database channel or local VM recovery.
  const finish = await sign('result', 2 * MiB).catch((e) => {
    if (pdf) throw e
    report('delivery.backup_unavailable', { job: id, code: fault(e) }, 'warn')
    return undefined
  })
  const save = pdf ? await sign('checkpoint', maxCheckpoint) : undefined
  const hosts = [
    profile.base_url,
    delivery.result,
    finish,
    ...Object.values(output),
    source?.url,
    resume && 'url' in resume ? resume.url : undefined,
    save,
  ].flatMap((url) => (url ? [new URL(url).hostname] : []))
  const order = {
    ...request,
    limits: { ...request.limits, seconds: Math.min(request.limits.seconds, pdf ? 2400 : 225) },
  }
  const data = {
    action: 'translate',
    id,
    profile,
    order,
    output,
    delivery,
    finish,
    input: source,
    publishers: fetchOriginal ? publishers : [],
    checkpoint: save,
    resume,
    slice_seconds: pdf ? softSeconds : undefined,
  }
  return { data, lifetime, hosts: fetchOriginal ? [...hosts, ...publishers] : hosts }
}
// Commit a unique VM name and reserve capacity before crossing the Sandbox
// boundary. A replay can always find a VM, even if create() lost its response.
async function reserveAttempt(tx: Tx, job: Job): Promise<Step> {
  await tx`select pg_advisory_xact_lock(917437)`
  const [slots] =
    await tx`select count(*)::int as used from jobs where attempt is not null and status in ('running','cancelling')`
  if (slots!.used >= capacity) return { delay: 20 }
  job.attempt = randomUUID()
  job.deadline = new Date(Date.now() + sessionMs)
  job.task = {
    ...job.task,
    status: 'running',
    progress: { stage: 'startup', percent: job.task.progress.percent },
  }
  return { delay: 0 }
}

async function dispatch(tx: Tx, job: Job): Promise<Step> {
  const attempt = job.attempt!
  let box: Sandbox | undefined
  try {
    const plan = await prepare(tx, job, attempt)
    box = await boot(attempt, plan.hosts, plan.lifetime, job.task.kind === 'pdf', job.image ?? undefined)
    const cmd = await command(box, job.task.engine, job.task.source.snapshot)
    const key = await jobKey(tx, job)
    job.attempt = attempt
    job.command = cmd.cmdId
    job.deadline = new Date(Date.now() + plan.lifetime)
    job.task = {
      ...job.task,
      status: 'running',
      segments: (job.task.segments ?? 0) + 1,
      progress: { stage: plan.data.resume ? 'restore' : 'startup', percent: job.task.progress.percent },
    }
    // Send the private input once, only after the command ID and its
    // observation deadline are durable. A lost stdin ACK never authorizes a POST.
    return {
      delay: job.task.kind === 'pdf' ? 10 : 5,
      box,
      async start() {
        try {
          await cmd.writeStdin(JSON.stringify({ ...plan.data, key }) + '\n')
        } finally {
          await cmd.closeStdin().catch(() => {})
        }
      },
    }
  } catch (e) {
    report('sandbox.start_failed', { job: job.id, tick: job.tick, code: fault(e) }, 'warn')
    // No input went to this command. Before freeing its slot, reconcile a
    // possible successful create that returned a timeout or a name conflict.
    const allocated = box ?? (e instanceof Problem ? undefined : await lookup(attempt))
    if (allocated && ['pending', 'running'].includes(allocated.status)) await allocated.stop()
    job.attempt = job.command = job.deadline = null
    job.task = {
      ...job.task,
      status: 'queued',
      progress: { stage: 'queued', percent: job.task.progress.percent },
    }
    if (e instanceof APIError && [409, 429].includes(e.response.status)) return { delay: 25 }
    if (e instanceof APIError && e.response.status === 402) job.task = stopped(job.task, 'CLOUD_QUOTA')
    else if (e instanceof Problem) job.task = stopped(job.task, e.message)
    else if (job.tick < 6) return { delay: 5 * (job.tick + 1) }
    else job.task = stopped(job.task, 'CLOUD_START_FAILED')
    return {}
  }
}

export function remaining(order: Order, row: Record<string, unknown>, count: number): Order | undefined {
  const { reserved, elapsed } = row
  requireThat(
    Array.isArray(reserved) &&
      reserved.length === 2 &&
      reserved.every((v) => Number.isSafeInteger(v) && v >= 0) &&
      typeof elapsed === 'number' &&
      Number.isSafeInteger(elapsed) &&
      elapsed > 0,
    'INVALID_RESULT',
    503,
  )
  const l = order.limits
  const next = {
    requests: l.requests - count,
    input_tokens: l.input_tokens - reserved[0],
    output_tokens: l.output_tokens - reserved[1],
    seconds: l.seconds - elapsed,
  }
  if (next.requests < 1 || next.input_tokens < 128 || next.output_tokens < 128 || next.seconds < 1)
    return
  return { ...order, limits: next }
}

async function collectOriginal(tx: Tx, job: Job, original: unknown, existing: StoredFile[]) {
  if (!original || job.request.source.type !== 'paper') return
  const info = spec(original, limits.max_pdf_bytes)
  requireThat(info.sha256 === job.task.source_sha256, 'INVALID_RESULT', 503)
  const linked = existing.find((f) => f.kind === 'original')
  if (linked) {
    requireThat(linked.sha256 === info.sha256 && linked.bytes === info.bytes, 'INVALID_RESULT', 503)
    return
  }
  const path = jobPath(job.owner, job.id, job.attempt!, 'original')
  await verifyFile(path, info)
  await persistFile(tx, job.owner, job.id, 'original', path, info, fileExpiry())
  if (job.task.source_pages)
    await tx`update files set pages=${job.task.source_pages} where owner=${job.owner} and job=${job.id} and kind='original'`
}

async function checkpointLive(
  tx: Tx,
  job: Job,
  box: Sandbox,
  row: Record<string, unknown>,
  files: StoredFile[],
) {
  if (!row.checkpoint || job.task.kind !== 'pdf') return []
  const cp = checkpointSpec(row.checkpoint)
  const prior = files.find((f) => f.kind === 'checkpoint')
  if (prior?.sha256 === cp.sha256 || (prior && cp.count < (prior.responses ?? 0) + 5)) return []
  // Read a single atomically replaced file. A mismatched digest means another
  // response arrived between observations. Wait for the next coherent pair.
  const data = await box.readFileToBuffer({ path: '/tmp/translation-checkpoint.json' })
  if (!data) return []
  if (!(await saveProgress(tx, job.owner, job.id, job.attempt!, data, cp))) return []
  job.task.saved_responses = cp.count
  return prior?.path ? [prior.path] : []
}

async function settle(tx: Tx, job: Job, record: unknown, box?: Sandbox): Promise<Step> {
  const { owner, id } = job
  const path = (kind: Kind | 'result') => jobPath(owner, id, job.attempt!, kind)
  const files = await filesFor(tx, owner, id)
  let checkpoint = files.find((f) => f.kind === 'checkpoint')
  const discard: string[] = job.result ? [] : [path('result')]
  if (!isObject(record)) {
    job.task = stopped(job.task, 'MODEL_RESULT_UNKNOWN', true)
  } else if (typeof record.code === 'string' && /^[A-Z_]+$/.test(record.code)) {
    job.task = stopped(job.task, record.code, record.before_model !== true)
    provenance(job.task, record.origin)
    const error = job.task.error!
    if (
      typeof record.stage === 'string' &&
      ['source', 'fetch', 'preflight', 'restore', 'startup', 'publish'].includes(record.stage)
    )
      error.stage = record.stage
    if (typeof record.http_status === 'number' && record.http_status >= 100 && record.http_status <= 599)
      error.http_status = record.http_status
    if (typeof record.attempts === 'number' && record.attempts >= 1 && record.attempts <= 3)
      error.attempts = record.attempts
  } else {
    const part = task(record.task)
    requireThat(!ongoing(part) && isObject(record.files), 'INVALID_RESULT', 503)
    job.task = observed(job, part)
    await collectOriginal(tx, job, record.original, files)
    if (part.status === 'succeeded') {
      requireThat(
        part.artifact_state === 'available' &&
          part.available_outputs.length === job.task.outputs.length &&
          job.task.outputs.every((k) => part.available_outputs.includes(k)),
        'INVALID_RESULT',
        503,
      )
      requireThat(
        job.request.source.type !== 'paper' ||
          record.original ||
          files.some((f) => f.kind === 'original'),
        'INVALID_RESULT',
        503,
      )
      const expiry = fileExpiry()
      const expected = record.files
      // No output row is published until all files pass byte and digest checks.
      const verified = await Promise.all(
        job.task.outputs.map(async (kind) => {
          const item = expected[kind]
          const info = spec(item, kind === 'text' ? MiB : maxOutput)
          if (kind === 'text') {
            requireThat(part.kind === 'summary' && isObject(item), 'INVALID_RESULT', 503)
            await storeText(tx, owner, id, info, item.content)
          } else await verifyFile(path(kind), info)
          return { kind, info }
        }),
      )
      for (const { kind, info } of verified)
        if (kind !== 'text') await persistFile(tx, owner, id, kind, path(kind), info, expiry)
      if (checkpoint) {
        await tx`delete from files where owner=${owner} and id=${checkpoint.id}`
        if (checkpoint.path) discard.push(checkpoint.path)
        checkpoint = undefined
      }
      if (job.task.retain && part.kind === 'pdf') {
        await keepFiles(
          tx,
          owner,
          (await filesFor(tx, owner, id)).filter((f) => f.kind !== 'checkpoint'),
        )
      }
      job.task.expires_at = part.kind === 'summary' || job.task.retain ? null : expiry.toISOString()
      delete job.task.saved_responses
    } else if (record.checkpoint && part.kind === 'pdf') {
      const cp = checkpointSpec(record.checkpoint)
      const location =
        isObject(record.checkpoint) && record.checkpoint.content !== undefined
          ? inlineCheckpoint(cp, record.checkpoint.content)
          : path('checkpoint')
      if (typeof location === 'string') await verifyFile(location, cp)
      await persistFile(tx, owner, id, 'checkpoint', location, cp, fileExpiry(), cp.count)
      if (checkpoint?.path) discard.push(checkpoint.path)
      checkpoint = undefined
      job.task.saved_responses = cp.count
      job.task.expires_at = fileExpiry().toISOString()
      if (
        record.continue === true &&
        part.error?.code === 'CHECKPOINT_READY' &&
        part.usage.model_requests > 0
      ) {
        const next = remaining(job.request, record, part.usage.model_requests)
        if (next) {
          job.request = next
          job.previous_usage = job.task.usage
          job.task = {
            ...job.task,
            status: 'queued',
            error: null,
            expires_at: null,
            progress: { stage: 'restore', percent: job.task.progress.percent },
          }
        } else job.task = stopped(job.task, 'MODEL_BUDGET_EXCEEDED')
      }
    }
  }
  if (checkpoint) {
    job.task.saved_responses = checkpoint.responses!
    job.task.expires_at = checkpoint.expires_at?.toISOString() ?? null
  }
  job.command = job.attempt = job.deadline = null
  return { discard, ...(box ? { box } : {}), ...(job.task.status === 'queued' ? { delay: 1 } : {}) }
}
async function observe(tx: Tx, job: Job): Promise<Step> {
  const box = await lookup(job.attempt!)
  if (job.result) return settle(tx, job, JSON.parse(job.result.toString('utf8')), box)
  // If neither remote acknowledgement arrived, the VM still holds the record.
  // Commit it in its own tick before any verification can stop the VM.
  const capture = (value: unknown): Step => {
    job.result = localTerminal(value, job.id)
    report('delivery.recovered', { job: job.id, stage: 'sandbox' }, 'warn')
    return { delay: 0 }
  }
  let row: Record<string, unknown> | undefined
  if (box?.status === 'pending' && job.deadline && job.deadline.getTime() > Date.now())
    return { delay: 5 }
  if (box?.status === 'running') {
    row = await progress(box)
    if (row?.terminal) return capture(row.terminal)
    if (!row?.finished && job.deadline && job.deadline.getTime() > Date.now()) {
      const cmd = await box.getCommand(job.command!)
      if (cmd.exitCode === null) {
        if (row?.task) {
          const item = task(row.task)
          requireThat(ongoing(item), 'INVALID_RESULT', 503)
          job.task = observed(job, item)
          const files = await filesFor(tx, job.owner, job.id)
          await collectOriginal(tx, job, row.original, files)
          const discard = await checkpointLive(tx, job, box, row, files)
          return {
            discard,
            delay:
              job.task.kind === 'summary' ||
              ['render', 'verify', 'publish'].includes(item.progress.stage ?? '')
                ? 4
                : 14,
          }
        }
        if (
          typeof row?.stage === 'string' &&
          ['startup', 'source', 'fetch', 'restore', 'preflight'].includes(row.stage)
        )
          job.task.progress.stage = row.stage
        return { delay: 5 }
      }
    }
  }
  const final = await manifest(jobPath(job.owner, job.id, job.attempt!, 'result'))
  if (!final && box?.status === 'running') row = await progress(box)
  if (!final && row?.terminal) return capture(row.terminal)
  if (final) report('delivery.recovered', { job: job.id, stage: 'blob' }, 'warn')
  return settle(tx, job, final, box)
}

async function abort(tx: Tx, job: Job): Promise<Step> {
  const box = job.attempt
    ? await lookup(job.attempt).catch((e) => {
        if (!job.deadline || Date.now() < job.deadline.getTime() + 60000) throw e
        return undefined
      })
    : undefined
  if (box?.status === 'running') {
    const row = await progress(box).catch(() => undefined)
    if (row?.task) {
      try {
        job.task = observed(job, task(row.task))
      } catch {
        report('sandbox.cancel', { job: job.id, code: 'INVALID_RESULT' }, 'warn')
      }
    }
    if (job.command)
      await box
        .getCommand(job.command)
        .then((cmd) => cmd.kill('SIGKILL'))
        .catch(() => {})
  }
  if (box && ['pending', 'running'].includes(box.status)) await box.stop()
  const files = await filesFor(tx, job.owner, job.id)
  const discard = files.flatMap((f) => (f.path && f.kind !== 'original' ? [f.path] : []))
  if (job.attempt) {
    for (const kind of [...job.task.outputs, 'checkpoint', 'result', 'original'] as const)
      discard.push(jobPath(job.owner, job.id, job.attempt, kind))
  }
  await tx`delete from files where owner=${job.owner} and job=${job.id} and kind<>'original'`
  // The physical source may still back other jobs. The scheduled sweep
  // checks all remaining references before deleting an expired lease.
  await tx`update files set expires_at=now() where owner=${job.owner} and job=${job.id} and kind='original'`
  job.task = stopped(job.task, 'TASK_CANCELLED', !!job.command)
  delete job.task.saved_responses
  job.command = job.attempt = job.deadline = null
  return { discard }
}
export async function advance(message: Wake, delivery = 1, enqueue: Publish = publish) {
  requireThat(uuid(message.id) && Number.isInteger(message.tick), 'INVALID_OPERATION')
  let stage: Step | undefined
  let phase = 'database'
  const start = Date.now()
  try {
    await database().begin(async (tx) => {
      const [job] = await tx<Job[]>`select * from jobs where id=${message.id} for update`
      if (!job || !ongoing(job.task) || job.tick !== message.tick) return
      const before = job.task.progress.stage
      phase =
        job.task.status === 'cancelling'
          ? 'cancel'
          : job.command
            ? 'observe'
            : job.attempt
              ? 'sandbox'
              : 'reserve'
      try {
        if (job.task.status === 'cancelling') stage = await abort(tx, job)
        else if (job.command) stage = await observe(tx, job)
        else if (job.attempt) stage = await dispatch(tx, job)
        else stage = await reserveAttempt(tx, job)
        if (stage.box && !stage.start && ['running', 'pending'].includes(stage.box.status))
          await stage.box.stop()
      } catch (e) {
        report(
          'job.interrupted',
          { job: job.id, tick: job.tick, stage: phase, delivery, code: fault(e) },
          'warn',
        )
        // Never re-feed a command. Failed observations can wait for the
        // terminal manifest, and cancellation remains possible during outages.
        if (delivery < 5 || job.task.status === 'cancelling') throw e
        if (job.attempt && job.deadline && Date.now() < job.deadline.getTime() + 60000) {
          const box = await lookup(job.attempt)
          if (box && ['running', 'pending'].includes(box.status)) await box.stop()
        }
        job.task = stopped(
          job.task,
          e instanceof Problem ? e.message : 'MODEL_RESULT_UNKNOWN',
          !!job.command,
        )
        job.command = job.attempt = job.deadline = null
        stage = {}
      }
      job.task.updated_at = new Date().toISOString()
      // Subsequent retention changes update the task without moving the
      // original publication instant. Include queue time and final verification.
      if (job.task.status === 'succeeded') job.task.published_at = job.task.updated_at
      if (stage.discard?.length) stage.discard = await queueRemovals(tx, job.owner, stage.discard)
      const next = job.tick + 1
      const due = stage.delay === undefined ? null : new Date(Date.now() + stage.delay * 1000)
      await tx`update jobs set task=${tx.json(job.task)},request=${tx.json(job.request)},attempt=${job.attempt},
        command=${job.command},deadline=${job.deadline},tick=${next},updated_at=now(),wake_at=${due},
        result=${job.command ? job.result : null},
        previous_usage=${job.previous_usage ? tx.json(job.previous_usage) : null},
        one_time_key=case when ${ongoing(job.task)} then one_time_key else null end where id=${job.id}`
      if (before !== job.task.progress.stage || !ongoing(job.task) || stage.start)
        report(
          'job.transition',
          {
            job: job.id,
            tick: next,
            stage: job.task.error?.stage ?? job.task.progress.stage,
            code: job.task.error?.code ?? job.task.status,
            calls: job.task.usage.model_requests,
            ms: Date.now() - start,
            ...(job.task.error?.http_status ? { status: job.task.error.http_status } : {}),
          },
          job.task.status === 'failed' ? 'warn' : 'info',
        )
    })
  } catch (e) {
    if (stage?.start) await stage.box?.stop().catch(() => {})
    report(
      'job.retry',
      { job: message.id, tick: message.tick, stage: phase, delivery, code: fault(e) },
      'warn',
    )
    throw e
  }
  if (!stage) return
  if (stage.start)
    await stage
      .start()
      .catch((e) =>
        report(
          'sandbox.input_unconfirmed',
          { job: message.id, tick: message.tick, code: fault(e) },
          'warn',
        ),
      )
  if (stage.delay !== undefined)
    await notify({ id: message.id, tick: message.tick + 1 }, stage.delay, enqueue)
  if (stage.discard?.length) await removeCommitted(stage.discard)
}

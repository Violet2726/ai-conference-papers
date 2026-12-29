import { randomUUID } from 'node:crypto'
import { APIError, Sandbox } from '@vercel/sandbox'
import { del } from '@vercel/blob'
import { task, ongoing, type Task, type Order } from '../src/translation/contract.ts'
import { isObject, isPin } from '../src/data/types.ts'
import {
  Problem,
  requireThat,
  hash,
  completion,
  publishers,
  initial,
  limits,
  MiB,
  day,
  type Reader,
  type profile,
} from './policy.ts'
import { cwd, python } from './runtime.ts'
import {
  read,
  change,
  readJSON,
  filePath,
  deleteFiles,
  findJob,
  findUpload,
  receipt,
  admit,
  inputFor,
  grant,
  type Job,
  type Files,
  type Kind,
  type Store,
} from './storage.ts'

type Credentials = ReturnType<typeof profile>
const name = (id: string) => 'acp-' + id
const maxOutput = 140 * MiB
const state = '/tmp/translation-state.json'
const startGrace = 120_000
const blocked = [
  '0.0.0.0/8',
  '10.0.0.0/8',
  '100.64.0.0/10',
  '127.0.0.0/8',
  '169.254.0.0/16',
  '172.16.0.0/12',
  '192.168.0.0/16',
  '198.18.0.0/15',
  '224.0.0.0/4',
  '240.0.0.0/4',
]
async function boot(id: string, hosts: string[], timeout: number, large: boolean) {
  return Sandbox.create({
    name: name(id),
    region: 'iad1',
    source: { type: 'snapshot', snapshotId: process.env.ACP_SANDBOX! },
    resources: { vcpus: large ? 2 : 1 },
    persistent: false,
    timeout,
    networkPolicy: { allow: [...new Set(hosts)], subnets: { deny: blocked } },
  })
}

async function command(box: Sandbox) {
  return box.runCommand({
    cmd: '/usr/bin/unshare',
    args: [...python, '.venv/bin/python', '-IB', '-m', 'scisvc.cloud'],
    cwd,
    sudo: true,
    stdin: true,
    detached: true,
  })
}
async function run(box: Sandbox, input: unknown, before?: (id: string) => Promise<void>) {
  const cmd = await command(box)
  // Commit the command ID before a single credential byte can be consumed.
  if (before) await before(cmd.cmdId)
  await cmd.writeStdin(JSON.stringify(input) + '\n')
  await cmd.closeStdin().catch(() => {})
  return cmd
}
async function progress(box: Sandbox) {
  const data = await box.readFileToBuffer({ path: state })
  if (!data) return
  const row: unknown = JSON.parse(data.toString('utf8'))
  requireThat(isObject(row), 'WORKER_SHUTDOWN', 503)
  return row
}
export async function check(
  reader: Reader,
  action: 'test' | 'models' | 'inspect',
  value: Credentials | string,
) {
  const id = randomUUID()
  const timeout = action === 'models' ? 45_000 : 155_000
  const upload = await change(reader, (d) => {
    admit(d, 'check')
    const upload = typeof value === 'string' ? findUpload(d, value) : undefined
    d.check = { id, until: Date.now() + timeout + 30_000 }
    return upload
  })
  let box: Sandbox | undefined
  try {
    const data = typeof value === 'string' ? { input: await inputFor(reader, upload!) } : value
    const host = new URL('input' in data ? data.input.url : data.profile.base_url).hostname
    box = await boot(id, [host], timeout, action === 'inspect')
    const cmd = await run(box, { action, ...data })
    const done = await cmd.wait()
    requireThat(done.exitCode === 0, 'WORKER_SHUTDOWN', 503)
    const result = await progress(box)
    requireThat(result, 'WORKER_SHUTDOWN', 503)
    if (typeof result.code === 'string') throw new Problem(422, result.code)
    if (upload) {
      requireThat(
        result.sha256 === upload.sha256 &&
          result.bytes === upload.bytes &&
          typeof result.pages === 'number' &&
          Number.isSafeInteger(result.pages) &&
          result.pages > 0 &&
          result.pages <= limits.max_pdf_pages,
        'INVALID_PDF',
      )
      const pages = result.pages
      return await change(reader, (d) => {
        const item = findUpload(d, upload.upload_id)
        item.pages = pages
        // Access never outlives the original object's TTL, even across UTC midnight.
        item.expires_at = new Date(Date.parse(item.expires_at) - 15 * 60_000 + day).toISOString()
        if (d.check?.id === id) delete d.check
        return item
      })
    }
    return result
  } finally {
    await box?.stop().catch(() => {})
    await change(reader, (d) => {
      if (d.check?.id === id) delete d.check
    })
  }
}

function interrupted(t: Task, code: string): Task {
  const status = code === 'TASK_CANCELLED' ? 'cancelled' : 'failed'
  return {
    ...t,
    status,
    artifact_state: 'none',
    available_outputs: [],
    quality: null,
    usage_state: 'unknown',
    progress: { stage: status, percent: 0 },
    updated_at: new Date().toISOString(),
    error: { code, message: 'No automatic retry. Check usage before submitting again.' },
  }
}
async function lookup(id: string) {
  try {
    return await Sandbox.get({ name: name(id), resume: false })
  } catch (e) {
    if (e instanceof APIError && e.response.status === 404) return
    throw e
  }
}
async function stop(id: string) {
  const box = await lookup(id)
  if (box && ['running', 'pending'].includes(box.status)) await box.stop()
}
export function completed(job: Job, record: unknown): { task: Task; files: Files } {
  // The conditional write that first commits completion or cancellation wins.
  // A process disappearing during shutdown can report a secondary IPC failure.
  if (job.task.status === 'cancelling') {
    return { task: interrupted(job.task, 'TASK_CANCELLED'), files: {} }
  }
  if (isObject(record)) {
    if (typeof record.code === 'string' && /^[A-Z_]+$/.test(record.code))
      return { task: interrupted(job.task, record.code), files: {} }
    const item = task(record.task)
    requireThat(
      item.id === job.task.id && !ongoing(item) && isObject(record.files),
      'INVALID_RESULT',
      503,
    )
    const files: Files = {}
    if (item.status === 'succeeded') {
      const kinds: Kind[] = [...job.task.outputs]
      if (job.task.source.type === 'paper') kinds.push('original')
      for (const kind of kinds) {
        const spec = record.files[kind]
        requireThat(
          isObject(spec) &&
            isPin(spec.sha256) &&
            typeof spec.bytes === 'number' &&
            spec.bytes > 0 &&
            Number.isSafeInteger(spec.bytes) &&
            spec.bytes <= maxOutput,
          'INVALID_RESULT',
          503,
        )
        if (kind === 'original' && spec.sha256 !== item.source_sha256) {
          return { task: interrupted(item, 'ARTIFACT_UNAVAILABLE'), files: {} }
        }
        files[kind] = { bytes: spec.bytes, sha256: spec.sha256 }
      }
    }
    return { task: { ...item, created_at: job.task.created_at, expires_at: job.task.expires_at }, files }
  }
  const code = Date.now() > job.deadline ? 'TASK_TIMEOUT' : 'WORKER_SHUTDOWN'
  return { task: interrupted(job.task, code), files: {} }
}
// The manifest is written last. Losing the callback, the tab or the entire VM after
// that commit does not lose the translation. Nothing here ever resubmits a job.
async function settle(reader: Reader, job: Job, notified = false) {
  const id = job.task.id
  const path = filePath(reader, id, 'result')
  const final = await readJSON<unknown>(path)
  requireThat(final || !notified, 'PUBLISH_PENDING', 503)
  const item = await change(reader, (d) => {
    const saved = findJob(d, id)
    if (ongoing(saved.task)) {
      Object.assign(saved, completed(saved, final?.data), { reserve: 0 })
      delete saved.command
    }
    return saved.task
  })
  if (item.status !== 'succeeded') await deleteFiles(reader, id).catch(() => {})
  else if (final) await del(path).catch(() => {})
  await stop(id).catch(() => {})
  return item
}
export async function notify(reader: Reader, id: string) {
  const { data } = await read(reader)
  const job = findJob(data, id)
  if (ongoing(job.task)) await settle(reader, job, true)
}
export async function refresh(reader: Reader, job: Job): Promise<Task> {
  const t = job.task
  if (!ongoing(t)) return t
  const starting = !job.command && Date.now() - Date.parse(t.created_at) < startGrace
  if (starting && t.status !== 'cancelling') return t
  const box = await lookup(t.id)
  if (box?.status === 'pending') return t
  if (box?.status === 'running') {
    if (t.status === 'cancelling' || Date.now() > job.deadline || !job.command) {
      if (job.command) {
        // Terminate the complete process tree before tearing down its channels.
        await box
          .getCommand(job.command)
          .then((cmd) => cmd.kill('SIGKILL'))
          .catch(() => {})
      }
      await box.stop()
    } else {
      try {
        const row = await progress(box)
        if (row?.finished === true) return await settle(reader, job, true)
        const cmd = await box.getCommand(job.command)
        if (cmd.exitCode === null) {
          if (!row?.task) return t
          const item = task(row.task)
          requireThat(item.id === t.id && ongoing(item), 'INVALID_RESULT', 503)
          return { ...item, created_at: t.created_at, expires_at: t.expires_at }
        }
      } catch (e) {
        if (!(e instanceof APIError && e.response.status === 404)) throw e
        if ((await lookup(t.id))?.status === 'running') throw e
      }
    }
  }
  return settle(reader, job)
}
export async function cancel(reader: Reader, id: string) {
  const prior = findJob((await read(reader)).data, id)
  if (!ongoing(prior.task)) return prior.task
  const observed = await refresh(reader, prior).catch(() => prior.task)
  if (!ongoing(observed)) return observed
  const job = await change(reader, (d) => {
    const j = findJob(d, id)
    if (ongoing(j.task)) j.task = { ...observed, status: 'cancelling', usage_state: 'unknown' }
    return j
  })
  return refresh(reader, job)
}

async function prepare(
  reader: Reader,
  id: string,
  order: Order,
  auth: Credentials,
  upload: Store['uploads'][number] | undefined,
  timeout: number,
) {
  const notify = 'https://' + process.env.VERCEL_URL + '/api/translation?path=complete'
  const output: Partial<Record<Kind, string>> = {}
  const kinds: Kind[] = [...order.outputs]
  const sources = order.source.type === 'paper' ? publishers : []
  if (sources.length) kinds.push('original')
  await Promise.all(
    kinds.map(async (k) => {
      const max = k === 'text' ? MiB : k === 'original' ? limits.max_pdf_bytes : maxOutput
      output[k] = await grant(filePath(reader, id, k), 'put', timeout + startGrace, max)
    }),
  )
  const finish = await grant(filePath(reader, id, 'result'), 'put', timeout + startGrace, 2 * MiB)
  const input = upload ? await inputFor(reader, upload) : undefined
  const hosts = [
    auth.profile.base_url,
    notify,
    finish,
    ...Object.values(output),
    ...(input ? [input.url] : []),
  ].map((u) => new URL(u).hostname)
  return {
    hosts: hosts.concat(sources),
    input: {
      id,
      action: 'translate',
      order,
      ...auth,
      input,
      publishers: sources,
      output,
      finish,
      notify,
      receipt: completion(reader, id),
    },
  }
}
export async function submit(reader: Reader, key: string, order: Order, auth: Credentials) {
  const fingerprint = hash(JSON.stringify([order, auth.profile]))
  const id = randomUUID(),
    now = Date.now()
  const timeout = (order.limits.seconds + 210) * 1000
  const prior = await change(reader, (d) => {
    const existing = receipt(d, key, 'translation', fingerprint)
    if (existing) return { task: findJob(d, existing.id).task }
    let upload
    if (order.source.type === 'upload') {
      upload = findUpload(d, order.source.upload_id)
      requireThat(upload.pages > 0, 'INVALID_PDF')
      if (order.pages !== 'all' && order.pages)
        requireThat(order.pages.last <= upload.pages, 'PAGE_RANGE_OUT_OF_BOUNDS')
    }
    const reserve =
      order.kind === 'summary'
        ? MiB
        : maxOutput + (order.source.type === 'paper' ? limits.max_pdf_bytes : 0)
    admit(d, order.kind, reserve)
    const task = initial(id, order, now)
    if (upload) {
      task.source_pages = upload.pages
      task.source_sha256 = upload.sha256
    }
    d.receipts.push({ key, fingerprint, id, kind: 'translation', until: now + 2 * day })
    d.jobs.unshift({ task, reserve, files: {}, deadline: now + timeout + startGrace })
    return { task, upload }
  })
  if (prior.task.id !== id) return prior.task
  let box: Sandbox | undefined
  let dispatching = false
  try {
    const plan = await prepare(reader, id, order, auth, prior.upload, timeout)
    box = await boot(id, plan.hosts, timeout, order.kind === 'pdf')
    await run(box, plan.input, async (cmd) => {
      await change(reader, (d) => {
        const j = findJob(d, id)
        requireThat(
          j.task.status === 'queued' && !j.command && Date.now() - now < startGrace,
          'DISPATCH_EXPIRED',
          409,
        )
        j.command = cmd
      })
      dispatching = true
    })
    return prior.task
  } catch (e) {
    // The last write may already have reached the worker. Recover with the receipt.
    if (dispatching) throw new Problem(503, 'CHECK_RECEIPT')
    await box?.stop().catch(() => {})
    const code =
      e instanceof APIError && e.response.status === 402 ? 'CLOUD_QUOTA' : 'CLOUD_START_FAILED'
    return change(reader, (d) => {
      const j = findJob(d, id)
      if (ongoing(j.task)) {
        j.task = interrupted(j.task, j.task.status === 'cancelling' ? 'TASK_CANCELLED' : code)
        j.reserve = 0
      }
      return j.task
    })
  }
}

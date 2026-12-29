import { randomUUID } from 'node:crypto'
import { del } from '@vercel/blob'
import type { CloudModel } from '../src/translation/endpoint.ts'
import type { Order, Task } from '../src/translation/contract.ts'
import { ongoing } from '../src/translation/contract.ts'
import { isId } from '../src/data/types.ts'
import { database, lockAccount, type Tx } from './db.ts'
import { bindModel } from './models.ts'
import { activeTask, filesFor, findUpload, keepFiles, publicUpload, signedFile } from './storage.ts'
import { initial, orderFor } from './policy.ts'
import { hash, requireThat, uuid } from './http.ts'
import { publish, type Publish } from './queue.ts'
import type { Envelope } from './vault.ts'

export type Job = {
  id: string
  owner: string
  task: Task
  request: Order
  profile: CloudModel
  model_version: number | null
  one_time_key: Envelope | null
  signature: string
  attempt: string | null
  command: string | null
  deadline: Date | null
  previous_usage: Task['usage'] | null
  tick: number
  updated_at: Date
}
export async function getJob(tx: Tx, owner: string, id: string, lock = false) {
  const [job] = await tx<
    Job[]
  >`select * from jobs where owner=${owner} and id=${id} ${lock ? tx`for update` : tx``}`
  requireThat(job, 'NOT_FOUND', 404)
  return job
}
export async function receipt(tx: Tx, owner: string, key: string, kind: string, fingerprint: string) {
  const [op] = await tx`select * from operations where owner=${owner} and key=${key}`
  if (!op) return
  requireThat(op.kind === kind && op.fingerprint === fingerprint, 'IDEMPOTENCY_CONFLICT', 409)
  return op.resource as string
}
export async function record(
  tx: Tx,
  owner: string,
  key: string,
  kind: string,
  fingerprint: string,
  id: string,
) {
  await tx`insert into operations(owner,key,kind,fingerprint,resource)
    values(${owner},${key},${kind},${fingerprint},${id})`
}
export async function operation(owner: string, key: string) {
  return database().begin(async (tx) => {
    const [op] = await tx`select resource as id,kind from operations where owner=${owner} and key=${key}`
    requireThat(op, 'NOT_FOUND', 404)
    if (op.kind === 'translation')
      return { ...op, task: activeTask((await getJob(tx, owner, op.id)).task) }
    const item = await findUpload(tx, owner, op.id)
    return { ...op, upload: item.pages ? publicUpload(item) : null }
  })
}
export function identity(order: Order, p: CloudModel) {
  return hash(
    JSON.stringify([
      order.source,
      order.pages,
      order.target_language,
      p.id,
      p.base_url,
      p.model,
      p.json_mode,
      p.reasoning,
      p.legacy_max_tokens,
    ]),
  )
}
export async function submit(
  owner: string,
  key: string,
  body: Record<string, unknown>,
  enqueue: Publish = publish,
) {
  const id = randomUUID()
  const { resume_from: resume, file_label } = body
  requireThat(
    file_label === undefined ||
      (typeof file_label === 'string' &&
        file_label.trim() === file_label &&
        file_label.length > 0 &&
        file_label.length <= 200 &&
        !/[\x00-\x1f\x7f]/.test(file_label)),
  )
  requireThat(resume === undefined || uuid(resume), 'RESUME_MISMATCH')
  const fingerprint = hash(
    JSON.stringify([
      body.order,
      body.model_id,
      body.version,
      resume,
      file_label,
      body.key !== undefined,
    ]),
  )
  return database().begin(async (tx) => {
    await lockAccount(tx, owner)
    const existing = await receipt(tx, owner, key, 'translation', fingerprint)
    if (existing) return activeTask((await getJob(tx, owner, existing)).task)
    const { profile, version, once } = await bindModel(tx, owner, body, id)
    const order = orderFor(body.order, profile)
    const signature = hash(identity(order, profile) + JSON.stringify([...order.outputs].sort()))
    const [duplicate] = await tx<
      Job[]
    >`select * from jobs where owner=${owner} and signature=${signature}
      and status in ('queued','running','cancelling')`
    if (duplicate) {
      await record(tx, owner, key, 'translation', fingerprint, duplicate.id)
      return duplicate.task
    }
    const task = initial(id, order, Date.now())
    const source = order.source
    if (source.type === 'upload') {
      const upload = await findUpload(tx, owner, source.upload_id)
      requireThat(upload.pages && upload.pages > 0, 'INVALID_PDF')
      if (order.pages && order.pages !== 'all')
        requireThat(order.pages.last <= upload.pages, 'PAGE_RANGE_OUT_OF_BOUNDS')
      task.source_sha256 = upload.sha256
      task.source_pages = upload.pages
      // Only an explicit private title is shared. File names, paths and URLs stay out of the order.
      if (file_label && file_label !== upload.label)
        await tx`update files set label=${file_label}
        where owner=${owner} and id=${source.upload_id}`
      if (file_label || upload.label) task.file_label = file_label || upload.label!
    }
    if (resume) {
      const previous = await getJob(tx, owner, resume, true)
      requireThat(
        order.kind === 'pdf' &&
          previous.task.status === 'failed' &&
          activeTask(previous.task).saved_responses,
        'RESUME_UNAVAILABLE',
      )
      requireThat(
        identity(order, profile) ===
          identity(orderFor(previous.request, previous.profile), previous.profile),
        'RESUME_MISMATCH',
      )
      const files = await filesFor(tx, owner, resume)
      requireThat(
        files.some((f) => f.kind === 'checkpoint'),
        'RESUME_UNAVAILABLE',
      )
      task.resumed_from = resume
      task.source_sha256 = previous.task.source_sha256
    }
    const paper = source.type === 'paper' ? source.paper_id : source.reader_paper_id
    await tx`insert into jobs(id,owner,paper,upload_id,signature,request,profile,model_version,one_time_key,task)
      values(${id},${owner},${paper ?? null},${source.type === 'upload' ? source.upload_id : null},${signature},
      ${tx.json(order)},${tx.json(profile)},${version},${once ? tx.json(once) : null},${tx.json(task)})`
    await record(tx, owner, key, 'translation', fingerprint, id)
    // A rejected publish aborts the write. The consumer retries an early
    // delivery until it can see the committed row. No browser has to wake it.
    await enqueue({ id, tick: 0 }, 1)
    return task
  })
}
export async function history(owner: string, url: URL) {
  const paper = url.searchParams.get('paper_id'),
    cursor = url.searchParams.get('cursor')
  requireThat((!paper || isId(paper)) && (!cursor || uuid(cursor)))
  const sql = database()
  const rows = await sql<{ task: Task }[]>`select task from jobs where owner=${owner}
   ${paper ? sql`and paper=${paper}` : sql``}
   ${cursor ? sql`and (created_at,id)<(select created_at,id from jobs where owner=${owner} and id=${cursor})` : sql``}
   order by created_at desc,id desc limit 21`
  const items = rows.slice(0, 20).map((r) => activeTask(r.task))
  return { items, next_cursor: rows.length > 20 ? items.at(-1)!.id : null }
}
export async function taskFor(owner: string, id: string) {
  const [row] = await database()<
    { task: Task }[]
  >`select task from jobs where owner=${owner} and id=${id}`
  requireThat(row, 'NOT_FOUND', 404)
  return activeTask(row.task)
}
export async function cancel(owner: string, id: string, enqueue: Publish = publish) {
  return database().begin(async (tx) => {
    const job = await getJob(tx, owner, id, true)
    if (!ongoing(job.task) || job.task.status === 'cancelling') return activeTask(job.task)
    const task: Task = { ...job.task, status: 'cancelling', updated_at: new Date().toISOString() }
    await tx`update jobs set task=${tx.json(task)},tick=tick+1,updated_at=now() where id=${id}`
    await enqueue({ id, tick: job.tick + 1 }, 0)
    return task
  })
}
export async function keep(owner: string, id: string) {
  return database().begin(async (tx) => {
    const job = await getJob(tx, owner, id, true)
    const task = activeTask(job.task)
    requireThat(
      task.status === 'succeeded' && task.artifact_state === 'available',
      'ARTIFACT_UNAVAILABLE',
      410,
    )
    await keepFiles(tx, owner, await filesFor(tx, owner, id))
    task.expires_at = null
    await tx`update jobs set task=${tx.json(task)},updated_at=now() where id=${id}`
    return task
  })
}
export async function artifact(owner: string, id: string, kind: string) {
  return database().begin(async (tx) => {
    const { task } = await getJob(tx, owner, id)
    if (kind === 'original' && task.source.upload_id)
      return signedFile(await findUpload(tx, owner, task.source.upload_id))
    requireThat(
      task.status === 'succeeded' && activeTask(task).artifact_state === 'available',
      'ARTIFACT_UNAVAILABLE',
      410,
    )
    const file = (await filesFor(tx, owner, id)).find((f) => f.kind === kind && f.kind !== 'checkpoint')
    requireThat(file, 'ARTIFACT_UNAVAILABLE', 410)
    return signedFile(file)
  })
}
export async function removeJob(owner: string, id: string) {
  await database().begin(async (tx) => {
    const { task } = await getJob(tx, owner, id, true)
    requireThat(!ongoing(task), 'CLOUD_BUSY', 409)
    const [child] = await tx`select 1 from jobs where owner=${owner} and task->>'resumed_from'=${id}
        and status in ('queued','running','cancelling') limit 1`
    requireThat(!child, 'CLOUD_BUSY', 409)
    const files = await tx`select path from files where owner=${owner} and job=${id}`
    if (files.length) await del(files.map((f) => f.path))
    await tx`delete from jobs where owner=${owner} and id=${id}`
  })
}

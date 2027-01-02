import { randomUUID } from 'node:crypto'
import type { CloudModel } from '../contracts/model.ts'
import type { Order, Task } from '../contracts/translation.ts'
import { ongoing, paperOf } from '../contracts/translation.ts'
import { isId } from '../contracts/catalog.ts'
import { readingPlace, type PdfPosition } from '../contracts/position.ts'
import { database, lockAccount, retryDatabase, type Tx } from './db.ts'
import { bindModel } from './models.ts'
import { removeJobFiles } from './originals.ts'
import { removeCommitted } from './removals.ts'
import {
  activeTask,
  filesFor,
  findUpload,
  keepFiles,
  publicUpload,
  signedFile,
  textResponse,
} from './storage.ts'
import { initial, orderFor } from './policy.ts'
import { hash, report, requireThat, uuid } from './http.ts'
import { notify, publish, type Publish } from './queue.ts'
import { credentialTag, type Envelope } from './vault.ts'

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
  result: Buffer | null
  tick: number
  image: string | null
  wake_at: Date | null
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
  requireThat(op.resource, 'NOT_ACCEPTED', 409)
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
// Resolve after a lost response. A negative answer fences that exact key under
// the same account lock as submission. A delayed POST can no longer be accepted.
export async function operation(owner: string, key: string, resolve?: 'translation' | 'upload') {
  return retryDatabase('receipt', () =>
    database().begin(async (tx) => {
      if (resolve) {
        await lockAccount(tx, owner)
        await tx`insert into operations(owner,key,kind,fingerprint,resource)
        values(${owner},${key},${resolve},'',null) on conflict(owner,key) do nothing`
      }
      const [op] = await tx<
        { id: string | null; kind: string }[]
      >`select resource as id,kind from operations where owner=${owner} and key=${key}`
      requireThat(op, 'NOT_FOUND', 404)
      requireThat(!resolve || resolve === op.kind, 'IDEMPOTENCY_CONFLICT', 409)
      if (!op.id) return { ...op, state: 'not_accepted' }
      if (op.kind === 'translation') {
        const [job] = await tx<
          { task: Task }[]
        >`select task from jobs where owner=${owner} and id=${op.id}`
        return job
          ? { ...op, state: 'accepted', task: activeTask(job.task) }
          : { ...op, state: 'removed' }
      }
      const [file] = await tx<
        import('./storage.ts').StoredFile[]
      >`select * from files where owner=${owner}
       and id=${op.id} and kind='upload' and (expires_at is null or expires_at>now())`
      return file
        ? { ...op, state: 'accepted', upload: file.pages ? publicUpload(file) : null }
        : { ...op, state: 'removed' }
    }),
  )
}
function canonical(value: unknown) {
  return JSON.stringify(value, (_, v) =>
    v && typeof v === 'object' && !Array.isArray(v)
      ? Object.fromEntries(
          Object.keys(v)
            .sort()
            .map((k) => [k, v[k]]),
        )
      : v,
  )
}
export function identity(order: Order, p: CloudModel) {
  return hash(
    JSON.stringify([
      order.kind,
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
  const repair = body.repair_from
  requireThat(repair === undefined || (!resume && uuid(repair)), 'RESUME_MISMATCH')
  const retain = body.retain
  requireThat(retain === undefined || typeof retain === 'boolean')
  requireThat(body.key === undefined || typeof body.key === 'string', 'INVALID_PROVIDER_KEY')
  const token = body.key
  const created = await retryDatabase('submit', () =>
    database().begin(async (tx) => {
      await lockAccount(tx, owner)
      const [prior] =
        await tx`select fingerprint,kind,resource from operations where owner=${owner} and key=${key}`
      if (prior) {
        requireThat(prior.resource, 'NOT_ACCEPTED', 409)
        requireThat(prior.kind === 'translation', 'IDEMPOTENCY_CONFLICT', 409)
      }
      const oldVersion = prior?.fingerprint.match(/^([1-9][0-9]*)\./)?.[1]
      const tag = token !== undefined ? credentialTag(owner, token, oldVersion) : null
      const fingerprint =
        (tag ? tag.split('.')[0] + '.' : '') +
        hash(
          canonical([
            body.order,
            body.model_id,
            body.version,
            resume,
            file_label,
            tag,
            retain,
            body.repair_from,
          ]),
        )
      if (prior) {
        requireThat(prior.fingerprint === fingerprint, 'IDEMPOTENCY_CONFLICT', 409)
        return { task: activeTask((await getJob(tx, owner, prior.resource)).task) }
      }
      const { profile, version, once } = await bindModel(tx, owner, body, id)
      const order = orderFor(body.order, profile)
      const task = initial(id, order, Date.now())
      task.profile_version = Number(body.version)
      task.temporary_key = !!once
      if (order.kind === 'pdf') {
        const [pref] = await tx`select preferences from accounts where id=${owner}`
        task.retain = retain ?? pref?.preferences?.retain === true
      }
      const signature = hash(
        canonical([
          identity(order, profile),
          task.engine,
          task.profile_version,
          tag,
          order.limits,
          [...order.outputs].sort(),
          resume,
          task.retain,
          body.repair_from,
        ]),
      )
      const [duplicate] = await tx<
        Job[]
      >`select * from jobs where owner=${owner} and signature=${signature}
      and status in ('queued','running','cancelling')`
      if (duplicate) {
        await record(tx, owner, key, 'translation', fingerprint, duplicate.id)
        return { task: duplicate.task }
      }
      const source = order.source
      if (source.type === 'upload') {
        const upload = await findUpload(tx, owner, source.upload_id)
        requireThat(upload.pages && upload.pages > 0, 'INVALID_PDF')
        if (order.pages && order.pages !== 'all')
          requireThat(order.pages.last <= upload.pages, 'PAGE_RANGE_OUT_OF_BOUNDS')
        task.source_sha256 = upload.sha256
        task.source_pages = upload.pages
        task.source_version = upload.origin?.startsWith('arxiv.org/')
          ? 'preprint'
          : upload.origin
            ? 'linked'
            : 'uploaded'
        if (upload.origin) task.source_origin = upload.origin
        // Only an explicit private title is shared. File names, paths and URLs stay out of the order.
        if (file_label && file_label !== upload.label)
          await tx`update files set label=${file_label}
        where owner=${owner} and id=${source.upload_id}`
        if (file_label || upload.label) task.file_label = file_label || upload.label!
      }
      if (resume || repair) {
        const parent = resume || repair!
        const previous = await getJob(tx, owner, parent, true)
        const prior = activeTask(previous.task)
        requireThat(
          order.kind === 'pdf' &&
            prior.kind === 'pdf' &&
            prior.source_pages &&
            prior.source_sha256 !== '0'.repeat(64),
          'RESUME_UNAVAILABLE',
        )
        const files = await filesFor(tx, owner, parent)
        if (resume) {
          requireThat(
            prior.status === 'failed' &&
              prior.saved_responses &&
              files.some((f) => f.kind === 'checkpoint'),
            'RESUME_UNAVAILABLE',
          )
          requireThat(
            prior.engine === task.engine &&
              identity(order, profile) ===
                identity(orderFor(previous.request, previous.profile), previous.profile),
            'RESUME_MISMATCH',
          )
          task.resumed_from = parent
        } else {
          const range = order.pages
          requireThat(
            prior.status === 'succeeded' &&
              prior.artifact_state === 'available' &&
              canonical(previous.request.source) === canonical(order.source) &&
              range &&
              range !== 'all' &&
              range.last <= prior.source_pages &&
              (prior.pages === 'all' ||
                (prior.pages && range.first >= prior.pages.first && range.last <= prior.pages.last)),
            'RESUME_MISMATCH',
          )
          task.repair_from = parent
        }
        const digest =
          source.type === 'paper' ? files.find((f) => f.kind === 'original')?.sha256 : task.source_sha256
        requireThat(digest === prior.source_sha256, 'RESUME_UNAVAILABLE', 410)
        task.source_sha256 = prior.source_sha256
        task.source_pages = prior.source_pages
        if (prior.source_version) task.source_version = prior.source_version
        if (prior.source_origin) task.source_origin = prior.source_origin
        if (prior.preprint_id) task.preprint_id = prior.preprint_id
        // Matching a prior digest proves file continuity, not that a previously
        // unconfirmed file belongs to the catalog paper.
        task.source_match = prior.source_match === 'unconfirmed' ? 'unconfirmed' : 'verified'
      }
      if (order.kind === 'pdf' && !resume && !repair) {
        const chosen = tx.json({
          pages: order.pages!,
          bilingual: order.outputs.includes('bilingual'),
          mono: order.outputs.includes('monolingual'),
        })
        await tx`update accounts set preferences=preferences||${chosen}::jsonb,preference_revision=preference_revision+1
          where id=${owner} and not (preferences @> ${chosen}::jsonb)`
      }
      const paper = source.type === 'paper' ? source.paper_id : source.reader_paper_id
      await tx`insert into jobs(id,owner,paper,upload_id,signature,request,profile,model_version,one_time_key,task,wake_at,image)
      values(${id},${owner},${paper ?? null},${source.type === 'upload' ? source.upload_id : null},${signature},
      ${tx.json(order)},${tx.json(profile)},${version},${once ? tx.json(once) : null},${tx.json(task)},now(),${process.env.ACP_SANDBOX ?? null})`
      await record(tx, owner, key, 'translation', fingerprint, id)
      return { task, dispatch: true }
    }),
  )
  report('job.accepted', {
    operation: key,
    job: created.task.id,
    stage: 'dispatch' in created ? 'new' : 'existing',
  })
  if ('dispatch' in created) await notify({ id: created.task.id, tick: 0 }, 0, enqueue)
  return created.task
}
export async function history(owner: string, url: URL) {
  const ready = url.searchParams.get('ready')
  requireThat(ready === null || ready === 'pdf')
  const paper = url.searchParams.get('paper_id'),
    cursor = url.searchParams.get('cursor')
  requireThat((!paper || isId(paper)) && (!cursor || uuid(cursor)))
  const sql = database()
  const rows = await sql<{ task: Task }[]>`select task from jobs where owner=${owner}
   ${paper ? sql`and paper=${paper}` : sql``}
   ${
     ready === 'pdf'
       ? sql`and status='succeeded' and task->>'kind'='pdf'
     and task->>'artifact_state'='available' and exists (
       select 1 from files f where f.owner=jobs.owner and f.job=jobs.id
       and f.kind in ('monolingual','bilingual') and (f.expires_at is null or f.expires_at>now())
     )`
       : sql``
   }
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
  const result = await retryDatabase('cancel', () =>
    database().begin(async (tx) => {
      const job = await getJob(tx, owner, id, true)
      if (!ongoing(job.task)) return { task: activeTask(job.task) }
      if (job.task.status === 'cancelling') return { task: job.task, tick: job.tick }
      const task: Task = { ...job.task, status: 'cancelling', updated_at: new Date().toISOString() }
      await tx`update jobs set task=${tx.json(task)},tick=tick+1,wake_at=now(),updated_at=now() where id=${id}`
      return { task, tick: job.tick + 1 }
    }),
  )
  if (result.tick !== undefined) await notify({ id, tick: result.tick }, 0, enqueue)
  return result.task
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
    task.updated_at = new Date().toISOString()
    await tx`update jobs set task=${tx.json(task)},updated_at=now() where id=${id}`
    return task
  })
}
export async function artifact(owner: string, id: string, kind: string) {
  return database().begin(async (tx) => {
    // Another device can advance between foreground syncs. Read its
    // bookmark in the same query that authorizes this specific copy.
    const pdf = kind === 'monolingual' || kind === 'bilingual' || kind === 'original' ? kind : undefined
    const [row] = await tx<
      { task: Task; paper: string | null; position: PdfPosition | null }[]
    >`select j.task,j.paper,l.value->'pdfPosition' as position
      from jobs j left join library l on l.owner=j.owner and l.collection='papers' and l.key=j.paper and ${!!pdf}
      where j.owner=${owner} and j.id=${id}`
    requireThat(row, 'NOT_FOUND', 404)
    const { task } = row
    let file
    if (kind === 'original' && task.source.type === 'upload' && task.source.upload_id) {
      file = await findUpload(tx, owner, task.source.upload_id)
    } else {
      requireThat(
        task.status === 'succeeded' && activeTask(task).artifact_state === 'available',
        'ARTIFACT_UNAVAILABLE',
        410,
      )
      file = (await filesFor(tx, owner, id)).find((f) => f.kind === kind && f.kind !== 'checkpoint')
      requireThat(file, 'ARTIFACT_UNAVAILABLE', 410)
      if (file.kind === 'text') return textResponse(tx, owner, file)
    }
    if (kind === 'original') requireThat(file.sha256 === task.source_sha256, 'ARTIFACT_UNAVAILABLE', 410)
    const found =
      row.position && paperOf(task) === row.paper ? readingPlace(task, row.position, pdf) : undefined
    // Coordinates and job IDs belong to a particular translated rendering.
    const position =
      found && kind === 'original' ? { sha256: found.sha256, page: found.page, at: found.at } : found
    return { ...(await signedFile(file)), position }
  })
}
export async function removeJob(owner: string, id: string) {
  const paths = await database().begin(async (tx) => {
    const { task } = await getJob(tx, owner, id, true)
    requireThat(!ongoing(task), 'CLOUD_BUSY', 409)
    const [child] =
      await tx`select 1 from jobs where owner=${owner} and (task->>'resumed_from'=${id} or task->>'repair_from'=${id})
        and status in ('queued','running','cancelling') limit 1`
    requireThat(!child, 'CLOUD_BUSY', 409)
    const detached = await removeJobFiles(tx, owner, id)
    await tx`delete from jobs where owner=${owner} and id=${id}`
    return detached
  })
  await removeCommitted(paths)
}

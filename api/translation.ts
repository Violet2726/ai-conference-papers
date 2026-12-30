import { authenticate } from '../server/auth.ts'
import { endpoint, json, operationKey, Problem, reply, requireThat, uuid } from '../server/http.ts'
import { database } from '../server/db.ts'
import { checkInput, listModels } from '../server/models.ts'
import { features } from '../server/policy.ts'
import {
  activeTask,
  findUpload,
  keepFiles,
  publicUpload,
  removeUpload,
  signedFile,
  uploads,
} from '../server/storage.ts'
import { importUrl, inspect, reserve } from '../server/uploads.ts'
import {
  artifact,
  cancel,
  history,
  keep,
  operation,
  removeJob,
  submit,
  taskFor,
} from '../server/jobs.ts'
import { check } from '../server/sandbox.ts'
import { recentJobCount, type Task } from '../src/translation/contract.ts'

export default endpoint(async (request, path, cookies) => {
  const account = await authenticate(request, cookies)
  const owner = account.id
  const method = request.method
  if (path === 'session' && ['GET', 'POST'].includes(method)) {
    const watch = method === 'POST' ? (await json(request)).watch : {}
    requireThat(watch && typeof watch === 'object' && !Array.isArray(watch))
    const versions = new Map(Object.entries(watch))
    const ids = [...versions.keys()]
    requireThat(ids.every(uuid))
    const sql = database()
    // One snapshot for active, recent and explicitly watched older items.
    // A status transition cannot fall between two independent SELECTs.
    const [models, files, rows] = await Promise.all([
      listModels(owner),
      uploads(owner),
      sql<{ task: Task }[]>`select task from jobs where owner=${owner} and (
        status in ('queued','running','cancelling') or id=any(${ids}::uuid[]) or id in
        (select id from jobs where owner=${owner} and status in ('succeeded','failed','cancelled')
          order by created_at desc,id desc limit ${recentJobCount})) order by created_at desc,id desc`,
    ])
    const active: Task[] = [],
      recent: Task[] = []
    for (const row of rows) {
      const item = activeTask(row.task)
      const token = versions.get(item.id)
      versions.delete(item.id)
      if (token === item.updated_at + '/' + item.artifact_state) continue
      if (['queued', 'running', 'cancelling'].includes(item.status)) active.push(item)
      else recent.push(item)
    }
    return reply({
      client_id: owner,
      account,
      features,
      models,
      uploads: files,
      active,
      recent,
      removed: [...versions.keys()],
    })
  }
  if ((path === 'models' || path === 'test') && method === 'POST') {
    const input = await checkInput(owner, await json(request), path === 'models')
    return reply(await check(path, input, [input.profile.base_url]))
  }
  if (path === 'uploads' && method === 'POST')
    return reply(await reserve(owner, operationKey(request), await json(request)))
  if (path === 'imports' && method === 'POST')
    return reply(await importUrl(owner, operationKey(request), await json(request)))
  if (path === 'translations') {
    if (method === 'POST')
      return reply(await submit(owner, operationKey(request), await json(request)), 202)
    if (method === 'GET') {
      const url = new URL(request.url)
      const page = await history(owner, url)
      return reply(url.searchParams.has('ready') ? page : { ...page, uploads: await uploads(owner) })
    }
  }
  const [route, id, action, kind, ...rest] = path.split('/')
  requireThat(uuid(id) && !rest.length, 'NOT_FOUND', 404)
  if (route === 'operations' && method === 'GET' && !action) return reply(await operation(owner, id))
  if (route === 'operations' && method === 'POST' && action === 'resolve' && !kind) {
    const { kind: resource } = await json(request, 100)
    requireThat(resource === 'upload' || resource === 'translation')
    return reply(await operation(owner, id, resource))
  }
  if (route === 'uploads' && !kind) {
    if (method === 'POST' && !action) return reply(await inspect(owner, id))
    if (method === 'GET' && !action)
      return reply(
        await database().begin(async (tx) => {
          const item = await findUpload(tx, owner, id)
          requireThat(item.pages, 'NOT_FOUND', 404)
          return signedFile(item)
        }),
      )
    if (method === 'POST' && action === 'keep')
      return reply(
        await database().begin(async (tx) => {
          const item = await findUpload(tx, owner, id)
          requireThat(item.pages, 'NOT_FOUND', 404)
          await keepFiles(tx, owner, [item])
          return publicUpload({ ...item, expires_at: null })
        }),
      )
    if (method === 'DELETE' && !action) {
      await removeUpload(owner, id)
      return reply()
    }
  }
  if (route === 'translations') {
    if (method === 'GET' && !action) return reply(await taskFor(owner, id))
    if (method === 'POST' && action === 'cancel' && !kind) return reply(await cancel(owner, id))
    if (method === 'POST' && action === 'keep' && !kind) return reply(await keep(owner, id))
    if (method === 'GET' && action === 'artifacts' && kind) {
      const output = await artifact(owner, id, kind)
      return output instanceof Response ? output : reply(output)
    }
    if (method === 'DELETE' && !action) {
      await removeJob(owner, id)
      return reply()
    }
  }
  throw new Problem(404, 'NOT_FOUND')
})

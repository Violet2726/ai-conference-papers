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
import type { Task } from '../src/translation/contract.ts'

export default endpoint(async (request, path, cookies) => {
  const { id: owner } = await authenticate(request, cookies)
  const method = request.method
  if (path === 'session' && method === 'GET') {
    const [models, files, active, recent] = await Promise.all([
      listModels(owner),
      uploads(owner),
      database()<
        { task: Task }[]
      >`select task from jobs where owner=${owner} and status in ('queued','running','cancelling') order by created_at desc`,
      database()<
        { task: Task }[]
      >`select task from jobs where owner=${owner} and status in ('succeeded','failed','cancelled') order by created_at desc limit 40`,
    ])
    return reply({
      client_id: owner,
      features,
      models,
      uploads: files,
      active: active.map((r) => r.task),
      recent: recent.map((r) => activeTask(r.task)),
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
    if (method === 'GET')
      return reply({ ...(await history(owner, new URL(request.url))), uploads: await uploads(owner) })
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
    if (method === 'GET' && action === 'artifacts' && kind) return reply(await artifact(owner, id, kind))
    if (method === 'DELETE' && !action) {
      await removeJob(owner, id)
      return reply()
    }
  }
  throw new Problem(404, 'NOT_FOUND')
})

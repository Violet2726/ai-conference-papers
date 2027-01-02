import { eraseRecords, exportRecords } from '../cloud/account-data.ts'
import {
  authenticate,
  logout,
  confirmErasure,
  logoutEverywhere,
  retention,
  rename,
  sendCode,
  verify,
} from '../cloud/auth.ts'
import { endpoint, json, Problem, reply, requireThat } from '../cloud/http.ts'
import { listModels, updateModel } from '../cloud/models.ts'
import { sync } from '../cloud/library.ts'

export default endpoint(async (request, path, cookies) => {
  const { method } = request
  if (path === 'code' && method === 'POST') {
    await sendCode((await json(request, 1024)).email)
    return reply()
  }
  if (path === 'verify' && method === 'POST') {
    const { email, code } = await json(request, 1024)
    return reply(await verify(email, code, cookies))
  }
  const opening = path === 'session' && method === 'GET'
  const account = await authenticate(request, cookies, opening)
  if (opening) return reply(account)
  if (path === 'export' && method === 'GET') return exportRecords(account, request.signal)
  if (path === 'sessions' && method === 'DELETE') {
    await logoutEverywhere(account.id, request, cookies)
    return reply()
  }
  if (path === 'erase' && method === 'POST') {
    const { code, revision } = await json(request, 256)
    requireThat(
      typeof revision === 'number' && Number.isSafeInteger(revision) && revision >= 0,
      'LIBRARY_CHANGED',
      409,
    )
    await eraseRecords(account.id, revision, await confirmErasure(account, code, cookies))
    return reply()
  }
  if (path === 'session' && method === 'DELETE') {
    await logout(request, cookies)
    return reply()
  }
  if (path === 'preferences' && method === 'POST')
    return reply(await retention(account.id, await json(request, 1024)))
  if (path === 'profile' && method === 'POST')
    return reply(await rename(account.id, (await json(request, 1024)).name))
  if (path === 'library' && method === 'POST')
    return reply(await sync(account.id, await json(request, 1600000)))
  if (path === 'models' && method === 'GET') return reply(await listModels(account.id))
  if (path === 'models' && method === 'POST')
    return reply(await updateModel(account.id, await json(request)))
  throw new Problem(404, 'NOT_FOUND')
})

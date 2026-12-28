import { shallowRef, ref } from 'vue'
import { isObject, fail, isPin, CatalogFailure } from '../data/types.ts'
import { digest, readLimited } from '../data/snapshot.ts'
import { change, storageMode, getAll } from '../library/database.ts'
import { capabilities, session, history, uuidOf, upload, task, translated } from './contract.ts'
import type { Capabilities, Session, Order, Output, Task, Upload } from './contract.ts'
import { t, issue } from '../ui/preferences.ts'

type Connection = { origin: string; features: Capabilities; identity: Session; owner: string }
export type Receipt = {
  id: string
  key: string
  owner: string
  kind: 'translation' | 'upload'
  when: number
}
export const connection = shallowRef<Connection>()
export const receiptProblem = shallowRef<Receipt | 'read'>()
export const pending = shallowRef<Receipt[]>([])
// A recent receipt stays visible for deletion. Reusing it always requires
// explicit confirmation when opening a new form, even for the same paper.
export const uploadInfo = shallowRef<Upload & { name?: string }>()
export const sending = ref(false)
// The authenticated session token is kept only in this tab's memory.
let authorization = ''
let lifetime = new AbortController()

export function serverOrigin(raw: string) {
  let url: URL
  try {
    url = new URL(raw.trim())
  } catch {
    return fail('SERVICE_ORIGIN')
  }
  const local = ['localhost', '127.0.0.1'].includes(url.hostname)
  if (
    (url.protocol !== 'https:' && !(url.protocol === 'http:' && local)) ||
    url.username ||
    url.password ||
    url.pathname !== '/' ||
    url.search ||
    url.hash ||
    /[?#\\]/.test(raw)
  )
    fail('SERVICE_ORIGIN')
  return url.origin
}
class ServiceFailure extends Error {
  status: number
  constructor(status: number, code: string) {
    super(code)
    this.status = status
  }
}
export function serviceMessage(code: string) {
  switch (code) {
    case 'SERVICE_ORIGIN':
      return t(
        '请输入 HTTPS 服务根地址。本机可用 http://127.0.0.1:8000。',
        'Enter an HTTPS origin or a localhost HTTP address.',
      )
    case 'INTEGRITY_FAILED':
      return t(
        '翻译服务返回的内容未通过完整性校验，请核对服务和任务记录。',
        'The translation response failed integrity checks. Check the service and job history.',
      )
    case 'INVALID_SERVICE_RESPONSE':
      return t(
        '未能核对服务响应，请检查服务版本和任务记录。',
        'Could not verify the reply. Check the service version and history.',
      )
    case 'PENDING_OPERATION':
      return t('上一次提交尚未核实，请先查回执。', 'Check the previous receipt before sending again.')
    case 'SNAPSHOT_MISMATCH':
      return t(
        '目录版本不一致，无法按论文 ID 取件。',
        'Catalog snapshots differ. Fetch by paper ID unavailable.',
      )
    case 'MODEL_BUDGET_EXCEEDED':
      return t(
        '请求上限已到，或剩余 Token 不足以预留下次调用。请核对用量，调整上限或缩小翻译范围。',
        'The request limit was reached or the next call would exceed the remaining tokens. Check usage and adjust the limits or page range.',
      )
    case 'MODEL_COST_BUDGET_EXCEEDED':
      return t(
        '下次调用可能超过估算费用上限。请核对单价与用量，再决定是否重译。',
        'The next call could exceed the estimated cost limit. Check the rates and usage before starting again.',
      )
    case 'INVALID_PAGE_RANGE':
      return t(
        '请选择一页或连续两页预览，也可选择全文。',
        'Preview one page or two adjacent pages, or choose the full paper.',
      )
    case 'PAGE_RANGE_OUT_OF_BOUNDS':
      return t(
        '页码超出原文范围，请按 PDF 实际页数选择。',
        'Use physical PDF page numbers within the document.',
      )
    case 'INVALID_LIMITS':
      return t(
        '请核对请求次数、输入输出词元和处理时长上限。',
        'Check the request, token and time limits.',
      )
    case 'INVALID_PDF':
      return t('请选择有效、未加密的 PDF。', 'Choose a readable, unencrypted PDF.')
    case 'ARTIFACT_UNAVAILABLE':
      return t('文件已删除、已到期或不可用。', 'Artifact deleted, expired or unavailable.')
    case 'PROVIDER_AUTHENTICATION_FAILED':
      return t('模型提供方未接受密钥。', 'The provider rejected this key.')
    case 'NO_PROVIDER':
      return t(
        '服务在线，当前没有可用模型。请检查服务配置。',
        'Service online, but no model is configured for this session.',
      )
    case 'NO_FEATURE':
      return t(
        '该服务目前未启用摘要或 PDF 翻译。',
        'Neither text nor PDF translation is enabled on this service.',
      )
    case 'SERVICE_NOT_READY':
      return t('服务尚未就绪，请检查部署。', 'The service is not ready.')
    case 'STORAGE_UNAVAILABLE':
      return t('浏览器无法记录操作回执，未发送请求。', 'Cannot store a receipt. Nothing was submitted.')
    default:
      return ''
  }
}
// Only reads of an existing task can be polled again. A rejected
// credential, record or response contract needs a decision by the user.
export function canResumeProgress(e: unknown) {
  return (
    e instanceof TypeError ||
    (e instanceof DOMException && e.name === 'AbortError') ||
    (e instanceof ServiceFailure && [502, 503, 504].includes(e.status))
  )
}
export function serviceIssue(e: unknown) {
  if (e instanceof ServiceFailure) {
    const label = serviceMessage(e.message)
    const reasons: Record<number, string> = {
      400: t('请求无效，请核对输入。', 'Check the request.'),
      401: t('服务令牌无效，请重新连接。', 'Invalid service token. Reconnect.'),
      403: t('服务未授权此操作。', 'Permission denied.'),
      404: t('暂未查到记录，请稍后再核对。', 'No record found yet. Check again later.'),
      409: t('请求有冲突，请核对任务记录。', 'Request conflict. Check history.'),
      410: t('回执已到期或文件已删除。', 'Receipt expired or file deleted.'),
      413: t('文件或内容超过限制。', 'Request is too large.'),
      422: t('请核对来源、页码及预算。', 'Check the source, page range and budget.'),
      429: t('任务繁忙，请稍后再试。', 'Too many requests. Try later.'),
    }
    return (
      (label || reasons[e.status] || t('服务未完成请求。', 'Service request failed.')) + ' ' + e.message
    )
  }
  if (e instanceof CatalogFailure) return serviceMessage(e.code) || issue(e)
  return t(
    '连接中断。请检查服务地址、允许的网页来源与服务状态。',
    'Connection interrupted. Check the service address, allowed origin and availability.',
  )
}
export function disconnect() {
  lifetime.abort()
  lifetime = new AbortController()
  authorization = ''
  connection.value = undefined
  pending.value = []
  receiptProblem.value = undefined
  uploadInfo.value = undefined
}
type Options = {
  method?: 'DELETE' | 'POST'
  body?: BodyInit
  key?: string
  modelKey?: string
  file?: boolean
  pdf?: boolean
  signal?: AbortSignal
}
async function request(
  origin: string,
  path: string,
  bearer: string,
  options: Options = {},
): Promise<unknown> {
  const headers = new Headers()
  if (bearer) headers.set('Authorization', 'Bearer ' + bearer)
  if (options.key) headers.set('Idempotency-Key', options.key)
  if (options.modelKey) headers.set('X-Provider-Key', options.modelKey)
  if (options.body) headers.set('Content-Type', options.file ? 'application/pdf' : 'application/json')
  if (options.file) headers.set('X-Rights-Confirmed', 'true')
  const timer = new AbortController()
  const end = () => timer.abort()
  const chain = [options.signal, lifetime.signal].filter((x): x is AbortSignal => !!x)
  for (const s of chain) {
    s.throwIfAborted()
    s.addEventListener('abort', end, { once: true })
  }
  const after = setTimeout(end, options.body ? 137000 : options.pdf ? 120000 : 18000)
  try {
    const res = await fetch(origin + '/v1/' + path, {
      method: options.method ?? 'GET',
      headers,
      ...(options.body ? { body: options.body } : {}),
      mode: 'cors',
      redirect: 'error',
      credentials: 'omit',
      cache: 'no-store',
      referrerPolicy: 'no-referrer',
      signal: timer.signal,
    })
    if (res.status === 204) return
    if (!res.body) fail('INVALID_SERVICE_RESPONSE')
    if (res.ok && options.pdf) {
      const bytes = await readLimited(res.body, 256 * 1024 * 1024)
      const checksum = res.headers.get('X-Content-SHA256')
      if (
        !isPin(checksum) ||
        (await digest(bytes)) !== checksum ||
        new TextDecoder().decode(bytes.slice(0, 5)) !== '%PDF-'
      )
        fail('INTEGRITY_FAILED')
      return new Blob([bytes], { type: 'application/pdf' })
    }
    const bytes = await readLimited(res.body, 4 * 1024 * 1024)
    if (path.endsWith('/artifacts/text') && res.ok) {
      const checksum = res.headers.get('X-Content-SHA256')
      if (!isPin(checksum) || (await digest(bytes)) !== checksum) fail('INTEGRITY_FAILED')
    }
    let result: unknown
    try {
      result = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes))
    } catch {
      // A gateway may return text in place of a JSON service error.
      if (!res.ok) throw new ServiceFailure(res.status, 'HTTP ' + res.status)
      fail('INVALID_SERVICE_RESPONSE')
    }
    if (!res.ok) {
      const code =
        isObject(result) && typeof result.code === 'string' && /^[A-Z][A-Z0-9_]{0,95}$/.test(result.code)
          ? result.code
          : 'HTTP ' + res.status
      throw new ServiceFailure(res.status, code)
    }
    return result
  } finally {
    clearTimeout(after)
    for (const s of chain) s.removeEventListener('abort', end)
  }
}
export async function inspect(raw: string, signal: AbortSignal) {
  const origin = serverOrigin(raw)
  const features = capabilities(await request(origin, 'capabilities', '', { signal }))
  if (!features.ready) fail('SERVICE_NOT_READY')
  if (!features.pdf && !features.summary) fail('NO_FEATURE')
  return { origin, features }
}
export async function connect(
  target: Awaited<ReturnType<typeof inspect>>,
  token: string,
  signal: AbortSignal,
) {
  const { origin, features } = target
  const identity = session(await request(origin, 'session', token, { signal }))
  const owner = await digest(JSON.stringify([origin, features.instance_id, identity.client_id]))
  signal.throwIfAborted()
  disconnect()
  authorization = token
  connection.value = { origin, features, identity, owner }
  await receipts()
}
function call(path: string, options?: Options) {
  if (!connection.value || !authorization) fail('SERVICE_NOT_READY')
  return request(connection.value.origin, path, authorization, options)
}
async function receipts() {
  const session = connection.value
  if (!session) return
  try {
    const all = await getAll<Receipt>('operations')
    if (connection.value !== session) return
    pending.value = all.filter((x) => x.owner === session.owner).sort((a, b) => b.when - a.when)
    receiptProblem.value = undefined
  } catch {
    if (connection.value === session) receiptProblem.value = 'read'
  }
}
export async function forget(r: Receipt) {
  // A local failure after acknowledgement must not turn a known job back
  // into a failed submission or cause the caller to issue another POST.
  try {
    await change<Receipt>('operations', r.id, (x) => (x?.key === r.key ? undefined : x))
  } catch {
    if (connection.value?.owner === r.owner) {
      pending.value = pending.value.filter((x) => x.key !== r.key)
      receiptProblem.value = r
    }
    return
  }
  await receipts()
}
export async function retryReceipts() {
  const issue = receiptProblem.value
  if (issue === 'read') await receipts()
  else if (issue) await forget(issue)
}
export async function recover(r: Receipt): Promise<Upload | Task> {
  if (connection.value?.owner !== r.owner) fail('SERVICE_NOT_READY')
  const res = await call('operations/' + uuidOf(r.key))
  if (!isObject(res) || r.kind !== res.kind) fail('INVALID_SERVICE_RESPONSE')
  const record = r.kind === 'upload' ? upload(res.upload) : task(res.task)
  if (('id' in record ? record.id : record.upload_id) !== res.id) fail('INVALID_SERVICE_RESPONSE')
  if (
    'upload_id' in record &&
    (await digest(JSON.stringify([r.owner, 'upload', record.sha256]))) !== r.id
  )
    fail('INTEGRITY_FAILED')
  if (connection.value?.owner !== r.owner) fail('SERVICE_NOT_READY')
  await forget(r)
  return record
}
// The exact same operation in another tab must be resolved before resubmission.
// The ledger contains no filename, paper text, service token or model key.
async function submit<T>(kind: Receipt['kind'], fingerprint: string, run: (key: string) => Promise<T>) {
  const owner = connection.value?.owner
  if (!owner || sending.value) fail('PENDING_OPERATION')
  sending.value = true
  try {
    if (storageMode.value !== 'persistent' || receiptProblem.value) fail('STORAGE_UNAVAILABLE')
    const key = crypto.randomUUID()
    const id = await digest(JSON.stringify([owner, kind, fingerprint]))
    const r: Receipt = { owner, kind, id, key, when: Date.now() }
    try {
      await change<Receipt>('operations', id, (previous) => {
        if (previous) fail('PENDING_OPERATION')
        return r
      })
    } catch (e) {
      if (e instanceof CatalogFailure) {
        await receipts()
        throw e
      }
      return fail('STORAGE_UNAVAILABLE')
    }
    try {
      if (owner !== connection.value?.owner) fail('SERVICE_NOT_READY')
      const response = await run(key)
      await forget(r)
      return response
    } catch (e) {
      if (e instanceof ServiceFailure && [400, 401, 403, 404, 413, 415, 422, 429].includes(e.status))
        await forget(r)
      else await receipts()
      throw e
    }
  } finally {
    sending.value = false
  }
}
export async function sendUpload(file: File, hash: string) {
  return submit('upload', hash, async (key) => {
    const item = upload(await call('uploads', { method: 'POST', key, body: file, file: true }))
    if (item.sha256 !== hash || item.bytes !== file.size) fail('INTEGRITY_FAILED')
    return item
  })
}
export function sendOrder(order: Order, modelKey: string) {
  const body = JSON.stringify(order)
  return submit('translation', body, async (key) =>
    task(await call('translations', { method: 'POST', key, body, modelKey })),
  )
}
export async function fetchTask(id: string, signal: AbortSignal) {
  const result = task(await call('translations/' + uuidOf(id), { signal }))
  if (result.id !== id) fail('INVALID_SERVICE_RESPONSE')
  return result
}
export async function listJobs(signal: AbortSignal, paperId?: string, cursor?: string) {
  const q = new URLSearchParams({ limit: '20' })
  if (paperId) q.set('paper_id', paperId)
  if (cursor) q.set('cursor', cursor)
  return history(await call('translations?' + q.toString(), { signal }))
}
export async function remove(kind: 'translations' | 'uploads', id: string) {
  await call(kind + '/' + uuidOf(id), { method: 'DELETE' })
}
export async function cancelJob(id: string) {
  const result = task(await call('translations/' + uuidOf(id) + '/cancel', { method: 'POST' }))
  if (result.id !== id) fail('INVALID_SERVICE_RESPONSE')
  return result
}
export async function getText(id: string, signal: AbortSignal) {
  return translated(await call('translations/' + uuidOf(id) + '/artifacts/text', { signal }))
}
export async function getPDF(id: string, kind: Exclude<Output, 'text'>, signal: AbortSignal) {
  const file = await call('translations/' + uuidOf(id) + '/artifacts/' + kind, { pdf: true, signal })
  if (!(file instanceof Blob)) fail('INVALID_SERVICE_RESPONSE')
  return file
}

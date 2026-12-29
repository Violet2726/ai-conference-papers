import { shallowRef, ref } from 'vue'
import { isObject, fail, isPin, CatalogFailure } from '../data/types.ts'
import { digest, readLimited } from '../data/snapshot.ts'
import { change, storageMode, getAll } from '../library/database.ts'
import { capabilities, session, history, uuidOf, upload, task, translated } from './contract.ts'
import type { Capabilities, Session, Order, Output, Task, Upload } from './contract.ts'
import { profiles, credential, loadProfiles, resetProfiles, cloudProviders } from './profiles.ts'
import type { CloudModel } from './endpoint.ts'
import { t, issue } from '../ui/preferences.ts'

type Connection = {
  cloud?: boolean
  origin: string
  features: Capabilities
  identity: Session
  owner: string
}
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
    case 'INVALID_INVITE':
      return t('邀请码不正确，或已被撤销。', 'Invalid or revoked invitation.')
    case 'CLOUD_SIGN_IN':
    case 'READER_CHANGED':
      return t(
        '登录已过期或其他标签页已切换身份，请重新连接。',
        'The session expired or another tab changed reader. Reconnect.',
      )
    case 'CLOUD_UNAVAILABLE':
    case 'CLOUD_START_FAILED':
      return t(
        '云端翻译暂不可用。若已提交，请先核对任务记录。',
        'Cloud translation is unavailable. Check history before resubmitting.',
      )
    case 'CLOUD_QUOTA':
      return t('云端计算额度已用完。', 'The cloud compute quota has been reached.')
    case 'CLOUD_BUSY':
      return t(
        '已有任务或检查正在运行。请稍后查看任务记录。',
        'A job or check is active. Check history before trying again.',
      )
    case 'DAILY_LIMIT':
      return t('已达到近 24 小时的使用上限。', 'Usage limit reached for the last 24 hours.')
    case 'CLOUD_STORAGE_FULL':
    case 'UPLOAD_QUOTA_EXCEEDED':
      return t(
        '文件空间不足，请先删除不再需要的原件或译稿。',
        'Delete unneeded uploads or jobs to make space.',
      )
    case 'UPLOAD_FAILED':
      return t(
        '文件上传中断。请先查回执，核实原件是否已送达。',
        'Upload interrupted. Check the receipt first.',
      )
    case 'MODEL_STORAGE':
      return t(
        '本机无法保存模型设置，请检查网站存储权限。',
        'Could not store model settings. Check site storage permissions.',
      )
    case 'MODEL_CHANGED':
      return t(
        '配置已在其他标签页更改，请刷新后重试。',
        'Settings changed in another tab. Reload before continuing.',
      )
    case 'TOO_MANY_PROFILES':
      return t('最多保存 12 个模型配置。', 'You can save up to 12 profiles.')
    case 'INVALID_PROVIDER_KEY':
      return t('请核对 API Key，避免空格或换行。', 'Check the API key for spaces or newlines.')
    case 'PROVIDER_REQUEST_REJECTED':
    case 'INVALID_MODEL':
      return t(
        '提供方拒绝了请求。请核对接口地址、模型名、权限和参数。',
        'Request rejected. Check the endpoint, model ID, access and parameters.',
      )
    case 'PROVIDER_RATE_LIMITED':
      return t('提供方已限流。未自动重试。', 'Provider rate limit reached. No automatic retry.')
    case 'EGRESS_DENIED':
      return t(
        '请使用可公开解析的 HTTPS 模型接口。禁止本地、内网地址和重定向。',
        'Use a public HTTPS endpoint. Local or private addresses and redirects are blocked.',
      )
    case 'PAPER_SOURCE_UNAVAILABLE':
      return t(
        '未能从出版方取得原文。请上传有权处理的 PDF。',
        'Publisher copy unavailable. Upload an authorized PDF.',
      )
    case 'CHECK_RECEIPT':
      return t('提交结果尚未确认，请查回执。', 'Submission not confirmed. Check the receipt.')
    case 'TASK_CANCELLED':
      return t(
        '已取消。已发出的调用仍可能计费。',
        'Cancelled. Requests already sent may still be charged.',
      )
    case 'WORKER_SHUTDOWN':
    case 'WORKER_RESTARTED':
    case 'TASK_TIMEOUT':
      return t(
        '任务中断或超时，临时密钥已失效。未自动重试，重译前请核对用量。',
        'Job interrupted or timed out. The temporary key is gone. Check usage before retrying.',
      )
    case 'PROVIDER_ERROR':
    case 'PROVIDER_TIMEOUT':
    case 'PROVIDER_UNREACHABLE':
      return t(
        '模型连接中断或超时。未自动重试，请核对提供方用量。',
        'Model connection failed or timed out. Check provider usage before retrying.',
      )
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
  resetProfiles()
  uploads.value = []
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
  const cloud = origin === cloudOrigin
  if (cloud) {
    headers.set('X-ACP-Client', '1')
    if (connection.value?.cloud) headers.set('X-ACP-Reader', connection.value.identity.client_id)
  } else if (bearer) headers.set('Authorization', 'Bearer ' + bearer)
  if (options.key) headers.set('Idempotency-Key', options.key)
  if (!cloud && options.modelKey) headers.set('X-Provider-Key', options.modelKey)
  if (options.body) headers.set('Content-Type', options.file ? 'application/pdf' : 'application/json')
  if (options.file) headers.set('X-Rights-Confirmed', 'true')
  const timer = new AbortController()
  const end = () => timer.abort()
  const chain = [options.signal, lifetime.signal].filter((x): x is AbortSignal => !!x)
  for (const s of chain) {
    s.throwIfAborted()
    s.addEventListener('abort', end, { once: true })
  }
  const after = setTimeout(
    end,
    cloud && (options.method === 'POST' || options.pdf)
      ? 205000
      : options.body
        ? 137000
        : options.pdf
          ? 120000
          : 18000,
  )
  try {
    const target = cloud ? origin + '?path=' + path.replace('?', '&') : origin + '/v1/' + path
    const res = await fetch(target, {
      method: options.method ?? 'GET',
      headers,
      ...(options.body ? { body: options.body } : {}),
      mode: 'cors',
      redirect: 'error',
      credentials: cloud ? 'same-origin' : 'omit',
      cache: 'no-store',
      referrerPolicy: 'no-referrer',
      signal: timer.signal,
    })
    if (res.status === 204) return
    if (!res.body) fail('INVALID_SERVICE_RESPONSE')
    if (cloud && res.ok && (options.pdf || path.endsWith('/artifacts/text'))) {
      return await signedFile(
        JSON.parse(new TextDecoder().decode(await readLimited(res.body, 32 * 1024))),
        !!options.pdf,
        timer.signal,
      )
    }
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
  if (!connection.value || (!connection.value.cloud && !authorization)) fail('SERVICE_NOT_READY')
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
  const record =
    r.kind === 'upload' && connection.value?.cloud
      ? rememberUpload(
          upload(res.upload ?? (await call('uploads/' + uuidOf(res.id), { method: 'POST' }))),
        )
      : r.kind === 'upload'
        ? upload(res.upload)
        : task(res.task)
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
    const item = connection.value?.cloud
      ? await cloudUpload(file, hash, key)
      : upload(await call('uploads', { method: 'POST', key, body: file, file: true }))
    if (item.sha256 !== hash || item.bytes !== file.size) fail('INTEGRITY_FAILED')
    return item
  })
}
export function sendOrder(order: Order, modelKey: string, resumeFrom?: string) {
  const body = JSON.stringify(order)
  const c = connection.value
  let data = body
  if (c?.cloud) {
    const p = profiles.value.find((m) => m.id === order.provider_id && m.model === order.model)
    if (!p) return fail('MODEL_CHANGED')
    const { id, model, base_url, reasoning, legacy_max_tokens, json_mode } = p
    const key = credential(p) || modelKey
    if (!key) return fail('INVALID_PROVIDER_KEY')
    data = JSON.stringify({
      order,
      profile: { id, model, base_url, reasoning, legacy_max_tokens, json_mode },
      key,
      resume_from: resumeFrom,
    })
  }
  return submit('translation', body, async (key) => {
    if (connection.value !== c) return fail('READER_CHANGED')
    return task(
      await call('translations', { method: 'POST', key, body: data, ...(c?.cloud ? {} : { modelKey }) }),
    )
  })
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
  const c = connection.value
  const result = await call('translations?' + q.toString(), { signal })
  if (c?.cloud && c === connection.value && isObject(result) && Array.isArray(result.uploads)) {
    uploads.value = result.uploads.map(upload)
    if (uploadInfo.value && !uploads.value.some((u) => u.upload_id === uploadInfo.value?.upload_id))
      uploadInfo.value = undefined
  }
  return history(result)
}
export async function remove(kind: 'translations' | 'uploads', id: string) {
  await call(kind + '/' + uuidOf(id), { method: 'DELETE' })
  if (kind === 'uploads') {
    uploads.value = uploads.value.filter((u) => u.upload_id !== id)
    if (uploadInfo.value?.upload_id === id) uploadInfo.value = undefined
  }
}
export async function cancelJob(id: string) {
  const result = task(await call('translations/' + uuidOf(id) + '/cancel', { method: 'POST' }))
  if (result.id !== id) fail('INVALID_SERVICE_RESPONSE')
  return result
}
export async function getUpload(item: Upload, signal: AbortSignal) {
  if (!connection.value?.cloud) return fail('CLOUD_SIGN_IN')
  const blob = await call('uploads/' + uuidOf(item.upload_id), { pdf: true, signal })
  if (!(blob instanceof Blob) || blob.size !== item.bytes) return fail('INTEGRITY_FAILED')
  return blob
}
export async function getText(id: string, signal: AbortSignal) {
  return translated(await call('translations/' + uuidOf(id) + '/artifacts/text', { signal }))
}
export async function getPDF(
  id: string,
  kind: Exclude<Output, 'text'> | 'original',
  signal: AbortSignal,
) {
  const file = await call('translations/' + uuidOf(id) + '/artifacts/' + kind, { pdf: true, signal })
  if (!(file instanceof Blob)) fail('INVALID_SERVICE_RESPONSE')
  return file
}
const cloudOrigin = '/api/translation'
export const uploads = shallowRef<Upload[]>([])

function transferUrl(value: unknown, uploading = false) {
  if (typeof value !== 'string') return fail('INVALID_SERVICE_RESPONSE')
  const u = new URL(value)
  if (
    u.protocol !== 'https:' ||
    u.username ||
    u.password ||
    u.port ||
    (uploading
      ? u.hostname !== 'vercel.com'
      : !/^[a-z0-9]+\.private\.blob\.vercel-storage\.com$/.test(u.hostname))
  )
    fail('INVALID_SERVICE_RESPONSE')
  return u
}
const transfer = {
  redirect: 'error',
  cache: 'no-store',
  credentials: 'omit',
  referrerPolicy: 'no-referrer',
} as const
async function signedFile(spec: unknown, pdf: boolean, signal: AbortSignal) {
  const limit = pdf ? 256 * 1024 * 1024 : 4 * 1024 * 1024
  if (
    !isObject(spec) ||
    !isPin(spec.sha256) ||
    typeof spec.bytes !== 'number' ||
    spec.bytes <= 0 ||
    spec.bytes > limit
  )
    return fail('INVALID_SERVICE_RESPONSE')
  const response = await fetch(transferUrl(spec.url), { ...transfer, signal })
  if (!response.ok || !response.body) throw new ServiceFailure(410, 'ARTIFACT_UNAVAILABLE')
  const bytes = await readLimited(response.body, spec.bytes)
  if (bytes.length !== spec.bytes || (await digest(bytes)) !== spec.sha256) fail('INTEGRITY_FAILED')
  if (pdf) {
    if (new TextDecoder().decode(bytes.slice(0, 5)) !== '%PDF-') fail('INTEGRITY_FAILED')
    return new Blob([bytes], { type: 'application/pdf' })
  }
  return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes))
}
export function syncProviders() {
  const c = connection.value
  if (c?.cloud) c.identity.providers = cloudProviders()
}
export async function openCloud(signal: AbortSignal, invite?: string) {
  let x: unknown
  try {
    x = await request(
      cloudOrigin,
      'session',
      '',
      invite ? { method: 'POST', body: JSON.stringify({ invite }), signal } : { signal },
    )
  } catch (e) {
    if (!invite && e instanceof ServiceFailure && e.status === 401) return
    throw e
  }
  if (
    !isObject(x) ||
    typeof x.client_id !== 'string' ||
    !/^[0-9a-f]{32}$/.test(x.client_id) ||
    !Array.isArray(x.uploads)
  )
    return fail('INVALID_SERVICE_RESPONSE')
  const features = capabilities(x.features)
  const owner = await digest(JSON.stringify([location.origin, features.instance_id, x.client_id]))
  if (
    !Array.isArray(x.active) ||
    !Number.isSafeInteger(x.retention_hours) ||
    !Number.isSafeInteger(x.receipt_hours)
  )
    return fail('INVALID_SERVICE_RESPONSE')
  const active = x.active.map(task)
  const files = x.uploads.map(upload)
  signal.throwIfAborted()
  disconnect()
  loadProfiles(x.client_id)
  uploads.value = files
  connection.value = {
    cloud: true,
    origin: cloudOrigin,
    owner,
    features,
    identity: {
      client_id: x.client_id,
      label: t('云端翻译', 'Cloud translation'),
      providers: cloudProviders(),
      limits: features.limits,
      retention_hours: Number(x.retention_hours),
      receipt_hours: Number(x.receipt_hours),
    },
  }
  await receipts()
  return active
}
export async function signOut() {
  if (connection.value?.cloud) {
    try {
      await call('session', { method: 'DELETE' })
    } catch (e) {
      // A different login in another tab must keep its own cookie.
      if (!(e instanceof ServiceFailure && e.status === 401)) throw e
    }
  }
  disconnect()
}
export async function testProfile(profile: CloudModel, key: string, list: boolean, signal: AbortSignal) {
  if (!connection.value?.cloud) return fail('CLOUD_SIGN_IN')
  const x = await call(list ? 'models' : 'test', {
    method: 'POST',
    body: JSON.stringify({ profile, key }),
    signal,
  })
  if (!isObject(x)) return fail('INVALID_SERVICE_RESPONSE')
  if (list) {
    if (!Array.isArray(x.models) || !x.models.every((m) => typeof m === 'string'))
      return fail('INVALID_SERVICE_RESPONSE')
    return x.models as string[]
  }
  if (x.ok !== true) return fail('INVALID_SERVICE_RESPONSE')
}
function rememberUpload(item: Upload) {
  uploads.value = [item, ...uploads.value.filter((u) => u.upload_id !== item.upload_id)]
  return item
}
async function cloudUpload(file: File, sha256: string, key: string) {
  const c = connection.value
  const signal = lifetime.signal
  const reservation = await call('uploads', {
    method: 'POST',
    key,
    body: JSON.stringify({ bytes: file.size, sha256, rights_confirmed: true }),
  })
  if (!isObject(reservation)) return fail('INVALID_SERVICE_RESPONSE')
  if (reservation.upload) return rememberUpload(upload(reservation.upload))
  const id = uuidOf(reservation.id)
  const response = await fetch(transferUrl(reservation.url, true), {
    ...transfer,
    method: 'PUT',
    body: file,
    headers: { 'Content-Type': 'application/pdf' },
    signal: AbortSignal.any([signal, AbortSignal.timeout(600000)]),
  })
  if (!response.ok) throw new ServiceFailure(502, 'UPLOAD_FAILED')
  if (connection.value !== c) return fail('READER_CHANGED')
  const item = upload(await call('uploads/' + id, { method: 'POST' }))
  if (item.upload_id !== id) return fail('INTEGRITY_FAILED')
  return rememberUpload(item)
}

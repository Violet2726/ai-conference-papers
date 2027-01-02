import {
  owner as accountId,
  expired,
  setAccount,
  invalidate,
  onInvalidated,
  type Account,
} from '../account/session.ts'
import { shallowRef, shallowReactive, ref, watch } from 'vue'
import { isObject, fail, isPin, CatalogFailure } from '../../../contracts/catalog.ts'
import { digest, readLimited } from '../../../contracts/bytes.ts'
import { transferUrl, pdfRequest, type PdfRequest } from './transfer.ts'
import { change, storageMode, getAll } from '../library/database.ts'
import { checkedPdfPosition } from '../../../contracts/position.ts'
import { availablePdfs } from '../../../contracts/editions.ts'
import {
  recentJobCount,
  paperOf,
  capabilities,
  session,
  history,
  uuidOf,
  upload,
  task,
  translated,
} from '../../../contracts/translation.ts'
import type {
  Capabilities,
  Session,
  Order,
  Output,
  Task,
  Upload,
} from '../../../contracts/translation.ts'
import {
  profiles,
  credential,
  consumeKey,
  loadProfiles,
  resetProfiles,
  cloudProviders,
  type Profile,
} from './profiles.ts'
import type { CloudModel } from '../../../contracts/model.ts'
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
  remote?: boolean
  paper?: string | undefined
  kind: 'translation' | 'upload'
  when: number
}
export const connection = shallowRef<Connection>()
// Private results live only in the authenticated tab. No model profile or task
// body is needed to recover the list and read an existing file after reload.
export const cloudJobs = shallowRef<Task[]>([])
export const viewing = ref('')
const removedJobs = new Set<string>()
let lastChange = 0
function announceChange() {
  if (connection.value?.cloud) {
    lastChange++
    invalidate()
  }
}
export { paperOf }
function rememberJobs(items: Task[]) {
  if (!connection.value?.cloud) return
  const known = new Map(cloudJobs.value.map((j) => [j.id, j]))
  for (const j of items) {
    if (removedJobs.has(j.id)) continue
    const old = known.get(j.id)
    if (old && Date.parse(old.updated_at) > Date.parse(j.updated_at)) continue
    if (
      old &&
      ['failed', 'succeeded', 'cancelled'].includes(old.status) &&
      ['queued', 'running'].includes(j.status)
    )
      continue
    known.set(j.id, j)
  }
  cloudJobs.value = Array.from(known.values()).sort(
    (a, b) => Date.parse(b.created_at) - Date.parse(a.created_at),
  )
}
// Only an explicit selection overrides the ordering of a paper's results.
export const openedPdfs = shallowReactive(new Map<string, string>())
export function jobFor(id: string, kind: Task['kind']) {
  if (kind === 'pdf') {
    const choices = availablePdfs(cloudJobs.value, id)
    const preferred = openedPdfs.get(id)
    return choices.find((j) => j.id === preferred) ?? choices[0]
  }
  const matches = cloudJobs.value.filter(
    (j) =>
      paperOf(j) === id &&
      j.kind === kind &&
      j.artifact_state === 'available' &&
      (!j.expires_at || Date.parse(j.expires_at) > Date.now()),
  )
  return matches[0]
}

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
  reference: string
  constructor(status: number, code: string, reference = '') {
    super(code)
    this.reference = reference
    this.status = status
  }
}
export function serviceMessage(code: string) {
  switch (code) {
    case 'NOT_ACCEPTED':
      return t(
        '已核实这次提交未受理，没有启动翻译。可以重新提交。',
        'The submission was not accepted. No translation started. You can submit again.',
      )
    case 'DATABASE_UNAVAILABLE':
      return t(
        '暂时无法连接账号数据库，请稍后重试。',
        'Account storage is temporarily unavailable. Try again shortly.',
      )
    case 'RECEIPT_REMOVED':
      return t('已受理的任务或文件已删除。', 'The accepted job or file has been removed.')
    case 'CLOUD_SIGN_IN':
    case 'ACCOUNT_CHANGED':
      return t(
        '登录已过期或其他标签页已切换身份，请重新连接。',
        'The session expired or another tab changed account. Reconnect.',
      )
    case 'CLOUD_IMAGE_MISMATCH':
      return t(
        '云端翻译环境与任务版本不一致，已停止本次启动。请联系服务维护者核对版本。',
        'The worker version does not match this job. Startup stopped. Ask the service operator to check the deployment.',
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
      return t('相关任务正在运行，请先完成或取消该任务。', 'Finish or cancel the related job first.')
    case 'CLOUD_CAPACITY':
      return t(
        '云端计算资源暂时已满，请稍后再试。未调用模型。',
        'Cloud capacity is temporarily full. No model request was sent.',
      )
    case 'RESUME_UNAVAILABLE':
      return t(
        '未能验证保存的翻译片段。请查看原任务，或自行选择从头翻译。',
        'Saved work unavailable. Check the original task or start a new translation.',
      )
    case 'RESUME_MISMATCH':
      return t(
        '原文、范围或模型配置已变化。请使用原设置继续，或另行翻译。',
        'The file, pages or model profile changed. Restore the original selection or translate again.',
      )
    case 'CLOUD_PUBLICATION_FAILED':
      return t(
        '未能完整保存译稿。请核对用量，优先使用已保存的翻译片段。',
        'Saving the files failed. Check usage and reuse saved responses if available.',
      )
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
    case 'MODEL_IN_USE':
      return t(
        '此模型有排队或运行中的任务，请在任务结束或取消后修改。',
        'Finish or cancel active jobs before changing this model.',
      )
    case 'KEY_UNAVAILABLE':
      return t('密钥服务暂不可用。', 'The key service is unavailable.')
    case 'MODEL_RESULT_UNKNOWN':
      return t(
        '上次模型调用结果未知，未自动重发。继续可能重复计费。',
        'A model request may have been billed. It was not resent automatically. Resuming may incur another charge.',
      )
    case 'MODEL_CHANGED':
      return t(
        '模型配置已在其他设备或标签页更改，请刷新后重试。',
        'Model settings changed on another device or tab. Reload before continuing.',
      )
    case 'INVALID_PROVIDER_KEY':
      return t('请核对 API Key，避免空格或换行。', 'Check the API key for spaces or newlines.')
    case 'PROVIDER_REQUEST_REJECTED':
    case 'INVALID_MODEL':
      return t(
        '提供方拒绝了请求。请核对接口地址、模型名、权限和参数。',
        'Request rejected. Check the endpoint, model ID, access and parameters.',
      )
    case 'PROVIDER_RATE_LIMITED':
      return t('模型提供方仍在限流，请稍后继续。', 'The provider is rate limiting requests. Try later.')
    case 'EGRESS_DENIED':
      return t(
        '请使用可公开解析的 HTTPS 模型接口。禁止本地、内网地址和重定向。',
        'Use a public HTTPS endpoint. Local or private addresses and redirects are blocked.',
      )
    case 'PUBLISHER_ACCESS_REQUIRED':
      return t(
        '出版方未允许云端直接下载。请在浏览器中打开原文，下载后在这里上传。',
        'The publisher declined the cloud download. Open the paper in your browser, download the PDF and upload it here.',
      )
    case 'PUBLISHER_NOT_FOUND':
      return t(
        '出版方未找到该文件。请从论文主页取得 PDF 并上传。',
        'The publisher could not find the file. Upload a copy from the paper page.',
      )
    case 'PUBLISHER_REDIRECT_BLOCKED':
      return t(
        '出版方跳转到了不受支持的地址。请在浏览器中下载原文后上传。',
        'Unsupported publisher redirect. Download the PDF in your browser and upload it.',
      )
    case 'PUBLISHER_NOT_PDF':
      return t(
        '出版方返回的不是可读取的 PDF。请下载原文后上传。',
        'The publisher did not return a readable PDF. Download and upload it instead.',
      )
    case 'PUBLISHER_RATE_LIMITED':
      return t(
        '出版方暂时限制了下载频率。可稍后再试或上传原文。',
        'The publisher is limiting downloads. Try later or upload the PDF.',
      )
    case 'PUBLISHER_INTERRUPTED':
    case 'PUBLISHER_TIMEOUT':
    case 'PUBLISHER_UNAVAILABLE':
      return t(
        '从出版方下载时超时或中断。可直接上传原文，或稍后重试。',
        'The publisher download timed out or was interrupted. Upload the PDF or try later.',
      )
    case 'PUBLISHER_EGRESS_DENIED':
      return t(
        '云端网络无法安全连接到出版方，请自行下载并上传原文。',
        'A safe connection to the publisher was unavailable. Upload the original PDF.',
      )
    case 'PAPER_FILE_MISMATCH':
      return t(
        '首页题名与所选论文未能匹配。请检查文件，或从任务中心单独翻译这份 PDF。',
        'The first page could not be matched to the paper. Check the file or translate it separately in Jobs.',
      )
    case 'PAPER_NOT_FOUND':
    case 'PAPER_SOURCE_DISABLED':
    case 'CATALOG_INTEGRITY_FAILED':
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
      return t(
        '模型服务暂时异常。请求可能已计费，请先核对用量。',
        'The provider returned an error. Check usage before trying again.',
      )
    case 'PROVIDER_TIMEOUT':
    case 'PROVIDER_UNREACHABLE':
      return t(
        '模型连接中断或超时。未重发结果不确定的请求，请核对提供方用量。',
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
        '请按顺序填写连续页码，也可选择全文。',
        'Select consecutive pages in order or choose the full paper.',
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
    case 'PDF_DOWNLOAD_INTERRUPTED':
      return t(
        '文件下载中断。恢复联网后可重新打开或下载 PDF。',
        'PDF download interrupted. Reconnect and open or download the file again.',
      )
    case 'PDF_TOO_LARGE':
      return t(
        'PDF 超过单个文件的大小上限，请选择较小的文件。',
        'This PDF is too large. Select a smaller file.',
      )
    case 'PDF_PAGE_LIMIT_EXCEEDED':
      return t(
        '原件总页数超过当前处理上限，请先按章节拆分文件。',
        'The document has too many pages. Split it into smaller files.',
      )
    case 'PDF_INSPECTION_TIMEOUT':
      return t(
        '检查 PDF 超时。可将文件拆分后上传。',
        'PDF validation timed out. Try uploading a smaller section.',
      )
    case 'UNSUPPORTED_SCANNED_PDF':
      return t(
        '所选页没有可提取的正文。请选择可复制文字的版本或其他页码。',
        'No extractable text on these pages. Select other pages or a text-based PDF.',
      )
    case 'WORKER_RESOURCE_LIMIT':
    case 'INSUFFICIENT_DISK_SPACE':
    case 'OUTPUT_TOO_LARGE':
      return t(
        '这份文件超出可用处理空间。请缩小页段或只选一种输出。',
        'This file exceeded available resources. Try fewer pages or one output format.',
      )
    case 'MODEL_OUTPUT_TRUNCATED':
      return t(
        '模型回复在生成完成前达到长度上限。请检查输出预算和服务商支持的回复长度。',
        'The model reached its output limit. Check your budget and the provider’s response length.',
      )
    case 'MODEL_REFUSED':
      return t(
        '模型拒绝处理所选内容，请检查内容和模型适用范围。',
        'The model declined the request. Check the content and provider policy.',
      )
    case 'MODEL_OUTPUT_INVALID':
    case 'MODEL_OUTPUT_INCOMPLETE':
    case 'MODEL_LANGUAGE_MISMATCH':
    case 'MODEL_OUTPUT_TOO_LARGE':
      return t(
        '模型未返回完整、符合格式的中文译文。请检查兼容性设置或更换模型。',
        'Invalid or incomplete translation. Check compatibility settings or choose another model.',
      )
    case 'PROTECTED_CONTENT_MISMATCH':
      return t(
        '公式、数值或引文未通过一致性检查，未交付译稿。请尝试更换模型或缩小页段。',
        'Formula, number or citation checks failed. Try a different model or page range.',
      )
    case 'TRANSLATION_COVERAGE_FAILED':
    case 'OUTPUT_COVERAGE_FAILED':
    case 'OUTPUT_TRANSLATION_MISSING':
    case 'OUTPUT_INVALID':
    case 'OUTPUT_MISSING':
      return t(
        '译稿未通过页面完整性或文本覆盖检查。请缩小页段后再试。',
        'Page integrity or coverage checks failed. Try a shorter range.',
      )
    case 'MODEL_CHANNEL_INVALID':
      return t(
        '渲染进程与模型通道的连接已中断。已发送的请求可能计费，继续前请核对用量。',
        'The renderer lost its model connection. Check usage before resuming because submitted calls may be billed.',
      )
    case 'ENGINE_WORKER_FAILED':
    case 'TRANSLATION_FAILED':
      return t(
        '未能完成翻译。请先核对任务阶段和用量。若尚未取得原文，可改为上传 PDF。',
        'Translation did not finish. Check the stage and usage. Upload the PDF if retrieval failed.',
      )
    case 'INVALID_PDF_URL':
      return t(
        '需要公开 HTTPS 论文链接，请移除访问令牌、身份和片段。',
        'Use a public HTTPS paper link without credentials, fragments or access tokens.',
      )
    case 'INVALID_PDF':
      return t(
        '请选择完整且未加密的文字版 PDF，不含表单、附件或活动脚本。',
        'Choose a readable, unencrypted PDF.',
      )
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
      (label || reasons[e.status] || t('服务未完成请求。', 'Service request failed.')) +
      ' ' +
      e.message +
      (e.reference ? ' · ' + e.reference : '')
    )
  }
  if (e instanceof CatalogFailure) return serviceMessage(e.code) || issue(e)
  if (e instanceof Error && serviceMessage(e.message)) return serviceMessage(e.message)
  if (connection.value?.cloud)
    return t(
      '与云端的连接中断。可在任务记录中核对进度，请勿重复提交。',
      'Connection lost. Check job history before submitting again.',
    )
  return t(
    '连接中断。请检查服务地址、允许的网页来源与服务状态。',
    'Connection interrupted. Check the service address, allowed origin and availability.',
  )
}
export function disconnect() {
  dropPdf()
  viewing.value = ''
  lifetime.abort()
  lifetime = new AbortController()
  authorization = ''
  resetProfiles()
  cloudJobs.value = []
  removedJobs.clear()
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
  pdf?: PdfRequest
  progress?: ((percent: number) => void) | undefined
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
    if (accountId) headers.set('X-ACP-Account', accountId)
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
    cloud && (path === 'translations' || path.startsWith('operations/'))
      ? 30000
      : cloud && (options.method === 'POST' || options.pdf)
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
    if (cloud && res.ok && options.pdf) {
      const grant: unknown = JSON.parse(new TextDecoder().decode(await readLimited(res.body, 32 * 1024)))
      const file = await signedPdf(grant, options.pdf, timer.signal, options.progress)
      return { file, position: isObject(grant) ? grant.position : undefined }
    }
    if (res.ok && options.pdf) {
      const bytes = await readLimited(res.body, 256 * 1024 * 1024)
      const checksum = res.headers.get('X-Content-SHA256')
      if (
        !isPin(checksum) ||
        ('sha256' in options.pdf && options.pdf.sha256 !== checksum) ||
        (await digest(bytes)) !== checksum ||
        new TextDecoder().decode(bytes.slice(0, 5)) !== '%PDF-'
      )
        fail('INTEGRITY_FAILED')
      return { file: new Blob([bytes], { type: 'application/pdf' }) }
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
      if (cloud && ['ACCOUNT_CHANGED', 'CLOUD_SIGN_IN'].includes(code)) expired.value = true
      const reference =
        isObject(result) &&
        typeof result.request_id === 'string' &&
        /^[a-f0-9-]{36}$/.test(result.request_id)
          ? result.request_id.slice(0, 8)
          : ''
      throw new ServiceFailure(res.status, code, reference)
    }
    return result
  } catch (e) {
    if (
      cloud &&
      options.pdf &&
      !chain.some((s) => s.aborted) &&
      (e instanceof TypeError ||
        (e instanceof DOMException && ['AbortError', 'NetworkError'].includes(e.name)))
    )
      fail('PDF_DOWNLOAD_INTERRUPTED')
    throw e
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
  const path = 'operations/' + uuidOf(r.key)
  const res = connection.value?.cloud
    ? await call(path + '/resolve', { method: 'POST', body: JSON.stringify({ kind: r.kind }) })
    : await call(path)
  if (!isObject(res) || r.kind !== res.kind) fail('INVALID_SERVICE_RESPONSE')
  if (res.state === 'not_accepted' || res.state === 'removed') {
    await forget(r)
    throw new ServiceFailure(409, res.state === 'not_accepted' ? 'NOT_ACCEPTED' : 'RECEIPT_REMOVED')
  }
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
    !r.remote &&
    (await digest(JSON.stringify([r.owner, 'upload', record.sha256]))) !== r.id
  )
    fail('INTEGRITY_FAILED')
  if (connection.value?.owner !== r.owner) fail('SERVICE_NOT_READY')
  await forget(r)
  if ('id' in record) rememberJobs([record])
  return record
}
// The exact same operation in another tab must be resolved before resubmission.
// The ledger contains no filename, paper text, service token or model key.
async function submit<T>(
  kind: Receipt['kind'],
  fingerprint: string,
  run: (key: string) => Promise<T>,
  remote = false,
  paper?: string,
) {
  const owner = connection.value?.owner
  if (!owner || sending.value) fail('PENDING_OPERATION')
  sending.value = true
  try {
    if (storageMode.value !== 'persistent' || receiptProblem.value) fail('STORAGE_UNAVAILABLE')
    const key = crypto.randomUUID()
    const id = await digest(JSON.stringify([owner, kind, fingerprint]))
    const r: Receipt = { owner, kind, id, key, when: Date.now(), remote, paper }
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
      if (
        e instanceof ServiceFailure &&
        [400, 401, 403, 404, 409, 413, 415, 422, 429].includes(e.status)
      )
        await forget(r)
      else if (connection.value?.cloud && kind === 'translation') {
        // Resolve the uncertain operation under the same account lock as submit.
        // No second translation POST is made, even on a network timeout.
        try {
          const found = await recover(r)
          if ('id' in found) return found as T
        } catch (check) {
          if (
            check instanceof ServiceFailure &&
            ['NOT_ACCEPTED', 'RECEIPT_REMOVED'].includes(check.message)
          )
            throw check
          await receipts()
        }
      } else await receipts()
      throw e
    }
  } finally {
    sending.value = false
  }
}
export async function sendUrl(url: string, paper?: string) {
  if (!connection.value?.cloud) return fail('CLOUD_SIGN_IN')
  return submit(
    'upload',
    await digest(url),
    async (key) =>
      rememberUpload(
        upload(
          await call('imports', {
            method: 'POST',
            key,
            body: JSON.stringify({ url, rights_confirmed: true }),
          }),
        ),
      ),
    true,
    paper,
  )
}
export async function sendUpload(file: File, hash: string, paper?: string) {
  return submit(
    'upload',
    hash,
    async (key) => {
      const item = connection.value?.cloud
        ? await cloudUpload(file, hash, key)
        : upload(await call('uploads', { method: 'POST', key, body: file, file: true }))
      if (item.sha256 !== hash || item.bytes !== file.size) fail('INTEGRITY_FAILED')
      return item
    },
    false,
    paper,
  )
}
export async function sendOrder(
  order: Order,
  modelKey: string,
  resumeFrom?: string,
  file_label?: string,
  retain?: boolean,
  repairFrom?: string,
  expectedVersion?: number,
) {
  const body = JSON.stringify(order)
  const c = connection.value
  let data = body
  let localFingerprint = body
  if (c?.cloud) {
    const p = profiles.value.find((m) => m.id === order.provider_id && m.model === order.model)
    if (!p || (expectedVersion !== undefined && p.version !== expectedVersion))
      return fail('MODEL_CHANGED')
    const key = modelKey || credential(p)
    if (!key && !p.has_key) return fail('INVALID_PROVIDER_KEY')
    localFingerprint = JSON.stringify([order, p.version, !!key, resumeFrom, repairFrom, retain])
    data = JSON.stringify({
      order,
      model_id: p.id,
      version: p.version,
      ...(key ? { key } : {}),
      resume_from: resumeFrom,
      repair_from: repairFrom,
      retain,
      file_label,
    })
  }
  const accepted = await submit(
    'translation',
    localFingerprint,
    async (key) => {
      if (connection.value !== c) return fail('ACCOUNT_CHANGED')
      const created = task(
        await call('translations', {
          method: 'POST',
          key,
          body: data,
          ...(c?.cloud ? {} : { modelKey }),
        }),
      )
      return created
    },
    false,
    order.source.type === 'paper' ? order.source.paper_id : order.source.reader_paper_id,
  )
  if (connection.value === c) {
    announceChange()
    const created = accepted
    rememberJobs([created])
    if (created.file_label && created.source.upload_id) {
      const u = uploads.value.find((v) => v.upload_id === created.source.upload_id)
      if (u) rememberUpload({ ...u, label: created.file_label })
    }
    const p = profiles.value.find((m) => m.id === order.provider_id)
    if (c?.cloud && p) consumeKey(p)
    if (c?.cloud && order.kind === 'pdf') void refreshCloud()
  }
  return accepted
}
export async function fetchTask(id: string, signal: AbortSignal) {
  const result = task(await call('translations/' + uuidOf(id), { signal }))
  if (result.id !== id) fail('INVALID_SERVICE_RESPONSE')
  rememberJobs([result])
  return result
}
export async function listJobs(signal: AbortSignal, paperId?: string, cursor?: string, ready?: 'pdf') {
  const q = new URLSearchParams({ limit: '20' })
  if (paperId) q.set('paper_id', paperId)
  if (ready) q.set('ready', ready)
  if (cursor) q.set('cursor', cursor)
  const c = connection.value
  const result = await call('translations?' + q.toString(), { signal })
  if (c?.cloud && c === connection.value && isObject(result) && Array.isArray(result.uploads)) {
    uploads.value = result.uploads.map(upload)
    if (uploadInfo.value && !uploads.value.some((u) => u.upload_id === uploadInfo.value?.upload_id))
      uploadInfo.value = undefined
  }
  const page = history(result)
  if (c === connection.value) rememberJobs(page.items)
  return page
}
// The initial session is bounded. An older full paper can sit behind
// many newer translations. Reuse the account's paged history on demand.
export async function loadPaperHistory(id: string, signal: AbortSignal) {
  if (!connection.value?.cloud || cloudJobs.value.length < recentJobCount) return
  let cursor: string | undefined
  do {
    const result = await listJobs(signal, id, cursor)
    if (signal.aborted || !result.next_cursor || cursor === result.next_cursor) return
    cursor = result.next_cursor
  } while (true)
}
export async function remove(kind: 'translations' | 'uploads', id: string) {
  await call(kind + '/' + uuidOf(id), { method: 'DELETE' })
  announceChange()
  if (kind === 'translations') {
    removedJobs.add(id)
    dropPdf()
  }
  if (kind === 'translations') cloudJobs.value = cloudJobs.value.filter((j) => j.id !== id)
  if (kind === 'uploads') {
    uploads.value = uploads.value.filter((u) => u.upload_id !== id)
    if (uploadInfo.value?.upload_id === id) uploadInfo.value = undefined
  }
}
export async function keepJob(id: string) {
  const result = task(await call('translations/' + uuidOf(id) + '/keep', { method: 'POST' }))
  announceChange()
  rememberJobs([result])
  return result
}
export async function keepUpload(id: string) {
  rememberUpload(upload(await call('uploads/' + uuidOf(id) + '/keep', { method: 'POST' })))
  announceChange()
}
export async function cancelJob(id: string) {
  const result = task(await call('translations/' + uuidOf(id) + '/cancel', { method: 'POST' }))
  if (result.id !== id) fail('INVALID_SERVICE_RESPONSE')
  announceChange()
  rememberJobs([result])
  return result
}
export async function getUpload(item: Upload, signal: AbortSignal) {
  if (!connection.value?.cloud) return fail('CLOUD_SIGN_IN')
  const id = uuidOf(item.upload_id)
  const downloaded = await call('uploads/' + id, {
    pdf: { kind: 'upload', id, sha256: item.sha256, bytes: item.bytes },
    signal,
  })
  if (!isObject(downloaded) || !(downloaded.file instanceof Blob) || downloaded.file.size !== item.bytes)
    return fail('INTEGRITY_FAILED')
  return downloaded.file
}
export async function getText(id: string, signal: AbortSignal) {
  return translated(await call('translations/' + uuidOf(id) + '/artifacts/text', { signal }))
}
export async function getPDF(
  job: Task,
  kind: Exclude<Output, 'text'> | 'original',
  signal: AbortSignal,
  progress?: (percent: number) => void,
) {
  const read = await call('translations/' + uuidOf(job.id) + '/artifacts/' + kind, {
    pdf: pdfRequest(job, kind),
    signal,
    progress,
  })
  if (!isObject(read) || !(read.file instanceof Blob)) fail('INVALID_SERVICE_RESPONSE')
  const position =
    read.position === undefined
      ? undefined
      : checkedPdfPosition(read.position, (v) => Number.isSafeInteger(v) && Number(v) >= 0)
  return { file: read.file, position }
}
const cloudOrigin = '/api/translation'
export const uploads = shallowRef<Upload[]>([])

const transfer = {
  redirect: 'error',
  cache: 'no-store',
  credentials: 'omit',
  referrerPolicy: 'no-referrer',
} as const
// A pair of editions may be warm in the current tab. Each read still
// requires a fresh grant. Never retain URLs or write these bytes to storage.
export const pdfCacheBytes = 64 * 1024 ** 2
const verified = new Map<string, { file: Blob; owner: string; timer: ReturnType<typeof setTimeout> }>()
function dropPdf() {
  for (const entry of verified.values()) clearTimeout(entry.timer)
  verified.clear()
}
function expirePdf(sha: string) {
  return setTimeout(() => verified.delete(sha), 120000)
}
// A visible document already owns the same Blob. Start the short
// retention window on departure, without pinning any additional file.
export function holdVerifiedPdf(file: Blob) {
  for (const [sha, entry] of verified) {
    if (entry.file !== file) continue
    clearTimeout(entry.timer)
    return () => {
      if (verified.get(sha) === entry) entry.timer = expirePdf(sha)
    }
  }
}
function rememberPdf(sha: string, file: Blob, owner: string) {
  // An oversize spread is never cached. A previously verified
  // translation can still fit, subject to a fresh grant on return.
  if (file.size > pdfCacheBytes) return
  const existing = verified.get(sha)
  if (existing) {
    clearTimeout(existing.timer)
    verified.delete(sha)
  }
  let total = file.size
  for (const entry of verified.values()) total += entry.file.size
  for (const [digest, entry] of verified) {
    if (total <= pdfCacheBytes && verified.size < 2) break
    total -= entry.file.size
    clearTimeout(entry.timer)
    verified.delete(digest)
  }
  verified.set(sha, { file, owner, timer: expirePdf(sha) })
}
async function signedPdf(
  spec: unknown,
  request: PdfRequest,
  signal: AbortSignal,
  progress?: Options['progress'],
) {
  const limit = 256 * 1024 * 1024
  if (
    !isObject(spec) ||
    !isPin(spec.sha256) ||
    typeof spec.bytes !== 'number' ||
    !Number.isSafeInteger(spec.bytes) ||
    spec.bytes <= 0 ||
    spec.bytes > limit
  )
    return fail('INVALID_SERVICE_RESPONSE')
  if (
    ('sha256' in request && request.sha256 !== spec.sha256) ||
    ('bytes' in request && request.bytes !== spec.bytes)
  )
    fail('INTEGRITY_FAILED')
  const url = await transferUrl(spec.url, accountId, request, 'GET')
  const owner = connection.value?.cloud && connection.value.owner
  signal.throwIfAborted()
  const hit = verified.get(spec.sha256)
  if (owner && hit?.owner === owner && hit.file.size === spec.bytes) return hit.file
  const response = await fetch(url, { ...transfer, signal })
  if (response.status >= 500) fail('PDF_DOWNLOAD_INTERRUPTED')
  if (!response.ok || !response.body) throw new ServiceFailure(410, 'ARTIFACT_UNAVAILABLE')
  // The grant gives the exact size. Fill one owned buffer instead of
  // retaining the response chunks while allocating a second full copy.
  const bytes = new Uint8Array(spec.bytes)
  const reader = response.body.getReader()
  let offset = 0
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    if (offset + value.length > bytes.length) {
      await reader.cancel()
      fail('INTEGRITY_FAILED')
    }
    bytes.set(value, offset)
    offset += value.length
    progress?.(Math.floor((offset * 100) / bytes.length))
  }
  if (offset !== spec.bytes || (await digest(bytes)) !== spec.sha256) fail('INTEGRITY_FAILED')
  signal.throwIfAborted()
  if (new TextDecoder().decode(bytes.slice(0, 5)) !== '%PDF-') fail('INTEGRITY_FAILED')
  const file = new Blob([bytes], { type: 'application/pdf' })
  if (owner && owner === connection.value?.owner) rememberPdf(spec.sha256, file, owner)
  return file
}
export function syncProviders() {
  const c = connection.value
  if (c?.cloud) c.identity.providers = cloudProviders()
}
watch(profiles, syncProviders, { flush: 'sync' })
export async function openCloud(signal: AbortSignal) {
  if (!accountId || expired.value) return
  const x = await request(cloudOrigin, 'session', '', { signal })
  if (
    !isObject(x) ||
    x.client_id !== accountId ||
    !Array.isArray(x.models) ||
    !Array.isArray(x.uploads) ||
    !Array.isArray(x.active) ||
    !Array.isArray(x.recent)
  )
    return fail('INVALID_SERVICE_RESPONSE')
  const features = capabilities(x.features)
  const owner = await digest(JSON.stringify([location.origin, features.instance_id, accountId]))
  const active = x.active.map(task),
    recent = x.recent.map(task),
    files = x.uploads.map(upload)
  signal.throwIfAborted()
  disconnect()
  if (isObject(x.account)) setAccount(x.account as Account)
  loadProfiles(x.models as Profile[])
  uploads.value = files
  connection.value = {
    cloud: true,
    origin: cloudOrigin,
    owner,
    features,
    identity: {
      client_id: accountId,
      label: t('云端翻译', 'Cloud translation'),
      providers: cloudProviders(),
      limits: features.limits,
      retention_hours: 0,
      receipt_hours: 0,
    },
  }
  rememberJobs([...recent, ...active])
  await receipts()
  void reconcileReceipts()
  return active
}
// A small, versioned refresh for visible authenticated tabs. We never replace
// a live Connection or a form because another device updated a task.
let refreshing: Promise<void> | undefined
let queuedRefresh = false
export function refreshCloud() {
  if (!accountId || expired.value || document.hidden || !navigator.onLine) return
  if (refreshing) {
    queuedRefresh = true
    return refreshing
  }
  const c = connection.value
  if (!c) return restoreCloud()
  if (!c.cloud) return
  const generation = lastChange
  const beforeProfiles = profiles.value
  const watch = Object.fromEntries(
    cloudJobs.value
      .filter((job, i) => i < 100 || job.id === viewing.value)
      .map((j) => [j.id, j.updated_at + '/' + j.artifact_state]),
  )
  refreshing = (async () => {
    const x = await call('session', {
      method: 'POST',
      body: JSON.stringify({ watch }),
      signal: AbortSignal.timeout(20000),
    })
    if (
      connection.value !== c ||
      !isObject(x) ||
      x.client_id !== accountId ||
      !Array.isArray(x.models) ||
      !Array.isArray(x.active) ||
      !Array.isArray(x.recent) ||
      !Array.isArray(x.uploads)
    )
      return
    if (lastChange !== generation || beforeProfiles !== profiles.value) {
      queuedRefresh = true
      return
    }
    if (isObject(x.account)) setAccount(x.account as Account)
    loadProfiles(x.models as Profile[])
    uploads.value = x.uploads.map(upload)
    if (uploadInfo.value && !uploads.value.some((u) => u.upload_id === uploadInfo.value?.upload_id))
      uploadInfo.value = undefined
    if (Array.isArray(x.removed) && x.removed.length) {
      dropPdf()
      for (const id of x.removed) removedJobs.add(uuidOf(id))
      cloudJobs.value = cloudJobs.value.filter((j) => !removedJobs.has(j.id))
    }
    const changed = [...x.active, ...x.recent].map(task)
    if (changed.length) rememberJobs(changed)
    await reconcileReceipts()
  })()
    .catch(() => {
      /* Keep the last coherent view while offline. */
    })
    .finally(() => {
      refreshing = undefined
      if (queuedRefresh) {
        queuedRefresh = false
        void refreshCloud()
      }
    })
  return refreshing
}
export function startCloudSync() {
  if (!accountId) return
  let timer: ReturnType<typeof setTimeout>
  const refresh = () => {
    clearTimeout(timer)
    timer = setTimeout(() => void refreshCloud(), 160)
  }
  onInvalidated(() => {
    lastChange++
    refresh()
  })
  watch(expired, (v) => {
    if (v && connection.value?.cloud) disconnect()
  })
  window.addEventListener('pageshow', refresh)
  window.addEventListener('online', refresh)
  window.addEventListener('focus', refresh)
  document.addEventListener('visibilitychange', refresh)
  setInterval(refresh, 45000)
  void restoreCloud()
}
let reconciling = false
async function reconcileReceipts() {
  if (reconciling || !connection.value?.cloud || sending.value) return
  reconciling = true
  try {
    await receipts()
    for (const item of pending.value) {
      if (item.kind !== 'translation' || Date.now() - item.when < 60000) continue
      try {
        await recover(item)
      } catch (e) {
        if (!(e instanceof ServiceFailure && e.status === 409)) break
      }
    }
  } finally {
    reconciling = false
  }
}
let restoring: Promise<void> | undefined
export function restoreCloud() {
  if (restoring) return restoring
  if (!accountId || expired.value || connection.value || !navigator.onLine) return
  try {
    if (localStorage.getItem('papers.translation-mode') === 'self') return
  } catch {
    return
  }
  restoring = openCloud(new AbortController().signal)
    .then(() => {})
    .catch(() => {})
    .finally(() => {
      restoring = undefined
    })
  return restoring
}
export async function testProfile(profile: CloudModel, key: string, list: boolean, signal: AbortSignal) {
  if (!connection.value?.cloud) return fail('CLOUD_SIGN_IN')
  const x = await call(list ? 'models' : 'test', {
    method: 'POST',
    body: JSON.stringify({
      profile,
      key,
      version: profiles.value.find((m) => m.id === profile.id)?.version,
    }),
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
  announceChange()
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
  const url = await transferUrl(reservation.url, accountId, { kind: 'upload', id, sha256 }, 'PUT')
  const response = await fetch(url, {
    ...transfer,
    method: 'PUT',
    body: file,
    headers: { 'Content-Type': 'application/pdf' },
    signal: AbortSignal.any([signal, AbortSignal.timeout(600000)]),
  })
  if (!response.ok) throw new ServiceFailure(502, 'UPLOAD_FAILED')
  if (connection.value !== c) return fail('ACCOUNT_CHANGED')
  const item = upload(await call('uploads/' + id, { method: 'POST' }))
  if (item.upload_id !== id) return fail('INTEGRITY_FAILED')
  return rememberUpload(item)
}

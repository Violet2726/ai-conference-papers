import { $, announce, fmt, openDialog } from "./ui.js";
import { cleanLatex, escapeHTML, safeHref } from "../paper-format.js";

class ApiError extends Error {
  constructor(code, message, status, usage = null) {
    super(message);
    this.code = code;
    this.status = status;
    this.usage = usage;
  }
}

class NetworkFailure extends Error {}

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
function serviceOrigin(value) {
  let url;
  try { url = new URL(value.trim()); }
  catch { throw new Error("请输入有效的 Services 地址。"); }
  if (url.username || url.password || url.search || url.hash || !["", "/"].includes(url.pathname)) {
    throw new Error("Services 地址只能填写站点根地址，不能在 URL 中放凭据或路径。");
  }
  if (url.protocol === "https:") return url.origin;
  if (url.protocol === "http:" && ["localhost", "127.0.0.1"].includes(url.hostname) && url.port === "8000") {
    return url.origin;
  }
  throw new Error("远程 Services 必须使用 HTTPS；HTTP 只允许本机 localhost:8000。");
}

async function requestJSON(base, path, {
  token = "", method = "GET", body, headers = {}, raw = false, timeout = 20000, signal,
} = {}) {
  const controller = new AbortController();
  const timer = timeout == null ? null : setTimeout(() => controller.abort(), timeout);
  const abort = () => controller.abort();
  if (signal?.aborted) abort();
  else signal?.addEventListener("abort", abort, { once: true });
  const requestHeaders = { ...headers };
  if (token) requestHeaders.Authorization = `Bearer ${token}`;
  if (body !== undefined && !raw && !requestHeaders["Content-Type"]) {
    requestHeaders["Content-Type"] = "application/json";
  }
  try {
    const response = await fetch(base + path, {
      method,
      headers: requestHeaders,
      body: body === undefined ? undefined : raw ? body : JSON.stringify(body),
      signal: controller.signal,
      cache: "no-store",
    });
    if (response.status === 204) {
      if (!response.ok) throw new ApiError("HTTP_" + response.status, "请求未能完成。", response.status);
      return null;
    }
    const contentType = response.headers.get("content-type") || "";
    const value = contentType.includes("application/json") ? await response.json() : null;
    if (!response.ok) {
      throw new ApiError(
        value?.error?.code || `HTTP_${response.status}`,
        value?.error?.message || "服务未能完成请求。",
        response.status,
        value?.usage,
      );
    }
    return value;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (error.name === "AbortError") {
      throw new NetworkFailure(signal?.aborted ? "Services 连接已断开。" : "连接超时。请检查服务状态后重试。");
    }
    throw new NetworkFailure("浏览器无法连接服务。请检查 HTTPS、CORS、本地网络权限和服务地址。");
  } finally {
    if (timer !== null) clearTimeout(timer);
    signal?.removeEventListener("abort", abort);
  }
}

function status(element, message, kind = "") {
  element.textContent = message;
  if (kind) element.dataset.kind = kind;
  else delete element.dataset.kind;
}
const taskError = (message) => {
  const box = $("#translation-task-error");
  box.textContent = message || "";
  box.hidden = !message;
};

function usageText(usage) {
  if (!usage) return "用量未知。";
  const requests = `${usage.model_requests ?? 0} 次请求`;
  if (usage.status === "unknown") return `${requests}；供应商未返回完整用量。`;
  const prompt = usage.prompt_tokens == null ? "未知" : fmt(usage.prompt_tokens);
  const completion = usage.completion_tokens == null ? "未知" : fmt(usage.completion_tokens);
  let value = `${requests}；输入 ${prompt}、输出 ${completion} tokens`;
  if (usage.status === "partial") value += `；另有 ${usage.unreported_requests ?? 0} 次用量未报告`;
  if (usage.estimated_cost_usd != null) value += `；估算 $${usage.estimated_cost_usd}`;
  return value + "。";
}

function providerSettings(capabilities) {
  const key = $("#provider-key").value;
  const baseURL = $("#provider-url").value.trim();
  const model = $("#provider-model").value.trim();
  if (!key) throw new Error("请输入模型 API Key；本地模型也请填写服务接受的密钥值。");
  if (!baseURL || !model) throw new Error("请填写模型服务地址和模型名称。");
  let parsed;
  try { parsed = new URL(baseURL); }
  catch { throw new Error("模型服务地址无效。"); }
  if (!["http:", "https:"].includes(parsed.protocol) || parsed.username || parsed.password || parsed.search || parsed.hash) {
    throw new Error("模型服务地址必须使用 HTTP 或 HTTPS，且不能在 URL 中放凭据、查询参数或密钥。");
  }
  const number = (selector, label, { optional = false, min = 1, max } = {}) => {
    const text = $(selector).value.trim();
    if (!text && optional) return null;
    const value = Number(text);
    if (!Number.isFinite(value) || value < min || value > max) throw new Error(`${label} 超出允许范围。`);
    return value;
  };
  const provider = {
    protocol: "openai-chat-completions",
    base_url: baseURL,
    api_key: key,
    model,
    timeout_seconds: number("#provider-timeout", "单次请求超时", { min: 5, max: 300 }),
    max_model_requests: number("#provider-max-requests", "单任务请求上限", { min: 1, max: 10000 }),
    max_requests_per_minute: number("#provider-rpm", "每分钟请求数", { min: 1, max: 6000 }),
    max_tokens_per_minute: number("#provider-tpm", "每分钟 Token 上限", { optional: true, min: 128, max: 10000000 }),
    max_parallel_requests: number("#provider-parallel", "并发请求数", { min: 1, max: 16 }),
    max_prompt_tokens: number("#provider-max-prompt", "输入 Token 上限", { min: 128, max: 5000000 }),
    max_completion_tokens: number("#provider-max-completion", "输出 Token 上限", { min: 128, max: 1000000 }),
    max_output_tokens_per_request: number("#provider-max-output", "单次输出 Token 上限", { min: 128, max: 16384 }),
  };
  // Declared protocol capability, never inferred from the model name.
  // Sent only when Services advertises the declaration, since a service
  // without it rejects unknown provider fields.
  if (capabilities?.translations?.reasoning_effort_declaration === true) {
    provider.supports_reasoning_effort = $("#provider-reasoning").checked;
  }
  const inputPrice = number("#provider-input-price", "输入 Token 价格", { optional: true, min: 0, max: 100000 });
  const outputPrice = number("#provider-output-price", "输出 Token 价格", { optional: true, min: 0, max: 100000 });
  const maxCost = number("#provider-max-cost", "最高估算费用", { optional: true, min: 0.000001, max: 10000 });
  if (inputPrice != null) provider.input_usd_per_million_tokens = inputPrice;
  if (outputPrice != null) provider.output_usd_per_million_tokens = outputPrice;
  if (maxCost != null) {
    if (inputPrice == null || outputPrice == null) throw new Error("设置最高费用前，请同时填写输入和输出 Token 价格。");
    provider.max_cost_usd = maxCost;
  }
  return provider;
}

const isLiveTask = (task) => ["queued", "running"].includes(task?.status);

function taskLabel(value) {
  return ({
    queued: "排队中",
    running: "处理中",
    succeeded: "已完成，需人工审阅",
    failed: "失败",
    cancelled: "已取消",
    expired: "已过期",
  })[value] || "状态未知";
}

// Services reports BabelDOC's English stage names verbatim. Present the
// stage in the interface language; an unrecognized stage is still just
// "processing" — the raw engine string is not user information.
function stageLabel(value) {
  if (!value) return "";
  return ({
    "Starting": "正在启动",
    "Inspecting PDF": "正在检查 PDF",
    "Processing": "处理中",
    "Parse PDF and Create Intermediate Representation": "正在解析 PDF",
    "DetectScannedFile": "正在检测扫描页",
    "Parse Page Layout": "正在分析页面版式",
    "Parse Paragraphs": "正在解析段落",
    "Parse Formulas and Styles": "正在解析公式与样式",
    "Automatic Term Extraction": "正在提取术语",
    "Translate Paragraphs": "正在翻译段落",
    "Typesetting": "正在排版",
    "Add Fonts": "正在嵌入字体",
    "Subset font": "正在处理字体",
    "Generate drawing instructions": "正在生成页面",
    "Save PDF": "正在保存 PDF",
    "Completed": "全部页面已完成",
  })[value] || "处理中";
}

// Services error messages are English; the code is the stable diagnostic.
// Show a Chinese explanation with the code kept for reporting, and fall
// back to the service's own message for codes this client does not know.
const SERVICE_ERROR_TEXT = {
  PAPER_SNAPSHOT_MISMATCH: "论文数据版本不一致。更新 Services 的 data-version.json，或改用上传的 PDF。",
  INVALID_PDF: "该文件不是可读取、未加密的 PDF。",
  PDF_PAGE_LIMIT_EXCEEDED: "PDF 页数超过服务配置的上限。",
  UPLOAD_QUOTA_EXCEEDED: "上传存储配额已满。删除旧任务文件，或等待已上传文件过期后再试。",
  ARTIFACT_STORAGE_LIMIT: "产物存储配额已满。删除旧任务文件后再试。",
  INPUT_STORAGE_LIMIT: "输入存储配额已满。删除旧任务文件后再试。",
  TOTAL_STORAGE_LIMIT: "服务存储预算已满。删除旧任务文件后再试。",
  SERVICE_NOT_READY: "翻译服务尚未就绪，暂时不能接受 PDF 任务。",
  OUTPUT_TOO_LARGE: "请求的 PDF 产物超过服务配置的上限。",
  PAGE_RANGE_OUT_OF_BOUNDS: "所选页码范围超出文档页数。",
  PROVIDER_AUTHENTICATION_FAILED: "模型服务拒绝了 API Key，请检查后重试。",
  PROVIDER_RATE_LIMITED: "模型服务正在限流，请等待后重试。",
  PROVIDER_TIMEOUT: "模型请求超时；服务商可能已处理请求。核对用量后再决定是否重试。",
  PROVIDER_UNREACHABLE: "无法连接模型服务，请检查地址后重试。",
  PROVIDER_REQUEST_REJECTED: "模型服务拒绝了请求或模型参数，请检查模型名称与设置。",
  PROVIDER_ERROR: "模型服务返回了错误。",
  MODEL_BUDGET_EXCEEDED: "已达到配置的模型请求或 Token 预算。",
  MODEL_COST_BUDGET_EXCEEDED: "已达到配置的估算费用预算。",
  MODEL_OUTPUT_INVALID: "模型返回的译文格式无效。",
  MODEL_OUTPUT_TRUNCATED: "模型输出被长度上限截断。",
  MODEL_OUTPUT_TOO_LARGE: "模型译文超过输出上限。",
  MODEL_OUTPUT_INCOMPLETE: "译文不完整，已丢弃。",
  MODEL_LANGUAGE_MISMATCH: "模型没有返回简体中文译文。",
  MODEL_REFUSED: "模型拒绝翻译这段文本。",
  MODEL_CAPABILITY_CHECK_FAILED: "模型未通过翻译能力检查。",
  PROTECTED_CONTENT_MISMATCH: "模型改动了受保护的公式、数值或引用，译文已丢弃。",
  UNSUPPORTED_SCANNED_PDF: "当前配置不支持扫描版或纯图片 PDF。",
  OUTPUT_MISSING: "翻译引擎没有生成全部请求的产物。",
  OUTPUT_INVALID: "翻译引擎生成的 PDF 无效或不完整。",
  OUTPUT_COVERAGE_FAILED: "生成的 PDF 没有覆盖所选页面。",
  OUTPUT_TRANSLATION_MISSING: "生成的 PDF 中没有检测到中文译文。",
  TRANSLATION_OUTPUT_FAILED: "翻译引擎报告了译文或占位符错误，产物已丢弃。",
  TRANSLATION_COVERAGE_FAILED: "有可读段落没有被完整翻译，产物已丢弃。可换模型或缩小页码范围后重试。",
  TRANSLATION_TRACKING_MISSING: "翻译引擎没有返回段落校验记录，产物已丢弃。",
  TRANSLATION_TRACKING_INCOMPLETE: "翻译引擎的段落校验记录不完整，产物已丢弃。",
  TRANSLATION_TRACKING_INVALID: "翻译引擎的段落校验记录无效，产物已丢弃。",
  WORKER_RESOURCE_LIMIT: "文档处理超过内存或临时存储预算。",
  TASK_TIMEOUT: "任务超过配置的最长运行时间，已停止。",
  WORKER_RESTARTED: "服务在任务完成前重启，请重新提交。",
  WORKER_SHUTDOWN: "服务在任务完成前停止，请重新提交。",
  TRANSLATION_FAILED: "该文档未能翻译，产物已丢弃。",
  ENGINE_WORKER_FAILED: "文档处理进程意外退出，产物已丢弃。",
  QUEUE_FULL: "服务队列已满，稍后再试。",
  CLIENT_JOB_LIMIT: "服务队列已满，稍后再试。",
  PAPER_SOURCE_UNAVAILABLE: "无法从论文来源下载 PDF。可稍后重试，或改用上传的 PDF。",
  PAPER_SOURCE_TIMEOUT: "从论文来源下载 PDF 超时。可稍后重试，或改用上传的 PDF。",
  PAPER_SOURCE_TOO_LARGE: "论文来源的 PDF 超过服务配置的大小上限。",
  PAPER_REDIRECT_LIMIT: "论文来源的下载重定向次数过多，无法取得 PDF。",
  PAPER_NOT_FOUND: "所连接的 Services 数据中没有这篇论文。可改用上传的 PDF。",
  PDF_NOT_AVAILABLE: "这篇论文没有可下载的 PDF，请上传已取得的 PDF。",
  PDF_TOO_LARGE: "PDF 超过服务配置的大小上限。",
  PAPER_LIBRARY_DISABLED: "所连接的 Services 未启用论文库下载，请上传 PDF。",
  PAPER_SNAPSHOT_INVALID: "Services 的论文数据快照无效，无法按论文下载。",
  PAPER_SNAPSHOT_CHECKSUM_FAILED: "Services 的论文数据快照校验失败，无法按论文下载。",
  SOURCE_NOT_FOUND: "任务的源文件已不存在，请重新提交。",
  SOURCE_CHECKSUM_MISMATCH: "任务源文件校验不一致，请重新提交。",
  SOURCE_RECOVERY_FAILED: "任务源文件恢复失败，请重新提交。",
  UPLOAD_NOT_FOUND: "已上传的 PDF 不存在或已被淘汰。",
  UPLOAD_EXPIRED: "已上传的 PDF 已过期。",
  UPLOAD_IN_PROGRESS: "同一文件正在上传，请等待完成。",
  UPLOAD_IN_USE: "该上传正被任务使用，暂时不能删除。",
  ARTIFACT_NOT_FOUND: "产物不存在或已过期。",
  ARTIFACT_EXPIRED: "产物已过期，请重新提交翻译。",
  ARTIFACT_NOT_READY: "产物尚未生成完成。",
  TASK_NOT_FOUND: "任务不存在或已被删除。",
  TASK_IN_USE: "任务正在处理中，暂时不能删除。",
  TASK_CANCELLED: "任务已取消。",
  AUTHENTICATION_REQUIRED: "需要 Services 客户端令牌，请重新连接。",
  INVALID_CLIENT_TOKEN: "Services 客户端令牌无效，请检查后重新连接。",
  INVALID_PROVIDER_URL: "模型服务地址无效，请检查后重试。",
  PROVIDER_URL_NOT_ALLOWED: "模型服务地址不被 Services 允许，请检查地址。",
  PROVIDER_URL_UNAVAILABLE: "模型服务地址无法解析或连接，请检查地址。",
  RATE_LIMITED: "请求过于频繁，请稍后再试。",
  IDEMPOTENCY_KEY_REUSED: "同一请求标识已被用于不同请求，请重新提交。",
  UNSUPPORTED_MEDIA_TYPE: "服务不支持这种请求格式。",
  INVALID_REQUEST: "请求内容无效，请检查后重试。",
  INTERNAL_ERROR: "Services 内部错误，请稍后重试。",
};

function serviceErrorText(code, message) {
  const text = SERVICE_ERROR_TEXT[code];
  if (text) return `${text}（${code}）`;
  return message ? `${code}：${message}` : code;
}

export function createTranslation({ store } = {}) {
  const dialog = $("#translation-dialog");
  const context = $("#translation-paper-context");
  const servicesStatus = $("#services-status");
  const connectButton = $("#services-connect");
  const disconnectButton = $("#services-disconnect");
  const servicesDetails = $("#services-connection-details");
  const servicesSummary = $("#services-connection-summary");
  const workbench = $("#translation-workbench");
  const taskList = $("#translation-tasks");
  const taskSection = $("#translation-tasks-section");
  const historyMoreButton = $("#translation-history-more");
  let activePaper = null;
  // The source the user came for: opening from a paper with a PDF means the
  // paper source, even though it stays disabled until a service with the
  // same data version connects. Remember the intent so connecting applies
  // it instead of leaving the upload source selected.
  let paperSourceWanted = false;
  let readerPaper = null;
  let serviceBase = "";
  let serviceToken = "";
  let serviceClientId = "";
  let capabilities = null;
  let frontendVersion = null;
  let connected = false;
  let connectionGeneration = 0;
  let connectionController = null;
  // The retained-upload cache: one upload the server keeps for reuse
  // (preview, then full task). Identity is the file's content hash, and
  // expiry is tracked so a stale entry is re-uploaded instead of being
  // resubmitted into a dead upload_id.
  let uploadId = "";
  let uploadFingerprint = "";
  let uploadExpiresAt = 0;
  let uploadName = "";
  let uploadRequestFingerprint = "";
  let uploadIdempotencyKey = "";
  const fileFingerprints = new WeakMap();

  async function fileFingerprint(file) {
    let pending = fileFingerprints.get(file);
    if (!pending) {
      pending = (async () => {
        try {
          const digest = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
          return `sha256:${[...new Uint8Array(digest)]
            .map((byte) => byte.toString(16).padStart(2, "0")).join("")}`;
        } catch {
          return `meta:${file.name}\0${file.size}\0${file.lastModified}`;
        }
      })();
      fileFingerprints.set(file, pending);
    }
    return pending;
  }

  function cachedUploadUsable(fingerprint) {
    return Boolean(uploadId) && uploadFingerprint === fingerprint
      && uploadExpiresAt > Date.now() + 30000;
  }

  function invalidateUploadCache() {
    uploadId = uploadFingerprint = uploadName = "";
    uploadExpiresAt = 0;
    uploadRequestFingerprint = uploadIdempotencyKey = "";
    $("#translation-upload-state").textContent = "";
    $("#translation-upload-delete").hidden = true;
  }
  let pendingSubmission = null;
  let submissionInFlight = false;

  // An unconfirmed submission is a paid-task identity, not tab state:
  // if the tab closes, reloads, or a second tab opens while the result
  // is unknown, minting a fresh idempotency key would create (and pay
  // for) a duplicate task. The submission is therefore persisted before
  // any network call and adopted by whichever tab connects next; the
  // server's idempotency contract makes retrying the same key safe.
  // The provider API key and the File itself never persist: the key is
  // re-entered on retry, and an upload source retries from its retained
  // upload_id or a fingerprint-checked reselection of the same file.
  function pendingNeedsFile(value) {
    return Boolean(value) && value.sourceType === "upload" && !value.file && !value.uploadId;
  }

  function syncPendingUI() {
    $("#translation-submit").textContent = pendingSubmission
      ? "重试同一任务提交"
      : $("#translation-page-range").checked ? "试译所选页" : "开始全文翻译";
    $("#translation-pending-abandon").hidden = !pendingSubmission;
    $("#translation-file").disabled = !pdfAvailable()
      || !$("#translation-source-upload").checked
      || (Boolean(pendingSubmission) && !pendingNeedsFile(pendingSubmission));
  }

  function readStoredPending() {
    const raw = store?.get(store.keys.translationPending);
    if (!raw) return null;
    try {
      const value = JSON.parse(raw);
      const text = (field) => typeof field === "string" ? field : "";
      if (value?.version !== 1 || !text(value.idempotency_key) ||
          !["paper", "upload"].includes(value.sourceType) ||
          !text(value.serviceBase) || !text(value.serviceClientId) ||
          !value.provider || typeof value.provider !== "object" ||
          !Array.isArray(value.outputs) || !value.outputs.length) return null;
      const provider = { ...value.provider };
      delete provider.api_key;
      return {
        idempotency_key: value.idempotency_key,
        sourceType: value.sourceType,
        paper: value.paper && typeof value.paper.id === "string" ? value.paper : null,
        serviceBase: value.serviceBase,
        serviceClientId: value.serviceClientId,
        uploadId: text(value.uploadId),
        uploadRequestFingerprint: text(value.uploadRequestFingerprint),
        uploadIdempotencyKey: text(value.uploadIdempotencyKey),
        fileName: text(value.fileName),
        outputs: value.outputs.filter((output) => ["bilingual", "monolingual"].includes(output)),
        startPage: Number.isInteger(value.startPage) ? value.startPage : null,
        endPage: Number.isInteger(value.endPage) ? value.endPage : null,
        provider,
        created_at: text(value.created_at),
      };
    } catch {
      return null;
    }
  }

  // Returns { persisted } or { conflict } with the other tab's record.
  // The claim is atomic: the existing record is re-read inside the
  // cross-tab lock, so two tabs submitting at once cannot each persist
  // (and then pay for) their own identity — the second adopts the
  // first. A failed write (quota, private mode) is reported, never
  // silently proceeded past: without the persisted identity a reload
  // would mint a duplicate paid task.
  async function persistPendingSubmission() {
    if (!store || !pendingSubmission) return { persisted: false };
    const value = pendingSubmission;
    const provider = { ...value.provider };
    delete provider.api_key;
    const record = {
      version: 1,
      idempotency_key: value.idempotency_key,
      sourceType: value.sourceType,
      paper: value.paper ? {
        id: value.paper.id,
        title: value.paper.title || "",
        venue: value.paper.venue || "",
        year: value.paper.year ?? null,
        pdf_url: value.paper.pdf_url || "",
      } : null,
      serviceBase: value.serviceBase,
      serviceClientId: value.serviceClientId,
      uploadId: value.uploadId || "",
      uploadRequestFingerprint: value.uploadRequestFingerprint || "",
      uploadIdempotencyKey: value.uploadIdempotencyKey || "",
      fileName: value.file?.name || value.fileName || "",
      outputs: value.outputs,
      startPage: value.startPage,
      endPage: value.endPage,
      provider,
      created_at: value.created_at || new Date().toISOString(),
    };
    return store.lock(store.keys.translationPending, () => {
      if (!store.isTemporary(store.keys.translationPending)) {
        store.forget(store.keys.translationPending);
      }
      const existing = readStoredPending();
      if (existing && existing.idempotency_key !== value.idempotency_key) {
        return { persisted: false, conflict: existing };
      }
      return { persisted: store.set(store.keys.translationPending, JSON.stringify(record)) };
    });
  }

  // Clear only our own record: another tab may already have replaced it
  // with its own unconfirmed submission.
  async function clearStoredPending(idempotencyKey) {
    if (!store) return;
    await store.lock(store.keys.translationPending, () => {
      if (!store.isTemporary(store.keys.translationPending)) {
        store.forget(store.keys.translationPending);
      }
      if (readStoredPending()?.idempotency_key === idempotencyKey) {
        store.set(store.keys.translationPending, "");
      }
    });
  }

  function adoptStoredPending(record) {
    pendingSubmission = {
      ...record,
      file: null,
      needsProviderKey: true,
      provider: { ...record.provider, api_key: "" },
    };
    // The form must show the source the retry will actually use,
    // especially when the same file has to be reselected.
    paperSourceWanted = record.sourceType === "paper";
    $("#translation-source-paper").checked = paperSourceWanted;
    $("#translation-source-upload").checked = !paperSourceWanted;
    syncPendingUI();
    return pendingSubmission;
  }

  function pendingDescription(value) {
    const source = value.sourceType === "paper"
      ? `论文「${cleanLatex(value.paper?.title || value.paper?.id || "")}」`
      : `上传文件「${value.fileName || "PDF"}」`;
    const range = value.startPage != null ? `第 ${value.startPage}–${value.endPage} 页` : "全文";
    return `${source}（${range}）`;
  }

  const tasks = new Map();
  const polling = new Set();
  const pendingSummaryTranslations = new Map();
  const summaryMemory = new Map();
  let taskReferenceScope = "";
  let taskReferences = [];
  let recentTasksInFlight = null;
  let lastRecentTasksAt = 0;
  // Keyset cursor into the service's task history: the (created_at, id)
  // of the oldest server page item fetched so far. Refreshing the first
  // page never moves it, so paging deeper survives progress refreshes;
  // it resets only on disconnect.
  let historyCursor = null;
  let historyExhausted = false;
  let historyLoading = false;
  const HISTORY_PAGE_SIZE = 20;

  async function getFrontendVersion() {
    if (frontendVersion) return frontendVersion;
    const response = await fetch("data-version.json", { cache: "no-store" });
    if (!response.ok) throw new Error("无法读取当前论文数据版本。");
    frontendVersion = await response.json();
    return frontendVersion;
  }

  function connectionSnapshot() {
    if (!connected || !connectionController || connectionController.signal.aborted) return null;
    return {
      base: serviceBase,
      token: serviceToken,
      clientId: serviceClientId,
      capabilities,
      generation: connectionGeneration,
      controller: connectionController,
    };
  }

  function isCurrentConnection(connection) {
    return Boolean(
      connection && connected && connection.generation === connectionGeneration &&
      connection.controller === connectionController && !connection.controller.signal.aborted,
    );
  }

  function requestService(connection, path, options = {}) {
    return requestJSON(connection.base, path, {
      ...options,
      token: connection.token,
      signal: connection.controller.signal,
    });
  }

  async function digest(value) {
    const bytes = new TextEncoder().encode(value);
    const hash = await crypto.subtle.digest("SHA-256", bytes);
    return [...new Uint8Array(hash)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
  }

  // Separate title/abstract fingerprints; combined verifies pre-split.
  async function summaryFingerprints(paper) {
    const [title, abstract, legacy] = await Promise.all([
      digest(JSON.stringify([paper.id, "title", paper.title || ""])),
      digest(JSON.stringify([paper.id, "abstract", paper.abstract || ""])),
      digest(JSON.stringify([paper.id, paper.title || "", paper.abstract || ""])),
    ]);
    return { title, abstract, legacy };
  }

  // Every result and reading-list card asks whether its paper has a cached
  // translation, so the parsed cache is memoized on the stored string:
  // one parse per cache write, not one per card.
  let summaryCacheMemo = { raw: undefined, value: null };
  function readSummaryCache() {
    const raw = store?.get(store.keys.translationSummaries);
    if (summaryCacheMemo.raw === raw) return summaryCacheMemo.value;
    let value;
    if (!raw) value = { version: 2, items: [] };
    else {
      try {
        const parsed = JSON.parse(raw);
        const hex = (v) => typeof v === "string" && /^[0-9a-f]{64}$/i.test(v);
        value = ![1, 2].includes(parsed?.version) || !Array.isArray(parsed.items) ? null : {
          version: 2,
          items: parsed.items.filter((item) => item && typeof item.paper_id === "string" &&
            typeof item.title === "string" && typeof item.abstract === "string" &&
            typeof item.created_at === "string" &&
            (hex(item.source_digest) ||
              (hex(item.title_digest) && hex(item.abstract_digest) &&
                typeof item.source_title === "string"))),
        };
      } catch {
        value = null;
      }
    }
    summaryCacheMemo = { raw, value };
    return value;
  }

  // Which fields still match the paper as loaded now (pre-split: whole).
  function summaryValidity(entry, fingerprints) {
    if (entry.source_digest) {
      const valid = entry.source_digest === fingerprints.legacy;
      return { title: valid, abstract: valid, legacy: true };
    }
    return {
      title: entry.title_digest === fingerprints.title,
      abstract: entry.abstract_digest === fingerprints.abstract,
      legacy: false,
    };
  }

  // Locked whole-cache mutation for stale pruning and legacy upgrade;
  // mutate returns the new items, or null to leave storage untouched.
  async function mutateSummaryCache(mutate) {
    if (!store) return false;
    return store.lock(store.keys.translationSummaries, () => {
      if (!store.isTemporary(store.keys.translationSummaries)) {
        store.forget(store.keys.translationSummaries);
      }
      const cache = readSummaryCache();
      if (!cache) return false;
      const items = mutate(cache.items);
      if (!items) return false;
      return store.set(store.keys.translationSummaries,
        JSON.stringify({ version: 2, items }));
    });
  }

  async function getSummaryTranslation(paper) {
    if (!paper?.id || !paper.title) return null;
    let fingerprints;
    try { fingerprints = await summaryFingerprints(paper); }
    catch { return null; }
    let entry = summaryMemory.get(paper.id);
    if (!entry) {
      const cache = readSummaryCache();
      if (!cache) return null;
      entry = cache.items.find((item) => item.paper_id === paper.id);
      if (!entry) return null;
      summaryMemory.set(paper.id, entry);
    }
    const valid = summaryValidity(entry, fingerprints);
    if (!valid.title && !valid.abstract) {
      // Fully stale: prune (已译 count, labels, bound) + session marker.
      const marker = { paper_id: paper.id, title: "", abstract: "", stale: "both" };
      summaryMemory.set(paper.id, marker);
      sessionOnlyKeys.delete(paper.id);
      const pruned = await mutateSummaryCache((items) => {
        const current = items.find((item) => item.paper_id === paper.id);
        const now = current && summaryValidity(current, fingerprints);
        return now && !now.title && !now.abstract
          ? items.filter((item) => item.paper_id !== paper.id) : null;
      });
      if (pruned) {
        document.dispatchEvent(new CustomEvent("acp:summary-translations-synced"));
      }
      return marker;
    }
    if (valid.legacy) {
      // Verified pre-split entry: upgrade it so a later one-field
      // correction keeps the other field's translation.
      const upgraded = {
        ...entry,
        title_digest: fingerprints.title,
        abstract_digest: fingerprints.abstract,
        source_title: paper.title,
      };
      delete upgraded.source_digest;
      summaryMemory.set(paper.id, upgraded);
      const persisted = await mutateSummaryCache((items) => {
        const current = items.find((item) => item.paper_id === paper.id);
        if (!current?.source_digest || current.source_digest !== fingerprints.legacy) return null;
        return items.map((item) => item.paper_id === paper.id ? upgraded : item);
      });
      if (persisted) {
        document.dispatchEvent(new CustomEvent("acp:summary-translations-synced"));
      }
      entry = upgraded;
    }
    return {
      ...entry,
      title: valid.title ? entry.title : "",
      abstract: valid.abstract ? entry.abstract : "",
      stale: valid.title && valid.abstract ? null : valid.title ? "abstract" : "title",
    };
  }

  // Cached translations are paid-for reading content, bounded like the
  // reading list they annotate (500 papers): the old cap of 80 silently
  // evicted the oldest translation once a researcher translated an 81st
  // paper, and the paper quietly lost its 已译 state until re-translated
  // at full cost. Eviction past the bound is announced, never silent —
  // the same rule personal notes follow.
  const SUMMARY_TRANSLATION_LIMIT = 500;
  // Entries that could not be persisted live only in this tab's memory;
  // a remote cache change must not drop them, and a persisted entry
  // must not survive a remote clear in this tab's memory either.
  const sessionOnlyKeys = new Set();
  async function saveSummaryTranslation(paper, fingerprints, result) {
    const entry = {
      paper_id: paper.id,
      title_digest: fingerprints.title,
      abstract_digest: fingerprints.abstract,
      source_title: paper.title,
      title: String(result.title || ""),
      abstract: String(result.abstract || ""),
      usage: result.usage || null,
      quality_checks: Array.isArray(result.quality_checks) ? result.quality_checks : [],
      review_note: `自动完整性检查${result.quality_checks?.length ? "已通过" : "结果已返回"}；语义忠实度需对照原文审阅。${usageText(result.usage)}`,
      created_at: new Date().toISOString(),
    };
    summaryMemory.set(paper.id, entry);
    if (!store) {
      sessionOnlyKeys.add(paper.id);
      return { ...entry, persisted: false, evicted: 0 };
    }
    // Serialize the whole-cache read-modify-write across tabs and
    // re-read inside the lock: two tabs translating different papers
    // at once must not drop each other's paid-for entry.
    return store.lock(store.keys.translationSummaries, () => {
      if (!store.isTemporary(store.keys.translationSummaries)) {
        store.forget(store.keys.translationSummaries);
      }
      const cache = readSummaryCache();
      if (!cache) {
        sessionOnlyKeys.add(paper.id);
        return { ...entry, persisted: false, evicted: 0 };
      }
      cache.items = cache.items.filter((item) => item.paper_id !== paper.id);
      cache.items.unshift(entry);
      const evicted = cache.items.splice(SUMMARY_TRANSLATION_LIMIT);
      // An evicted translation must leave the in-memory copy too, or this
      // session keeps painting 已译 for a paper the next session has lost.
      for (const item of evicted) {
        summaryMemory.delete(item.paper_id);
        sessionOnlyKeys.delete(item.paper_id);
      }
      const persisted = store.set(store.keys.translationSummaries,
        JSON.stringify({ version: 2, items: cache.items }));
      if (persisted) sessionOnlyKeys.delete(paper.id);
      else sessionOnlyKeys.add(paper.id);
      return { ...entry, persisted, evicted: persisted ? evicted.length : 0 };
    });
  }

  // Display-only snapshot (labels, 已译 count); sourceTitle lets
  // callers refuse labels whose source title was corrected.
  function summaryTranslations() {
    const byId = new Map();
    for (const item of [...(readSummaryCache()?.items || []), ...summaryMemory.values()]) {
      if (item.title) {
        byId.set(item.paper_id, {
          id: item.paper_id, title: item.title,
          sourceTitle: typeof item.source_title === "string" ? item.source_title : null,
        });
      }
    }
    return [...byId.values()];
  }

  function summaryCacheCount() {
    const inMemory = [...summaryMemory.values()]
      .filter((entry) => entry.title || entry.abstract).length;
    return Math.max(readSummaryCache()?.items.length || 0, inMemory);
  }

  async function clearSummaryTranslations() {
    summaryMemory.clear();
    sessionOnlyKeys.clear();
    if (!store) return false;
    return store.lock(store.keys.translationSummaries, () =>
      store.set(store.keys.translationSummaries, JSON.stringify({ version: 2, items: [] })));
  }

  // Another tab translated, evicted or cleared summary translations:
  // drop this tab's persisted-backed memory copies (session-only
  // entries stay) and let surfaces repaint from the fresh cache, so a
  // cleared translation does not keep painting 已译 here and a new one
  // is not paid for twice.
  window.addEventListener("storage", (event) => {
    if (!store) return;
    if (event.key === store.keys.translationPending) {
      // Another tab created, confirmed, or abandoned an unconfirmed
      // submission. Adopt a foreign record instead of minting a second
      // key here; drop ours when the other tab resolved it. A submission
      // in flight in this tab owns its outcome and is left alone.
      if (store.isTemporary(event.key) || submissionInFlight) return;
      store.forget(store.keys.translationPending);
      const record = readStoredPending();
      if (!record) {
        if (pendingSubmission) {
          pendingSubmission = null;
          syncPendingUI();
          status($("#translation-submit-status"),
            "另一标签页已确认或放弃该未确认提交；如任务已创建，可在最近任务中查看。");
        }
      } else if (record.idempotency_key !== pendingSubmission?.idempotency_key) {
        adoptStoredPending(record);
        status($("#translation-submit-status"),
          `另一标签页有一项未确认提交：${pendingDescription(record)}。重试将沿用同一请求标识，不会重复创建任务。`,
          "error");
      }
      return;
    }
    if (event.key !== store.keys.translationSummaries && event.key !== null) return;
    if (event.key && store.isTemporary(event.key)) return;
    store.forget(store.keys.translationSummaries);
    for (const key of [...summaryMemory.keys()]) {
      if (!sessionOnlyKeys.has(key)) summaryMemory.delete(key);
    }
    document.dispatchEvent(new CustomEvent("acp:summary-translations-synced"));
  });

  function readTaskReferenceStore() {
    const raw = store?.get(store.keys.translationTaskRefs);
    if (!raw) return { version: 1, clients: {} };
    try {
      const value = JSON.parse(raw);
      if (value?.version !== 1 || !value.clients || typeof value.clients !== "object" || Array.isArray(value.clients)) return null;
      const clients = {};
      for (const [scope, refs] of Object.entries(value.clients)) {
        if (!Array.isArray(refs)) continue;
        clients[scope] = refs.filter((ref) => ref && typeof ref.id === "string" &&
          typeof ref.paper_id === "string" && typeof ref.created_at === "string");
      }
      return { version: 1, clients };
    } catch {
      return null;
    }
  }

  async function scopeForConnection(connection) {
    return digest(JSON.stringify([connection.base, connection.clientId]));
  }

  function taskReaderPaperId(task) {
    return task?.source?.type === "paper"
      ? task.source.paper_id
      : task?._reader_context_paper_id || taskReferences.find((ref) => ref.id === task?.id)?.paper_id || "";
  }

  function taskBelongsToPaper(task, paper) {
    if (!paper?.id || taskReaderPaperId(task) !== paper.id) return false;
    const source = task.source || {};
    if (source.type === "paper") {
      if (source.manifest_sha256 && frontendVersion?.manifest_sha256 &&
          source.manifest_sha256 !== frontendVersion.manifest_sha256) return false;
      if (source.title && cleanLatex(source.title) !== cleanLatex(paper.title)) return false;
      if (source.venue && source.venue !== paper.venue) return false;
      if (source.year && Number(source.year) !== Number(paper.year)) return false;
      return true;
    }
    const reference = taskReferences.find((item) => item.id === task.id);
    return !reference?.paper_title || cleanLatex(reference.paper_title) === cleanLatex(paper.title);
  }

  function applyTaskReference(task) {
    if (task?.source?.type !== "paper") {
      const ref = taskReferences.find((item) => item.id === task?.id);
      if (ref) {
        task._reader_context_paper_id = ref.paper_id;
        task._reader_context_title = ref.paper_title || "";
      }
    }
    return task;
  }

  async function saveTaskReference(task, connection, paperContext = null) {
    const paperId = task?.source?.type === "paper"
      ? task.source.paper_id
      : paperContext?.id || task?._reader_context_paper_id || "";
    // Independent upload tasks have no paper context; they still get a
    // reference (paper_id "") so they stay recoverable after they fall
    // out of the service's recent-tasks window.
    if (!task?.id || !store) return;
    const scope = await scopeForConnection(connection);
    const sourceType = task.source?.type || "upload";
    const reference = {
      id: task.id,
      paper_id: paperId,
      paper_title: sourceType === "paper"
        ? String(task.source?.title || "")
        : String(paperContext?.title || task._reader_context_title || ""),
      source_type: sourceType,
      created_at: task.created_at || new Date().toISOString(),
    };
    // Same whole-value store as the summary cache: serialize across
    // tabs and re-read inside the lock so concurrent task submissions
    // in two tabs keep both references.
    await store.lock(store.keys.translationTaskRefs, () => {
      if (!store.isTemporary(store.keys.translationTaskRefs)) {
        store.forget(store.keys.translationTaskRefs);
      }
      const value = readTaskReferenceStore();
      if (!value) return;
      const references = value.clients[scope] || [];
      value.clients[scope] = [reference, ...references.filter((item) => item.id !== task.id)].slice(0, 100);
      if (taskReferenceScope === scope) taskReferences = value.clients[scope];
      store.set(store.keys.translationTaskRefs, JSON.stringify(value));
    });
  }

  async function forgetTaskReference(id, connection = connectionSnapshot()) {
    if (!connection || !store) return;
    const scope = await scopeForConnection(connection);
    await store.lock(store.keys.translationTaskRefs, () => {
      if (!store.isTemporary(store.keys.translationTaskRefs)) {
        store.forget(store.keys.translationTaskRefs);
      }
      const value = readTaskReferenceStore();
      if (!value?.clients[scope]) return;
      value.clients[scope] = value.clients[scope].filter((ref) => ref.id !== id);
      if (taskReferenceScope === scope) taskReferences = value.clients[scope];
      store.set(store.keys.translationTaskRefs, JSON.stringify(value));
    });
  }

  function renderReaderTasks(paper = readerPaper) {
    if (!paper?.id) return;
    const html = [...tasks.values()]
      .filter((task) => taskBelongsToPaper(task, paper))
      .sort((a, b) => String(b.updated_at || b.created_at).localeCompare(String(a.updated_at || a.created_at)))
      .map(renderTask)
      .join("");
    document.dispatchEvent(new CustomEvent("acp:translation-tasks-updated", {
      detail: { paperId: paper.id, html },
    }));
  }

  function applySourceSelection() {
    const paper = $("#translation-source-paper");
    paper.checked = paperSourceWanted && !paper.disabled;
    $("#translation-source-upload").checked = !paper.checked;
    syncPendingUI();
  }

  function paperSourceMessage() {
    const radio = $("#translation-source-paper");
    const message = $("#translation-paper-source");
    if (!activePaper) {
      radio.disabled = true;
      message.textContent = "请先在论文阅读器中打开一篇论文，或选择上传 PDF。";
      applySourceSelection();
      return;
    }
    const hasPdf = Boolean(activePaper.pdf_url);
    const currentDigest = frontendVersion?.manifest_sha256;
    const serviceDigest = capabilities?.source_options?.manifest_sha256;
    const sameData = Boolean(currentDigest && currentDigest === serviceDigest);
    radio.disabled = !hasPdf || !sameData || !pdfAvailable();
    if (!pdfAvailable()) message.textContent = "PDF 翻译当前不可用；标题与摘要翻译可在论文阅读页使用。";
    else if (!hasPdf) message.textContent = "此论文没有可用的 PDF 下载地址，请上传已取得的 PDF。";
    else if (!connected) message.textContent = "连接 Services 后将下载当前论文的 PDF 原文。";
    else if (!sameData) message.textContent = "前端与 Services 的论文数据版本不同。可上传 PDF 继续，或先更新 Services 数据 pin。";
    else message.textContent = "将下载当前论文的 PDF 原文。";
    applySourceSelection();
  }

  // Capabilities are granular: a service whose PDF engine is down still
  // translates titles and abstracts (translations.title_abstract), and
  // says so. Connection and the PDF section follow that split instead of
  // treating overall readiness as all-or-nothing.
  function pdfAvailable() {
    return !connected || capabilities?.translations?.full_pdf === true;
  }

  function applyPdfAvailability() {
    const available = pdfAvailable();
    $("#translation-pdf-unavailable").hidden = available;
    $("#translation-submit").disabled = !available;
    $("#translation-source-upload").disabled = !available;
    if (!available) {
      $("#translation-source-paper").disabled = true;
      $("#translation-file").disabled = true;
    }
  }

  function open(paper, origin) {
    const nextPaper = paper || null;
    if (pendingSubmission && pendingSubmission.paper?.id !== nextPaper?.id) {
      taskError("上一项任务的提交结果尚未确认。先连接原 Services 查看最近任务，或在原论文中重试同一请求。");
      openDialog(dialog, origin || document.activeElement);
      return;
    }
    activePaper = nextPaper;
    paperSourceWanted = Boolean(activePaper?.pdf_url);
    context.textContent = activePaper
      ? [cleanLatex(activePaper.title), activePaper.venue, activePaper.year].filter(Boolean).join(" · ")
      : "上传 PDF 或从当前论文开始";
    $("#translation-source-upload").disabled = false;
    paperSourceMessage();
    applyPdfAvailability();
    taskError("");
    $("#translation-page-fields").hidden = !$("#translation-page-range").checked;
    openDialog(dialog, origin || document.activeElement);
    if (connected) refreshRecentTasks();
    else if (servicesDetails.open && matchMedia("(pointer: fine)").matches) {
      const urlField = $("#services-url");
      (urlField.value.trim() ? $("#services-token") : urlField).focus({ preventScroll: true });
    }
  }

  function artifactFilename(task, kind) {
    const source = task.source || {};
    const title = cleanLatex(source.title || String(source.file_name || "uploaded-paper").replace(/\.pdf$/i, ""));
    const scope = task.requested_page_range
      ? `pp-${task.requested_page_range.start}-${task.requested_page_range.end}`
      : "full";
    const prefix = [source.venue, source.year, title]
      .filter(Boolean)
      .join("_")
      .normalize("NFKC")
      .replace(/[<>:"/\\|?*\u0000-\u001f]/g, "-")
      .replace(/\s+/g, "_")
      .replace(/_+/g, "_")
      .replace(/[. ]+$/g, "")
      .slice(0, 112) || "translated-paper";
    return `${prefix}_${scope}_${String(task.id || "").slice(0, 8)}_${kind}.pdf`;
  }

  function renderTask(task) {
    const percent = Math.max(0, Math.min(100, Number(task.progress?.percent || 0)));
    const source = task.source || {};
    const sourceName = cleanLatex(source.title || String(source.file_name || "上传的 PDF").replace(/\.pdf$/i, ""));
    const range = task.requested_page_range
      ? `第 ${task.requested_page_range.start}–${task.requested_page_range.end} 页`
      : "全文";
    const updated = task.updated_at ? new Date(task.updated_at).toLocaleString() : "";
    const expires = task.expires_at ? new Date(task.expires_at).toLocaleString() : "";
    const venueYear = [source.venue, source.year].filter(Boolean).join(" · ");
    const sourceType = source.type === "paper" ? "论文库 PDF" : "上传 PDF";
    const readerContext = source.type !== "paper" && task._reader_context_title
      ? ` · 阅读上下文「${escapeHTML(task._reader_context_title)}」`
      : "";
    const sourceHref = safeHref(source.landing_page || "");
    const sourceLink = sourceHref
      ? `<a href="${escapeHTML(sourceHref)}" target="_blank" rel="noopener noreferrer">原论文来源</a>`
      : "";
    const error = task.error
      ? `<p class="notice error">${escapeHTML(serviceErrorText(task.error.code, task.error.message))}</p>`
      : task._reconnect_needed && isLiveTask(task)
        ? `<p class="notice error">连接中断，进度可能过期；任务仍在服务端运行。</p>` : "";
    const completedPages = task.progress?.page_count;
    const progressStage = task.status === "succeeded" && completedPages
      ? "全部页面已完成"
      : stageLabel(task.progress?.stage);
    // The engine reports no page until it reaches one; "第 0 / N 页" would
    // claim a position that does not exist, so show the percent instead.
    const currentPage = task.status === "succeeded" ? completedPages : task.progress?.page;
    const progress = [progressStage, completedPages && currentPage >= 1
      ? `第 ${currentPage} / ${completedPages} 页`
      : `${percent.toFixed(0)}%`].filter(Boolean).join(" · ");
    const usage = usageText(task.usage);
    const actions = [];
    if (isLiveTask(task)) {
      actions.push(`<button class="btn" type="button" data-task-cancel="${escapeHTML(task.id)}">取消</button>`);
      actions.push(`<button class="btn" type="button" data-task-refresh="${escapeHTML(task.id)}">刷新进度</button>`);
    }
    if (task.status === "succeeded") {
      // Download actions follow per-kind availability, not the requested
      // outputs: a lost output file must not offer a dead download, and
      // the surviving PDF stays downloadable. Older Services without
      // available_outputs fall back to the requested outputs.
      const available = Array.isArray(task.available_outputs) ? task.available_outputs : (task.outputs || []);
      for (const output of available) {
        actions.push(`<button class="btn" type="button" data-task-download="${escapeHTML(task.id)}" data-kind="${escapeHTML(output)}">下载${output === "bilingual" ? "双语" : "中文"} PDF</button>`);
      }
      const missing = (task.outputs || []).filter((output) => !available.includes(output));
      if (missing.length) {
        actions.push(`<p class="muted translation-task-quality">${missing.map((output) => (output === "bilingual" ? "双语" : "中文")).join("、")} PDF 文件已不可用；其余产物仍可下载。</p>`);
      }
      const retainedOnly = Array.isArray(task.quality_flags) && task.quality_flags.includes("no_translatable_content");
      actions.push(`<p class="muted translation-task-quality">${task.pdf_validation_status === "passed" ? "PDF 结构与页数检查通过。" : "PDF 自动检查未通过。"}${retainedOnly ? "所选页均为按政策保留原文的内容（如参考文献），未产生中文译文。" : "语义忠实度尚未验证；请对照原文审阅。"}</p>`);
    }
    if (!isLiveTask(task)) {
      if (task.status !== "succeeded") actions.push(`<button class="btn" type="button" data-task-retry="${escapeHTML(task.id)}">按原设置再次翻译</button>`);
      actions.push(`<button class="btn quiet" type="button" data-task-delete="${escapeHTML(task.id)}">删除任务文件</button>`);
    }
    return `<article class="translation-task" data-task="${escapeHTML(task.id)}">
      <div class="translation-heading"><h4>${escapeHTML(sourceName)} · ${escapeHTML(range)}</h4><span>${escapeHTML(taskLabel(task.status))}</span></div>
      <p class="muted translation-task-source">${escapeHTML(sourceType)}${venueYear ? ` · ${escapeHTML(venueYear)}` : ""}${readerContext}${sourceLink ? ` · ${sourceLink}` : ""}</p>
      <div class="translation-task-progress" role="progressbar" aria-label="翻译进度" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent.toFixed(0)}"><span style="width:${percent}%"></span></div>
      ${isLiveTask(task) ? `<p class="muted">${escapeHTML(progress)}${updated ? ` · 更新于 ${escapeHTML(updated)}` : ""}</p>` : ""}
      ${expires ? `<p class="muted">文件保留至 ${escapeHTML(expires)}。</p>` : ""}
      <details class="translation-task-usage"><summary>用量与质量记录</summary><p class="muted">${escapeHTML(usage)}${updated ? ` · 更新于 ${escapeHTML(updated)}` : ""}</p><p class="muted">源文件 SHA-256：${escapeHTML(task.source_sha256 || "未提供")}</p></details>${error}
      <div class="translation-task-actions">${actions.join("")}</div>
    </article>`;
  }

  function renderTasks() {
    const recent = [...tasks.values()]
      .sort((a, b) => String(b.updated_at).localeCompare(String(a.updated_at)))
      .map(renderTask);
    taskList.innerHTML = recent.join("");
    taskSection.hidden = recent.length === 0;
    // Older history is offered only when the connected service
    // advertises cursor paging; older services keep the recent window
    // plus locally referenced tasks, with no dead button.
    const canPageHistory = connected &&
      capabilities?.translations?.task_history_cursor === true &&
      historyCursor && !historyExhausted;
    historyMoreButton.hidden = !canPageHistory;
    historyMoreButton.disabled = historyLoading;
    historyMoreButton.textContent = historyLoading ? "正在加载…" : "加载更早任务";
  }

  async function storeTask(task, connection, paperContext = null) {
    if (!isCurrentConnection(connection) || !task?.id) return;
    applyTaskReference(task);
    if (paperContext && task.source?.type !== "paper") {
      task._reader_context_paper_id = paperContext.id;
      task._reader_context_title = cleanLatex(paperContext.title || "");
    }
    tasks.set(task.id, task);
    await saveTaskReference(task, connection, paperContext);
    if (!isCurrentConnection(connection)) return;
    renderTasks();
    renderReaderTasks();
    if (isLiveTask(task)) pollTask(task.id, connection);
  }

  async function refreshRecentTasks(connection = connectionSnapshot()) {
    if (!isCurrentConnection(connection)) return;
    if (recentTasksInFlight) return recentTasksInFlight;
    if (Date.now() - lastRecentTasksAt < 2500) return;
    recentTasksInFlight = (async () => {
    try {
      const recent = await requestService(connection, `/v1/translations?limit=${HISTORY_PAGE_SIZE}`);
      if (!isCurrentConnection(connection)) return;
      if (!historyCursor && Array.isArray(recent) && recent.length) {
        const oldest = recent[recent.length - 1];
        historyCursor = { created_at: oldest.created_at, id: oldest.id };
        historyExhausted = recent.length < HISTORY_PAGE_SIZE;
      }
      for (const task of recent || []) {
        applyTaskReference(task);
        tasks.set(task.id, task);
        if (!taskReferences.some((ref) => ref.id === task.id)) {
          void saveTaskReference(task, connection);
        }
      }
      lastRecentTasksAt = Date.now();
      renderTasks();
      renderReaderTasks();
      for (const task of recent || []) {
        if (isLiveTask(task)) pollTask(task.id, connection);
      }
    } catch (error) {
      if (!isCurrentConnection(connection)) return;
      status(servicesStatus, errorMessage(error), "error");
    } finally {
      recentTasksInFlight = null;
    }
    })();
    return recentTasksInFlight;
  }

  async function loadOlderTasks(connection = connectionSnapshot()) {
    if (!isCurrentConnection(connection) || historyLoading || !historyCursor || historyExhausted) return;
    if (connection.capabilities?.translations?.task_history_cursor !== true) return;
    historyLoading = true;
    renderTasks();
    try {
      const query = new URLSearchParams({
        limit: String(HISTORY_PAGE_SIZE),
        before_created_at: historyCursor.created_at,
        before_id: historyCursor.id,
      });
      const page = await requestService(connection, `/v1/translations?${query}`);
      if (!isCurrentConnection(connection)) return;
      const items = Array.isArray(page) ? page : [];
      for (const task of items) {
        applyTaskReference(task);
        if (!tasks.has(task.id)) tasks.set(task.id, task);
        if (!taskReferences.some((ref) => ref.id === task.id)) {
          void saveTaskReference(task, connection);
        }
      }
      if (items.length) {
        const oldest = items[items.length - 1];
        historyCursor = { created_at: oldest.created_at, id: oldest.id };
      }
      historyExhausted = items.length < HISTORY_PAGE_SIZE;
      renderTasks();
      renderReaderTasks();
      for (const task of items) {
        if (isLiveTask(task)) pollTask(task.id, connection);
      }
    } catch (error) {
      if (!isCurrentConnection(connection)) return;
      status(servicesStatus, errorMessage(error), "error");
    } finally {
      historyLoading = false;
      if (isCurrentConnection(connection)) renderTasks();
    }
  }

  async function fetchReferencedTask(reference, connection) {
    const existing = tasks.get(reference.id);
    if (existing) {
      applyTaskReference(existing);
      return;
    }
    try {
      const task = await requestService(connection, `/v1/translations/${encodeURIComponent(reference.id)}`);
      if (!isCurrentConnection(connection)) return;
      if (reference.paper_id) {
        task._reader_context_paper_id = reference.paper_id;
        task._reader_context_title = reference.paper_title || "";
      }
      applyTaskReference(task);
      tasks.set(task.id, task);
      renderTasks();
      if (isLiveTask(task)) pollTask(task.id, connection);
    } catch (error) {
      if (!isCurrentConnection(connection)) return;
      if (error instanceof ApiError && [404, 410].includes(error.status)) {
        void forgetTaskReference(reference.id, connection);
      } else {
        status(servicesStatus, errorMessage(error), "error");
      }
    }
  }

  async function loadPaperTaskReferences(paper, connection = connectionSnapshot()) {
    if (!paper?.id || !isCurrentConnection(connection)) return;
    const scope = await scopeForConnection(connection);
    if (scope !== taskReferenceScope) {
      taskReferenceScope = scope;
      taskReferences = readTaskReferenceStore()?.clients[scope] || [];
    }
    const references = taskReferences.filter((reference) => reference.paper_id === paper.id).slice(0, 20);
    for (const reference of references) {
      if (!isCurrentConnection(connection)) return;
      await fetchReferencedTask(reference, connection);
    }
    renderReaderTasks(paper);
  }

  // Tasks older than the service's recent window (independent uploads
  // above all) are recovered from the locally stored references.
  async function loadStoredTaskReferences(connection = connectionSnapshot()) {
    if (!isCurrentConnection(connection)) return;
    const missing = taskReferences.filter((reference) => !tasks.has(reference.id)).slice(0, 20);
    for (const reference of missing) {
      if (!isCurrentConnection(connection)) return;
      await fetchReferencedTask(reference, connection);
    }
    renderReaderTasks();
  }

  function errorMessage(error) {
    if (error instanceof ApiError) {
      const message = serviceErrorText(error.code, error.message);
      return error.usage ? `${message} ${usageText(error.usage)}` : message;
    }
    return error?.message || "请求未能完成。请检查连接后重试。";
  }

  function modelRequestErrorMessage(error) {
    if (error instanceof NetworkFailure) {
      return "未收到完整结果；模型服务商可能已处理请求。核对用量后再决定是否重试。";
    }
    return errorMessage(error);
  }

  async function pollTask(id, connection = connectionSnapshot(), immediate = false) {
    if (!isCurrentConnection(connection)) return;
    const pollId = `${connection.generation}:${id}`;
    if (polling.has(pollId)) return;
    polling.add(pollId);
    let waitMs = immediate ? 0 : 1000;
    let failures = 0;
    try {
      while (isCurrentConnection(connection) && document.visibilityState !== "hidden") {
        await delay(waitMs);
        if (!isCurrentConnection(connection) || document.visibilityState === "hidden") break;
        try {
          const task = await requestService(connection, `/v1/translations/${encodeURIComponent(id)}`);
          if (!isCurrentConnection(connection)) break;
          applyTaskReference(task);
          tasks.set(id, task);
          renderTasks();
          renderReaderTasks();
          failures = 0;
          if (!isLiveTask(task)) {
            if (task.status === "succeeded") announce("PDF 翻译已完成。");
            else if (task.status === "failed") announce(serviceErrorText(task.error?.code, task.error?.message), "error");
            break;
          }
          waitMs = 1500;
        } catch (error) {
          if (!isCurrentConnection(connection)) break;
          failures++;
          // One failed poll already makes the shown progress unconfirmed;
          // the card says so while polling retries with backoff.
          const task = tasks.get(id);
          if (task && !task._reconnect_needed) {
            task._reconnect_needed = true;
            renderTasks();
            renderReaderTasks();
          }
          if (failures >= 6) {
            status(servicesStatus, "任务仍在服务端运行；连接恢复后可刷新进度。", "error");
            announce("连接中断，进度可能过期；任务仍在服务端运行。", "error");
            break;
          }
          waitMs = Math.min(15000, 1000 * 2 ** failures);
        }
      }
    } finally {
      polling.delete(pollId);
    }
  }

  async function connect() {
    if (connectButton.disabled) return;
    const urlField = $("#services-url");
    const tokenField = $("#services-token");
    connectionController?.abort();
    const generation = ++connectionGeneration;
    const controller = new AbortController();
    connectionController = controller;
    connectButton.disabled = true;
    urlField.disabled = true;
    tokenField.disabled = true;
    status(servicesStatus, "正在连接服务…");
    try {
      const base = serviceOrigin(urlField.value);
      const token = tokenField.value.trim();
      if (!token) throw new Error("请输入 Services 客户端令牌。");
      const currentVersion = await getFrontendVersion();
      if (generation !== connectionGeneration) return;
      const nextCapabilities = await requestJSON(base, "/v1/capabilities", { signal: controller.signal });
      if (generation !== connectionGeneration) return;
      const textAvailable = nextCapabilities.translations?.title_abstract === true;
      const pdfReady = nextCapabilities.translations?.full_pdf === true;
      if (!textAvailable && !pdfReady) {
        const checks = ["database", "engine", "worker", "assets"]
          .filter((name) => nextCapabilities.service?.[name] === false);
        throw new Error(`Services 尚未就绪${checks.length ? `（${checks.join("、")} 检查未通过）` : ""}。`);
      }
      if (pdfReady) {
        const readiness = await requestJSON(base, "/readyz", { signal: controller.signal });
        if (generation !== connectionGeneration) return;
        if (readiness.status !== "ready") {
          throw new Error("Services 尚未就绪。请检查 PDF 引擎、数据源和清理任务状态。");
        }
      }
      const session = await requestJSON(base, "/v1/session", { token, signal: controller.signal });
      if (generation !== connectionGeneration) return;
      serviceBase = base;
      serviceToken = token;
      serviceClientId = session.client_id;
      capabilities = nextCapabilities;
      connected = true;
      workbench.hidden = false;
      lastRecentTasksAt = 0;
      taskReferenceScope = await scopeForConnection(connectionSnapshot());
      taskReferences = readTaskReferenceStore()?.clients[taskReferenceScope] || [];
      $("#translation-file").disabled = !$("#translation-source-upload").checked;
      urlField.disabled = true;
      tokenField.disabled = true;
      connectButton.hidden = true;
      disconnectButton.hidden = false;
      servicesDetails.open = false;
      servicesSummary.textContent = "更改服务连接";
      const sameData = currentVersion.manifest_sha256 === capabilities.source_options?.manifest_sha256;
      status(
        servicesStatus,
        `已连接：${session.label}${sameData ? " · 论文数据一致" : " · 论文数据版本不同"}${pdfAvailable() ? "" : " · PDF 翻译不可用，标题与摘要翻译可用"}`,
        "success",
      );
      if (!pendingSubmission) {
        // A submission left unconfirmed by a closed tab, a reload, or
        // another tab is adopted here, before any new key can be minted.
        if (!store?.isTemporary(store.keys.translationPending)) {
          store?.forget(store.keys.translationPending);
        }
        const record = readStoredPending();
        if (record) adoptStoredPending(record);
      }
      if (pendingSubmission && (
        pendingSubmission.serviceBase !== base || pendingSubmission.serviceClientId !== session.client_id
      )) {
        taskError("有一项未确认任务属于原 Services 身份。请连接原地址和客户端令牌；当前任务不会发送到其他身份。");
      } else if (pendingSubmission?.needsProviderKey) {
        status($("#translation-submit-status"),
          `已恢复未确认提交：${pendingDescription(pendingSubmission)}。重新输入模型 API Key 后重试同一任务，不会重复创建。${pendingNeedsFile(pendingSubmission) ? `请重新选择同一文件「${pendingSubmission.fileName || "PDF"}」。` : ""}`,
          "error");
      }
      syncPendingUI();
      paperSourceMessage();
      applyPdfAvailability();
      await refreshRecentTasks();
      await loadStoredTaskReferences(connectionSnapshot());
      if (readerPaper) await loadPaperTaskReferences(readerPaper, connectionSnapshot());
    } catch (error) {
      if (generation !== connectionGeneration) return;
      connected = false;
      serviceBase = "";
      serviceToken = "";
      serviceClientId = "";
      capabilities = null;
      controller.abort();
      if (connectionController === controller) connectionController = null;
      workbench.hidden = true;
      servicesDetails.open = true;
      servicesSummary.textContent = "连接自部署服务";
      status(servicesStatus, errorMessage(error), "error");
    } finally {
      if (generation === connectionGeneration) {
        connectButton.disabled = false;
        if (!connected) {
          urlField.disabled = false;
          tokenField.disabled = false;
        }
      }
    }
  }

  function disconnect() {
    const hasPendingSubmission = Boolean(pendingSubmission);
    const modelRequestWasPending = pendingSummaryTranslations.size > 0;
    connectionGeneration++;
    connectionController?.abort();
    connectionController = null;
    connected = false;
    serviceBase = "";
    serviceToken = "";
    serviceClientId = "";
    capabilities = null;
    clearUploadSelection();
    if (pendingSubmission) {
      pendingSubmission.provider.api_key = "";
      pendingSubmission.needsProviderKey = true;
      pendingSubmission.uploadId = "";
    }
    $("#services-token").value = "";
    $("#services-token").disabled = false;
    $("#services-url").disabled = false;
    $("#provider-key").value = "";
    $("#provider-check").disabled = false;
    $("#translation-file").disabled = true;
    $("#translation-submit").disabled = false;
    $("#translation-pdf-unavailable").hidden = true;
    syncPendingUI();
    workbench.hidden = true;
    connectButton.hidden = false;
    disconnectButton.hidden = true;
    servicesDetails.open = true;
    servicesSummary.textContent = "连接自部署服务";
    taskReferenceScope = "";
    taskReferences = [];
    lastRecentTasksAt = 0;
    tasks.clear();
    historyCursor = null;
    historyExhausted = false;
    historyLoading = false;
    renderTasks();
    renderReaderTasks();
    const note = hasPendingSubmission
      ? "未确认任务仍绑定原 Services 地址；重连原服务后可用同一请求标识重试。"
      : modelRequestWasPending
        ? "上一模型请求可能已由服务商处理；核对用量后再决定是否重试。"
        : "";
    status(servicesStatus, `已断开；客户端令牌和模型 API Key 已清除。${note ? ` ${note}` : ""}`);
  }

  async function checkProvider() {
    const indicator = $("#provider-status");
    const button = $("#provider-check");
    const connection = connectionSnapshot();
    if (!connection) return;
    button.disabled = true;
    status(indicator, "正在发送一条短测试请求…");
    try {
      const result = await requestService(connection, "/v1/providers/check", {
        method: "POST",
        body: { provider: providerSettings(connection.capabilities), target_language: "zh-CN" },
        timeout: null,
      });
      if (!isCurrentConnection(connection)) return;
      status(indicator, `模型可用 · ${usageText(result.usage)}`, "success");
    } catch (error) {
      if (!isCurrentConnection(connection)) return;
      status(indicator, modelRequestErrorMessage(error), "error");
    } finally {
      if (isCurrentConnection(connection)) button.disabled = false;
    }
  }

  function summaryState(paper, message, { busy = false, error = false } = {}) {
    document.dispatchEvent(new CustomEvent("acp:translation-summary-state", {
      detail: { paperId: paper.id, message, busy, error },
    }));
  }

  async function translateText(paper, origin) {
    if (!paper?.id || !paper.title) return;
    if (!connected) {
      summaryState(paper, "先连接你管理的翻译服务并配置模型，再回到这里开始翻译。", { error: true });
      open(paper, origin);
      return;
    }
    let provider;
    try { provider = providerSettings(capabilities); }
    catch (error) {
      open(paper, origin);
      status($("#provider-status"), error.message, "error");
      summaryState(paper, "请完成模型设置，再回到这里开始翻译。", { error: true });
      return;
    }
    const connection = connectionSnapshot();
    if (!connection) return;
    let fingerprints;
    try { fingerprints = await summaryFingerprints(paper); }
    catch {
      summaryState(paper, "当前浏览器无法计算论文内容指纹，未发送翻译请求。", { error: true });
      return;
    }
    const requestKey = `${paper.id}:${fingerprints.title}:${fingerprints.abstract}`;
    if (pendingSummaryTranslations.has(requestKey)) {
      summaryState(paper, "此论文的标题与摘要正在翻译；不会重复发送请求。", { busy: true });
      await pendingSummaryTranslations.get(requestKey);
      return;
    }
    summaryState(paper, "正在翻译标题与摘要…", { busy: true });
    const operation = (async () => {
      try {
        const result = await requestService(connection, "/v1/translations/text", {
          method: "POST",
          body: {
            provider,
            title: paper.title,
            abstract: paper.abstract || "",
            target_language: "zh-CN",
            rights_confirmed: true,
          },
          timeout: null,
        });
        if (!isCurrentConnection(connection)) return;
        const entry = await saveSummaryTranslation(paper, fingerprints, result);
        document.dispatchEvent(new CustomEvent("acp:summary-translation-ready", {
          detail: { paperId: paper.id, translation: entry },
        }));
        summaryState(
          paper,
          entry.persisted
            ? `译文已保存到本机。${entry.evicted ? `本机译文已达上限，最早的 ${entry.evicted} 篇译文已被移除。` : ""}${entry.review_note}`
            : `译文仅保留在当前页面；本机存储不可用。${entry.review_note}`,
        );
      } catch (error) {
        if (!isCurrentConnection(connection)) return;
        summaryState(paper, modelRequestErrorMessage(error), { error: true });
      }
    })();
    pendingSummaryTranslations.set(requestKey, operation);
    try { await operation; }
    finally { pendingSummaryTranslations.delete(requestKey); }
  }

  async function uploadSelectedFile(file, connection, submission) {
    if (!file || file.type !== "application/pdf" && !file.name.toLowerCase().endsWith(".pdf")) {
      throw new Error("请选择 PDF 文件。");
    }
    if (!isCurrentConnection(connection)) throw new NetworkFailure("Services 连接已断开。");
    const maxBytes = connection.capabilities?.limits?.max_pdf_bytes;
    if (maxBytes && file.size > maxBytes) throw new Error(`PDF 超过服务的 ${Math.floor(maxBytes / 1024 / 1024)} MB 限制。`);
    const fingerprint = await fileFingerprint(file);
    if (cachedUploadUsable(fingerprint)) return uploadId;
    // A retained upload for different content is replaced only after the
    // new upload succeeds; until then it stays reusable and deletable.
    const previousUploadId = uploadId && uploadFingerprint !== fingerprint
      && uploadExpiresAt > Date.now() ? uploadId : "";
    if (submission?.uploadRequestFingerprint === fingerprint && submission.uploadIdempotencyKey) {
      uploadRequestFingerprint = fingerprint;
      uploadIdempotencyKey = submission.uploadIdempotencyKey;
    }
    if (uploadRequestFingerprint !== fingerprint || !uploadIdempotencyKey) {
      uploadRequestFingerprint = fingerprint;
      uploadIdempotencyKey = crypto.randomUUID();
    }
    if (submission) {
      submission.uploadRequestFingerprint = fingerprint;
      submission.uploadIdempotencyKey = uploadIdempotencyKey;
    }
    status($("#translation-upload-state"), "正在安全上传 PDF…");
    const encodedName = encodeURIComponent(file.name).slice(0, 512);
    const postUpload = () => requestService(connection, "/v1/uploads", {
      method: "POST",
      body: file,
      raw: true,
      timeout: 60000,
      headers: {
        "Content-Type": "application/pdf",
        "X-Filename": encodedName,
        "X-Upload-Idempotency-Key": uploadIdempotencyKey,
      },
    });
    let result;
    try {
      result = await postUpload();
    } catch (error) {
      // The retry key can be bound to an expired/evicted upload or to
      // different bytes (server tombstone). One fresh key re-uploads the
      // same file instead of looping on the dead binding.
      const staleKey = error instanceof ApiError && [
        "UPLOAD_EXPIRED", "UPLOAD_NOT_FOUND", "UPLOAD_IDEMPOTENCY_MISMATCH",
      ].includes(error.code);
      if (!staleKey || !isCurrentConnection(connection)) throw error;
      uploadIdempotencyKey = crypto.randomUUID();
      if (submission) submission.uploadIdempotencyKey = uploadIdempotencyKey;
      result = await postUpload();
    }
    if (!isCurrentConnection(connection)) throw new NetworkFailure("Services 连接已断开。");
    uploadId = result.upload_id;
    uploadFingerprint = fingerprint;
    uploadName = file.name;
    uploadExpiresAt = result.expires_at ? Date.parse(result.expires_at) || 0 : 0;
    const uploadExpiry = result.expires_at ? new Date(result.expires_at).toLocaleString() : "服务配置的保留期结束后过期";
    status($("#translation-upload-state"), `已上传 · ${fmt(result.bytes)} bytes · 保留至 ${uploadExpiry}。再次提交同一文件将直接复用。`);
    $("#translation-upload-delete").hidden = false;
    if (previousUploadId && previousUploadId !== uploadId) {
      // The replaced retained upload would otherwise sit in the quota as
      // an invisible orphan; tasks already built from it hold private
      // copies, so deleting the retained source is safe.
      requestService(connection, `/v1/uploads/${encodeURIComponent(previousUploadId)}`, {
        method: "DELETE",
      }).catch(() => {});
    }
    return uploadId;
  }

  function buildSubmission() {
    if (!connected) throw new Error("请先连接 Services。");
    if (!$("#translation-rights").checked) throw new Error("请先确认你有权提交这份 PDF。");
    const outputs = [];
    if ($("#translation-output-bilingual").checked) outputs.push("bilingual");
    if ($("#translation-output-monolingual").checked) outputs.push("monolingual");
    if (!outputs.length) throw new Error("请至少选择一种 PDF 产物。");
    let startPage = null;
    let endPage = null;
    if ($("#translation-page-range").checked) {
      startPage = Number($("#translation-start-page").value);
      endPage = Number($("#translation-end-page").value);
      if (!Number.isInteger(startPage) || !Number.isInteger(endPage) || startPage < 1 || endPage < startPage || endPage > 500) {
        throw new Error("请输入有效的起止页码。");
      }
    }
    const sourceType = $("#translation-source-upload").checked ? "upload" : "paper";
    // Before pendingSubmission freezes it: no file, no submission.
    if (sourceType === "upload" && !$("#translation-file").files[0]) {
      throw new Error("请选择要上传的 PDF。");
    }
    if (sourceType === "paper") {
      if (!activePaper?.pdf_url) throw new Error("当前论文没有可用 PDF，请上传文件。");
      if (activePaper && capabilities?.source_options?.manifest_sha256 !== frontendVersion?.manifest_sha256) {
        throw new Error("论文数据版本不一致；请更新服务数据或上传 PDF。");
      }
    }
    return {
      idempotency_key: crypto.randomUUID(),
      sourceType,
      file: sourceType === "upload" ? $("#translation-file").files[0] || null : null,
      provider: providerSettings(capabilities),
      outputs,
      startPage,
      endPage,
    };
  }

  async function submitPending() {
    const indicator = $("#translation-submit-status");
    const button = $("#translation-submit");
    const value = pendingSubmission;
    const connection = connectionSnapshot();
    if (!value || !connection) return;
    if (value.serviceBase !== connection.base || value.serviceClientId !== connection.clientId) {
      taskError("未确认任务属于原 Services 身份。请连接原地址和客户端令牌；不会把任务或上传文件发送到其他身份。");
      return;
    }
    if (value.needsProviderKey) {
      const key = $("#provider-key").value;
      if (!key) {
        taskError("请重新输入模型 API Key，再使用同一请求标识重试。");
        return;
      }
      value.provider.api_key = key;
      value.needsProviderKey = false;
    }
    if (pendingNeedsFile(value)) {
      // Restored after a reload or in another tab: the File cannot
      // persist, so the same file is reselected and fingerprint-checked
      // before it can stand in for the original submission.
      const selected = $("#translation-file").files[0];
      if (!selected) {
        taskError(`请重新选择同一文件「${value.fileName || "PDF"}」，再重试同一任务提交。`);
        return;
      }
      if (value.uploadRequestFingerprint &&
          await fileFingerprint(selected) !== value.uploadRequestFingerprint) {
        taskError(`所选文件与原提交的「${value.fileName || "PDF"}」不一致；同一请求标识只能重试原文件。如需提交其他文件，请先放弃未确认提交。`);
        return;
      }
      value.file = selected;
    }
    if (value.sourceType === "upload" && value.file && !value.uploadId) {
      // Freeze the file identity before the upload network call: a tab
      // closed mid-upload must still know exactly which file (and which
      // upload idempotency key) the retry has to reuse.
      const fingerprint = await fileFingerprint(value.file);
      if (value.uploadRequestFingerprint !== fingerprint) {
        value.uploadRequestFingerprint = fingerprint;
        value.uploadIdempotencyKey = crypto.randomUUID();
      } else if (!value.uploadIdempotencyKey) {
        value.uploadIdempotencyKey = crypto.randomUUID();
      }
      uploadRequestFingerprint = value.uploadRequestFingerprint;
      uploadIdempotencyKey = value.uploadIdempotencyKey;
    }
    // Re-persist before any network call (covers a first attempt whose
    // write failed and was retried after storage recovered, and the
    // frozen upload identity above). Another tab's claim wins; a
    // failed write stops the submission.
    const claim = await persistPendingSubmission();
    if (claim.conflict) {
      adoptStoredPending(claim.conflict);
      taskError(`另一标签页已有一项未确认提交：${pendingDescription(claim.conflict)}。请重试同一任务，或放弃后再提交新任务。`);
      return;
    }
    if (!claim.persisted) {
      syncPendingUI();
      taskError("无法把未确认提交保存到本机存储，已停止提交以免重复创建付费任务。请释放浏览器存储空间或退出隐私模式后重试同一任务，或放弃该提交。");
      status($("#translation-submit-status"), "无法把未确认提交保存到本机存储，任务未提交。", "error");
      return;
    }
    submissionInFlight = true;
    button.disabled = true;
    $("#translation-file").disabled = true;
    status(indicator, "正在提交翻译任务…");
    taskError("");
    try {
      let source;
      if (value.sourceType === "paper") {
        source = {
          type: "paper",
          paper_id: value.paper.id,
          snapshot_ref: frontendVersion.revision,
          manifest_sha256: frontendVersion.manifest_sha256,
        };
      } else {
        if (value.file) {
          value.uploadId = await uploadSelectedFile(value.file, connection, value);
          // Persist the retained upload identity before the task POST:
          // a reload after this point retries from the upload, without
          // needing the file reselected.
          await persistPendingSubmission();
        }
        if (!isCurrentConnection(connection)) return;
        if (!value.uploadId) throw new Error("请选择要上传的 PDF。");
        source = { type: "upload", upload_id: value.uploadId };
      }
      const body = {
        source,
        provider: value.provider,
        idempotency_key: value.idempotency_key,
        source_language: "en",
        target_language: "zh-CN",
        outputs: value.outputs,
        rights_confirmed: true,
      };
      if (value.startPage != null) {
        body.start_page = value.startPage;
        body.end_page = value.endPage;
      }
      const task = await requestService(connection, "/v1/translations", {
        method: "POST",
        body,
        timeout: 30000,
      });
      if (!isCurrentConnection(connection)) return;
      if (pendingSubmission === value) pendingSubmission = null;
      await clearStoredPending(value.idempotency_key);
      await storeTask(task, connection, value.paper);
      status(
        indicator,
        "任务已提交；你可以继续阅读，Services 会在后台处理。",
        "success",
      );
      if (value.paper && dialog.open) dialog.close();
      else {
        // The task list sits below the form; bring the new task into view
        // so progress and the eventual download are where the user looks.
        taskList.querySelector(`[data-task="${CSS.escape(task.id)}"]`)
          ?.scrollIntoView({ block: "nearest", behavior: "auto" });
      }
    } catch (error) {
      if (!isCurrentConnection(connection)) return;
      const staleUpload = error instanceof ApiError && [
        "UPLOAD_NOT_FOUND", "UPLOAD_EXPIRED",
      ].includes(error.code);
      if (staleUpload && value.sourceType === "upload" && !value.file && !value.uploadRetried) {
        // Restored submission whose retained upload expired before the
        // retry: keep the same task identity and ask for the same file
        // again instead of discarding the unconfirmed submission.
        value.uploadRetried = true;
        value.uploadId = "";
        value.uploadIdempotencyKey = "";
        invalidateUploadCache();
        await persistPendingSubmission();
        taskError(`已上传的 PDF 已失效。请重新选择同一文件「${value.fileName || "PDF"}」，再重试同一任务提交。`);
        status(indicator, "提交结果仍未确认，可重试同一任务。", "error");
        return;
      }
      if (staleUpload && value.sourceType === "upload" && value.file && !value.uploadRetried) {
        // The retained upload was evicted, expired, or deleted after it was
        // cached. The selected file is still here: drop the dead cache and
        // resubmit once with a fresh upload instead of failing the user
        // into reselecting the same file (which fires no change event).
        value.uploadRetried = true;
        value.uploadId = "";
        value.uploadRequestFingerprint = "";
        value.uploadIdempotencyKey = "";
        invalidateUploadCache();
        await persistPendingSubmission();
        status(indicator, "已上传的 PDF 已失效，正在重新上传并提交…");
        await submitPending();
        return;
      }
      const uploadInProgress = error instanceof ApiError && error.code === "UPLOAD_IN_PROGRESS";
      const isKnownResponse = error instanceof ApiError && !uploadInProgress;
      if (isKnownResponse && pendingSubmission === value) {
        pendingSubmission = null;
        await clearStoredPending(value.idempotency_key);
      }
      const message = uploadInProgress
        ? "PDF 上传仍在服务端接收中；重试会沿用同一上传标识。"
        : isKnownResponse
          ? errorMessage(error)
          : `${errorMessage(error)} 重试会沿用同一请求标识。`;
      taskError(message);
      status(indicator, isKnownResponse ? "任务未提交。" : "提交结果未知，可重试或查看最近任务。", "error");
    } finally {
      submissionInFlight = false;
      if (isCurrentConnection(connection)) {
        button.disabled = !pdfAvailable();
        syncPendingUI();
      }
    }
  }

  async function submitTask() {
    if (!pdfAvailable()) {
      taskError("所连接的 Services 当前无法处理 PDF（引擎未就绪）。标题与摘要翻译可在论文阅读页使用。");
      return;
    }
    if (pendingSubmission && pendingSubmission.paper?.id !== activePaper?.id) {
      taskError("上一项任务的提交结果尚未确认。请先重试同一请求或连接原 Services 查看最近任务。");
      return;
    }
    if (!pendingSubmission) {
      // Another tab may have left an unconfirmed submission after this
      // tab loaded (or its storage event was missed): adopt it instead
      // of minting a second key for a possibly-created paid task. The
      // click that discovers it does not also submit it.
      if (!store?.isTemporary(store.keys.translationPending)) {
        store?.forget(store.keys.translationPending);
      }
      const record = readStoredPending();
      if (record) {
        adoptStoredPending(record);
        taskError(`已有一项未确认提交：${pendingDescription(record)}。请重试同一任务，或放弃后再提交新任务。`);
        return;
      }
      try {
        pendingSubmission = {
          ...buildSubmission(),
          paper: activePaper,
          serviceBase,
          serviceClientId,
          created_at: new Date().toISOString(),
        };
      } catch (error) {
        taskError(error.message);
        return;
      }
      // Persist before any network call: from here on, a reload or a
      // second tab recovers this exact submission identity. If another
      // tab claimed the slot first, adopt theirs; if the write failed,
      // do not submit at all — an unpersisted identity cannot be
      // recovered after a reload and would duplicate the paid task.
      const claim = await persistPendingSubmission();
      if (claim.conflict) {
        adoptStoredPending(claim.conflict);
        taskError(`另一标签页已有一项未确认提交：${pendingDescription(claim.conflict)}。请重试同一任务，或放弃后再提交新任务。`);
        return;
      }
      if (!claim.persisted) {
        syncPendingUI();
        taskError("无法把未确认提交保存到本机存储，已停止提交以免重复创建付费任务。请释放浏览器存储空间或退出隐私模式后重试同一任务，或放弃该提交。");
        status($("#translation-submit-status"), "无法把未确认提交保存到本机存储，任务未提交。", "error");
        return;
      }
      syncPendingUI();
    }
    await submitPending();
  }

  // Reader task cards cannot see the dialog status line.
  function taskActionError(error) {
    const message = errorMessage(error);
    status(servicesStatus, message, "error");
    announce(message, "error");
  }

  // Restore only what the task record carries (outputs, page range,
  // source kind, model name); clear any residual file so it can never
  // be silently resubmitted (a still-valid retained upload for this
  // task's own source is kept for reuse), and name the unrestored
  // provider fields.
  function retryTask(id) {
    const task = tasks.get(id);
    if (!task) return;
    const paper = [readerPaper, activePaper].find((item) => taskBelongsToPaper(task, item)) || null;
    open(paper, document.activeElement);
    if (pendingSubmission) return;
    const outputs = task.outputs || [];
    const range = task.requested_page_range;
    const toggle = $("#translation-page-range");
    $("#translation-output-bilingual").checked = outputs.includes("bilingual") || !outputs.length;
    $("#translation-output-monolingual").checked = outputs.includes("monolingual");
    toggle.checked = Boolean(range);
    if (range) {
      $("#translation-start-page").value = range.start;
      $("#translation-end-page").value = range.end;
    }
    toggle.dispatchEvent(new Event("change"));
    if (task.provider?.model) $("#provider-model").value = task.provider.model;
    const upload = task.source?.type !== "paper" || !paper;
    if (upload) { paperSourceWanted = false; applySourceSelection(); }
    // Keep the retained upload when it is exactly this task's source and
    // still valid: reselecting the same file then reuses it instead of
    // re-uploading the whole PDF. Any other residual file is cleared so
    // it can never be silently resubmitted.
    const retainedReusable = upload && uploadId
      && task.source?.upload_id === uploadId && uploadExpiresAt > Date.now() + 30000;
    if (retainedReusable) $("#translation-file").value = "";
    else clearUploadSelection();
    $("#translation-rights").checked = false;
    const providerUrl = $("#provider-url").value.trim();
    status($("#translation-submit-status"),
      `已带入产物、页码与模型名；${upload ? (retainedReusable
        ? "原 PDF 仍保留在 Services，重新选择同一文件将直接复用、无需重传。"
        : "请重新选择 PDF。") : ""}` +
      `服务地址（当前：${providerUrl || "未填写"}）、限额与 API Key 未从原任务恢复，请确认后重新勾选有权提交。`);
  }

  async function cancelTask(id) {
    const task = tasks.get(id);
    const connection = connectionSnapshot();
    if (!task || !connection) return;
    try {
      await storeTask(await requestService(connection, `/v1/translations/${encodeURIComponent(id)}/cancel`, {
        method: "POST",
      }), connection);
    } catch (error) {
      if (isCurrentConnection(connection)) taskActionError(error);
    }
  }

  async function deleteTask(id) {
    const connection = connectionSnapshot();
    if (!connection) return;
    try {
      await requestService(connection, `/v1/translations/${encodeURIComponent(id)}`, {
        method: "DELETE",
      });
      if (!isCurrentConnection(connection)) return;
      tasks.delete(id);
      await forgetTaskReference(id, connection);
      renderTasks();
      renderReaderTasks();
    } catch (error) {
      if (isCurrentConnection(connection)) taskActionError(error);
    }
  }

  async function downloadTask(id, kind) {
    const connection = connectionSnapshot();
    if (!connection) return;
    try {
      const response = await fetch(
        `${connection.base}/v1/translations/${encodeURIComponent(id)}/artifacts/${encodeURIComponent(kind)}`,
        { headers: { Authorization: `Bearer ${connection.token}` }, signal: connection.controller.signal, cache: "no-store" },
      );
      if (!isCurrentConnection(connection)) return;
      if (!response.ok) {
        let value = null;
        try { value = await response.json(); } catch {}
        throw new ApiError(value?.error?.code || `HTTP_${response.status}`, value?.error?.message || "PDF 下载失败。", response.status, value?.usage);
      }
      const objectURL = URL.createObjectURL(await response.blob());
      if (!isCurrentConnection(connection)) {
        URL.revokeObjectURL(objectURL);
        return;
      }
      const link = document.createElement("a");
      link.href = objectURL;
      link.download = artifactFilename(tasks.get(id) || {}, kind);
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(objectURL), 1000);
    } catch (error) {
      if (isCurrentConnection(connection)) taskActionError(error);
    }
  }

  document.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    const cancel = target.closest("[data-task-cancel]");
    const refresh = target.closest("[data-task-refresh]");
    const download = target.closest("[data-task-download]");
    const retry = target.closest("[data-task-retry]");
    const remove = target.closest("[data-task-delete]");
    if (cancel) cancelTask(cancel.dataset.taskCancel);
    else if (refresh) pollTask(refresh.dataset.taskRefresh, connectionSnapshot(), true);
    else if (download) downloadTask(download.dataset.taskDownload, download.dataset.kind);
    else if (retry) retryTask(retry.dataset.taskRetry);
    else if (remove) deleteTask(remove.dataset.taskDelete);
  });

  $("#translation-source-paper").addEventListener("change", () => {
    paperSourceWanted = $("#translation-source-paper").checked;
    syncPendingUI();
  });
  $("#translation-source-upload").addEventListener("change", () => {
    paperSourceWanted = !$("#translation-source-upload").checked;
    syncPendingUI();
  });
  $("#translation-page-range").addEventListener("change", (event) => {
    $("#translation-page-fields").hidden = !event.target.checked;
    syncPendingUI();
  });
  function clearUploadSelection(clearFile = true) {
    if (clearFile) $("#translation-file").value = "";
    invalidateUploadCache();
  }
  $("#translation-file").addEventListener("change", () => {
    // Selecting another file must not destroy the retained upload before
    // the new one is safely stored: if the new upload fails, or the user
    // switches back, the retained upload is still reusable and deletable.
    if (!uploadId) return;
    const expiry = uploadExpiresAt ? new Date(uploadExpiresAt).toLocaleString() : "保留期结束";
    status($("#translation-upload-state"),
      `已保留上传「${uploadName}」至 ${expiry}；提交同一文件将直接复用，提交其他文件成功后将替换它。`);
    $("#translation-upload-delete").hidden = false;
  });
  $("#services-connect-form").addEventListener("submit", (event) => {
    event.preventDefault();
    void connect();
  });
  for (const button of [$("#translation-btn"), $("#translation-mobile-btn")]) {
    button.addEventListener("click", (event) => open(null, event.currentTarget));
    button.disabled = false;
  }
  $("#services-disconnect").addEventListener("click", disconnect);
  $("#provider-check").addEventListener("click", checkProvider);
  $("#translation-submit").addEventListener("click", submitTask);
  historyMoreButton.addEventListener("click", () => loadOlderTasks());
  $("#translation-pending-abandon").addEventListener("click", async () => {
    if (!pendingSubmission || submissionInFlight) return;
    const value = pendingSubmission;
    pendingSubmission = null;
    await clearStoredPending(value.idempotency_key);
    syncPendingUI();
    taskError("");
    status($("#translation-submit-status"),
      "已放弃未确认提交的本机记录。若任务已在 Services 创建，它仍会继续运行，可在最近任务中查看或取消。");
  });
  $("#settings-clear-translations").addEventListener("click", async () => {
    const persisted = await clearSummaryTranslations();
    if (readerPaper) {
      document.dispatchEvent(new CustomEvent("acp:summary-translation-ready", {
        detail: { paperId: readerPaper.id, translation: null },
      }));
    }
    document.dispatchEvent(new CustomEvent("acp:summary-translations-cleared"));
    $("#translation-cache-status").textContent = persisted
      ? "本机摘要译文已清除。"
      : "已清除当前页面中的译文；浏览器存储不可写，刷新后旧缓存可能恢复。";
    announce(persisted ? "已清除本机摘要译文" : "本机存储不可写，已清除当前页面译文", persisted ? "" : "error");
  });
  $("#services-url").addEventListener("change", () => { if (connected) disconnect(); });
  $("#translation-upload-delete").addEventListener("click", async () => {
    const connection = connectionSnapshot();
    if (!connection || !uploadId) return;
    try {
      await requestService(connection, `/v1/uploads/${encodeURIComponent(uploadId)}`, {
        method: "DELETE",
      });
      if (!isCurrentConnection(connection)) return;
      clearUploadSelection();
      $("#translation-upload-state").textContent = "已删除上传文件。";
    } catch (error) {
      if (!isCurrentConnection(connection)) return;
      status($("#translation-upload-state"), errorMessage(error), "error");
    }
  });
  $("#translation-dialog").addEventListener("close", () => {
    if (connected) refreshRecentTasks();
  });
  document.addEventListener("acp:translate-open", (event) => open(event.detail?.paper, event.detail?.origin));
  document.addEventListener("acp:translate-summary", (event) => {
    void translateText(event.detail?.paper, event.detail?.origin);
  });
  document.addEventListener("acp:reader-paper-rendered", (event) => {
    readerPaper = event.detail?.paper || null;
    renderReaderTasks(readerPaper);
    const connection = connectionSnapshot();
    if (!connection || !readerPaper) return;
    const paper = readerPaper;
    void (async () => {
      await refreshRecentTasks(connection);
      await loadPaperTaskReferences(paper, connection);
    })();
  });
  // Polling pauses while hidden; returning or coming online resumes it.
  function resumeTaskPolling() {
    if (document.visibilityState === "hidden") return;
    const connection = connectionSnapshot();
    if (!connection) return;
    for (const task of tasks.values()) {
      if (isLiveTask(task)) pollTask(task.id, connection, true);
    }
    void refreshRecentTasks(connection);
  }
  document.addEventListener("visibilitychange", resumeTaskPolling);
  window.addEventListener("online", resumeTaskPolling);
  window.addEventListener("pagehide", () => {
    connectionController?.abort();
    connectionController = null;
    connected = false;
    serviceBase = "";
    serviceToken = "";
    serviceClientId = "";
    capabilities = null;
    pendingSubmission = null;
    $("#services-token").value = "";
    $("#provider-key").value = "";
  });

  // Adopt an unconfirmed submission left by a previous session or
  // another tab before any surface can offer a fresh submission.
  const storedPending = readStoredPending();
  if (storedPending) adoptStoredPending(storedPending);
  else syncPendingUI();

  renderTasks();
  return Object.freeze({
    open,
    getSummaryTranslation,
    summaryTranslations,
    summaryCacheCount,
    clearSummaryTranslations,
  });
}

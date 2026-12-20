// Local copy of ui.js fmt: the service client must stay importable
// without DOM globals so task-board behaviour is node-testable.
const fmt = (number) => Number(number).toLocaleString("en-US");

export class ApiError extends Error {
  constructor(code, message, status, usage = null) {
    super(message);
    this.code = code;
    this.status = status;
    this.usage = usage;
  }
}

export class NetworkFailure extends Error {}

export const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
export function serviceOrigin(value) {
  let url;
  try { url = new URL(value.trim()); }
  catch { throw new Error("请输入有效的 Services 地址。"); }
  // "localhost:8000" parses with scheme "localhost:"; without this check
  // it fell through to the credentials/path message below.
  if (!["http:", "https:"].includes(url.protocol)) {
    throw new Error("请输入有效的 Services 地址。");
  }
  if (url.username || url.password || url.search || url.hash || !["", "/"].includes(url.pathname)) {
    throw new Error("Services 地址只能填写站点根地址，不能在 URL 中放凭据或路径。");
  }
  if (url.protocol === "https:") return url.origin;
  if (url.protocol === "http:" && ["localhost", "127.0.0.1"].includes(url.hostname) && url.port === "8000") {
    return url.origin;
  }
  throw new Error("远程 Services 必须使用 HTTPS；HTTP 只允许本机 localhost:8000。");
}

export async function requestJSON(base, path, {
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


export function usageText(usage) {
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

// Pure validation of the provider form values: the workbench reads
// the DOM fields and passes raw strings in, so this stays
// node-testable and the service client needs no DOM globals.
export function providerSettings(capabilities, fields) {
  const key = fields.apiKey;
  const baseURL = fields.baseUrl.trim();
  const model = fields.model.trim();
  if (!key) throw new Error("请输入模型 API Key；本地模型也请填写服务接受的密钥值。");
  if (!baseURL || !model) throw new Error("请填写模型服务地址和模型名称。");
  let parsed;
  try { parsed = new URL(baseURL); }
  catch { throw new Error("模型服务地址无效。"); }
  if (!["http:", "https:"].includes(parsed.protocol) || parsed.username || parsed.password || parsed.search || parsed.hash) {
    throw new Error("模型服务地址必须使用 HTTP 或 HTTPS，且不能在 URL 中放凭据、查询参数或密钥。");
  }
  const number = (field, label, { optional = false, min = 1, max } = {}) => {
    const text = String(fields[field] ?? "").trim();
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
    timeout_seconds: number("timeout", "单次请求超时", { min: 5, max: 300 }),
    max_model_requests: number("maxRequests", "单任务请求上限", { min: 1, max: 10000 }),
    max_requests_per_minute: number("rpm", "每分钟请求数", { min: 1, max: 6000 }),
    max_tokens_per_minute: number("tpm", "每分钟 Token 上限", { optional: true, min: 128, max: 10000000 }),
    max_parallel_requests: number("parallel", "并发请求数", { min: 1, max: 16 }),
    max_prompt_tokens: number("maxPrompt", "输入 Token 上限", { min: 128, max: 5000000 }),
    max_completion_tokens: number("maxCompletion", "输出 Token 上限", { min: 128, max: 1000000 }),
    max_output_tokens_per_request: number("maxOutput", "单次输出 Token 上限", { min: 128, max: 16384 }),
  };
  // Declared protocol capability, never inferred from the model name.
  // Sent only when Services advertises the declaration, since a service
  // without it rejects unknown provider fields.
  if (capabilities?.translations?.reasoning_effort_declaration === true) {
    provider.supports_reasoning_effort = fields.reasoning;
  }
  const inputPrice = number("inputPrice", "输入 Token 价格", { optional: true, min: 0, max: 100000 });
  const outputPrice = number("outputPrice", "输出 Token 价格", { optional: true, min: 0, max: 100000 });
  const maxCost = number("maxCost", "最高估算费用", { optional: true, min: 0.000001, max: 10000 });
  if (inputPrice != null) provider.input_usd_per_million_tokens = inputPrice;
  if (outputPrice != null) provider.output_usd_per_million_tokens = outputPrice;
  if (maxCost != null) {
    if (inputPrice == null || outputPrice == null) throw new Error("设置最高费用前，请同时填写输入和输出 Token 价格。");
    provider.max_cost_usd = maxCost;
  }
  return provider;
}

export const isLiveTask = (task) => ["queued", "running"].includes(task?.status);

export function taskLabel(value) {
  return ({
    queued: "排队中",
    running: "处理中",
    succeeded: "已完成",
    failed: "失败",
    cancelled: "已取消",
    expired: "已过期",
  })[value] || "状态未知";
}

// Services reports BabelDOC's English stage names verbatim. Present the
// stage in the interface language; an unrecognized stage is still just
// "processing" — the raw engine string is not user information.
export function stageLabel(value) {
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
  ARTIFACT_MISSING: "产物文件已不存在，请重新提交翻译。",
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

export function serviceErrorText(code, message) {
  const text = SERVICE_ERROR_TEXT[code];
  if (text) return `${text}（${code}）`;
  return message ? `${code}：${message}` : code;
}

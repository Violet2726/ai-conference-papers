import { $, announce, openDialog } from "./ui.js";
import { cleanLatex, renderRichText } from "../paper-format.js";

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
const escapeHTML = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[char]));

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

function usageText(usage) {
  if (!usage) return "用量未知。";
  const requests = `${usage.model_requests ?? 0} 次请求`;
  if (usage.status === "unknown") return `${requests}；供应商未返回完整用量。`;
  const prompt = usage.prompt_tokens == null ? "未知" : usage.prompt_tokens.toLocaleString("en-US");
  const completion = usage.completion_tokens == null ? "未知" : usage.completion_tokens.toLocaleString("en-US");
  let value = `${requests}；输入 ${prompt}、输出 ${completion} tokens`;
  if (usage.status === "partial") value += `；另有 ${usage.unreported_requests ?? 0} 次用量未报告`;
  if (usage.estimated_cost_usd != null) value += `；估算 $${usage.estimated_cost_usd}`;
  return value + "。";
}

function providerSettings() {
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
    timeout_seconds: 90,
    max_model_requests: number("#provider-max-requests", "单任务请求上限", { min: 1, max: 10000 }),
    max_requests_per_minute: number("#provider-rpm", "每分钟请求数", { min: 1, max: 6000 }),
    max_tokens_per_minute: number("#provider-tpm", "每分钟 Token 上限", { optional: true, min: 128, max: 10000000 }),
    max_parallel_requests: number("#provider-parallel", "并发请求数", { min: 1, max: 16 }),
    max_prompt_tokens: number("#provider-max-prompt", "输入 Token 上限", { min: 128, max: 5000000 }),
    max_completion_tokens: number("#provider-max-completion", "输出 Token 上限", { min: 128, max: 1000000 }),
    max_output_tokens_per_request: number("#provider-max-output", "单次输出 Token 上限", { min: 128, max: 16384 }),
  };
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

export function createTranslation() {
  const dialog = $("#translation-dialog");
  const context = $("#translation-paper-context");
  const servicesStatus = $("#services-status");
  const connectButton = $("#services-connect");
  const disconnectButton = $("#services-disconnect");
  const servicesDetails = $("#services-connection-details");
  const servicesSummary = $("#services-connection-summary");
  const modelSettings = $("#model-settings-details");
  const workbench = $("#translation-workbench");
  const taskList = $("#translation-tasks");
  const taskSection = $("#translation-tasks-section");
  let activePaper = null;
  let paperGeneration = 0;
  let textRequestGeneration = 0;
  let textBusy = false;
  let serviceBase = "";
  let serviceToken = "";
  let serviceClientId = "";
  let capabilities = null;
  let frontendVersion = null;
  let connected = false;
  let connectionGeneration = 0;
  let connectionController = null;
  let uploadId = "";
  let uploadFingerprint = "";
  let uploadRequestFingerprint = "";
  let uploadIdempotencyKey = "";
  let pendingSubmission = null;
  const tasks = new Map();
  const polling = new Set();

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

  function paperSourceMessage() {
    const radio = $("#translation-source-paper");
    const message = $("#translation-paper-source");
    if (!activePaper) {
      radio.disabled = true;
      message.textContent = "请先在论文阅读器中打开一篇论文，或选择上传 PDF。";
      return;
    }
    const hasPdf = Boolean(activePaper.pdf_url);
    const currentDigest = frontendVersion?.manifest_sha256;
    const serviceDigest = capabilities?.source_options?.manifest_sha256;
    const sameData = Boolean(currentDigest && currentDigest === serviceDigest);
    radio.disabled = !hasPdf || !sameData;
    if (!hasPdf) message.textContent = "此论文没有可用的 PDF 下载地址，请上传已取得的 PDF。";
    else if (!sameData) message.textContent = "前端与 Services 的论文数据版本不同。可上传 PDF 继续，或先更新 Services 数据 pin。";
    else message.textContent = `${activePaper.title} · ${activePaper.id}`;
  }

  function open(paper, origin) {
    const nextPaper = paper || null;
    if (pendingSubmission && pendingSubmission.paper?.id !== nextPaper?.id) {
      $("#translation-task-error").textContent = "上一项任务的提交结果尚未确认。先连接原 Services 查看最近任务，或在原论文中重试同一请求。";
      $("#translation-task-error").hidden = false;
      openDialog(dialog, origin || document.activeElement);
      return;
    }
    if (activePaper?.id !== nextPaper?.id) paperGeneration++;
    activePaper = nextPaper;
    $("#translation-text-section").hidden = !activePaper;
    context.textContent = activePaper ? cleanLatex(activePaper.title) : "上传 PDF 或从当前论文开始";
    paperSourceMessage();
    $("#translation-source-paper").checked = Boolean(activePaper?.pdf_url && !$("#translation-source-paper").disabled);
    $("#translation-source-upload").checked = !$("#translation-source-paper").checked;
    $("#translation-source-upload").disabled = false;
    $("#translation-file").disabled = !$("#translation-source-upload").checked;
    $("#translate-text").disabled = !activePaper?.title || textBusy;
    $("#translation-text-output").hidden = true;
    $("#translation-source-title").innerHTML = "";
    $("#translation-source-abstract").innerHTML = "";
    $("#translation-text-title").innerHTML = "";
    $("#translation-text-abstract").innerHTML = "";
    $("#translation-text-usage").textContent = "";
    if (textBusy) status($("#provider-status"), "上一论文的摘要翻译仍在处理；完成后可继续。", "");
    $("#translation-task-error").hidden = true;
    $("#translation-page-fields").hidden = !$("#translation-page-range").checked;
    openDialog(dialog, origin || document.activeElement);
    if (connected) refreshRecentTasks();
  }

  function renderTask(task) {
    const percent = Math.max(0, Math.min(100, Number(task.progress?.percent || 0)));
    const sourceName = task.source?.paper_id || task.source?.file_name || "上传的 PDF";
    const range = task.requested_page_range
      ? `第 ${task.requested_page_range.start}–${task.requested_page_range.end} 页`
      : "全文";
    const updated = task.updated_at ? new Date(task.updated_at).toLocaleString() : "";
    const error = task.error
      ? `<p class="notice error">${escapeHTML(task.error.code)}：${escapeHTML(task.error.message)}</p>`
      : "";
    const completedPages = task.progress?.page_count;
    const progressStage = task.status === "succeeded" && completedPages
      ? "全部页面已完成"
      : task.progress?.stage;
    const progress = [progressStage, completedPages
      ? `第 ${task.status === "succeeded" ? completedPages : task.progress.page || 0} / ${completedPages} 页`
      : `${percent.toFixed(0)}%`].filter(Boolean).join(" · ");
    const usage = usageText(task.usage);
    const actions = [];
    if (["queued", "running"].includes(task.status)) {
      actions.push(`<button class="btn" type="button" data-task-cancel="${escapeHTML(task.id)}">取消</button>`);
      actions.push(`<button class="btn" type="button" data-task-refresh="${escapeHTML(task.id)}">刷新进度</button>`);
    }
    if (task.status === "succeeded") {
      for (const output of task.outputs || []) {
        actions.push(`<button class="btn" type="button" data-task-download="${escapeHTML(task.id)}" data-kind="${escapeHTML(output)}">下载${output === "bilingual" ? "双语" : "中文"} PDF</button>`);
      }
      actions.push(`<p class="muted">${task.pdf_validation_status === "passed" ? "PDF 结构与请求页数检查通过。" : "PDF 自动检查未通过。"} 语义忠实度尚未验证，请对照原文审阅。</p>`);
    }
    if (!["queued", "running"].includes(task.status)) {
      actions.push(`<button class="btn quiet" type="button" data-task-delete="${escapeHTML(task.id)}">删除任务文件</button>`);
    }
    return `<article class="translation-task" data-task="${escapeHTML(task.id)}">
      <div class="translation-heading"><h4>${escapeHTML(sourceName)} · ${escapeHTML(range)}</h4><span>${escapeHTML(taskLabel(task.status))}</span></div>
      <div class="translation-task-progress" role="progressbar" aria-label="翻译进度" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent.toFixed(0)}"><span style="width:${percent}%"></span></div>
      <p class="muted">${escapeHTML(progress)}${updated ? ` · ${escapeHTML(updated)}` : ""}</p>
      <p class="muted">${escapeHTML(usage)}</p>${error}
      <div class="translation-task-actions">${actions.join("")}</div>
    </article>`;
  }

  function renderTasks() {
    const recent = [...tasks.values()]
      .sort((a, b) => String(b.updated_at).localeCompare(String(a.updated_at)))
      .map(renderTask);
    taskList.innerHTML = recent.join("");
    taskSection.hidden = recent.length === 0;
  }

  function storeTask(task, connection) {
    if (!isCurrentConnection(connection) || !task?.id) return;
    tasks.set(task.id, task);
    renderTasks();
    if (["queued", "running"].includes(task.status)) pollTask(task.id, connection);
  }

  async function refreshRecentTasks(connection = connectionSnapshot()) {
    if (!isCurrentConnection(connection)) return;
    try {
      const recent = await requestService(connection, "/v1/translations?limit=20");
      if (!isCurrentConnection(connection)) return;
      for (const task of recent || []) tasks.set(task.id, task);
      renderTasks();
      for (const task of recent || []) {
        if (["queued", "running"].includes(task.status)) pollTask(task.id, connection);
      }
    } catch (error) {
      if (!isCurrentConnection(connection)) return;
      status(servicesStatus, errorMessage(error), "error");
    }
  }

  function errorMessage(error) {
    if (error instanceof ApiError) {
      const message = error.code === "PAPER_SNAPSHOT_MISMATCH"
        ? "论文数据版本不一致。更新 Services 的 data-version.json，或改用上传的 PDF。"
        : error.code === "PROVIDER_RATE_LIMITED"
          ? "模型服务正在限流，请等待后重试。"
          : error.code === "QUEUE_FULL" || error.code === "CLIENT_JOB_LIMIT"
            ? "服务队列已满，稍后再试。"
            : error.code === "PROVIDER_TIMEOUT"
              ? "模型请求超时；服务商可能已处理请求。核对用量后再决定是否重试。"
              : `${error.code}：${error.message}`;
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

  async function pollTask(id, connection = connectionSnapshot()) {
    if (!isCurrentConnection(connection)) return;
    const pollId = `${connection.generation}:${id}`;
    if (polling.has(pollId)) return;
    polling.add(pollId);
    let waitMs = 1000;
    let failures = 0;
    try {
      while (isCurrentConnection(connection) && dialog.open) {
        await delay(waitMs);
        if (!isCurrentConnection(connection) || !dialog.open) break;
        try {
          const task = await requestService(connection, `/v1/translations/${encodeURIComponent(id)}`);
          if (!isCurrentConnection(connection)) break;
          tasks.set(id, task);
          renderTasks();
          failures = 0;
          if (!["queued", "running"].includes(task.status)) break;
          waitMs = 1500;
        } catch (error) {
          if (!isCurrentConnection(connection)) break;
          failures++;
          if (failures >= 6) {
            const task = tasks.get(id);
            if (task) {
              task._reconnect_needed = true;
              tasks.set(id, task);
              renderTasks();
            }
            status(servicesStatus, "任务仍在服务端运行；连接恢复后可刷新进度。", "error");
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
      if (!nextCapabilities.service?.ready) {
        const checks = ["database", "engine", "worker", "assets"]
          .filter((name) => nextCapabilities.service?.[name] === false);
        throw new Error(`Services 尚未就绪${checks.length ? `（${checks.join("、")} 检查未通过）` : ""}。`);
      }
      const readiness = await requestJSON(base, "/readyz", { signal: controller.signal });
      if (generation !== connectionGeneration) return;
      if (readiness.status !== "ready" || !nextCapabilities.service?.ready) {
        throw new Error("Services 尚未就绪。请检查 PDF 引擎、数据源和清理任务状态。");
      }
      const session = await requestJSON(base, "/v1/session", { token, signal: controller.signal });
      if (generation !== connectionGeneration) return;
      serviceBase = base;
      serviceToken = token;
      serviceClientId = session.client_id;
      capabilities = nextCapabilities;
      connected = true;
      workbench.hidden = false;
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
        `已连接：${session.label}${sameData ? " · 论文数据一致" : " · 论文数据版本不同"}`,
        "success",
      );
      if (pendingSubmission && (
        pendingSubmission.serviceBase !== base || pendingSubmission.serviceClientId !== session.client_id
      )) {
        $("#translation-task-error").textContent = "有一项未确认任务属于原 Services 身份。请连接原地址和客户端令牌；当前任务不会发送到其他身份。";
        $("#translation-task-error").hidden = false;
      }
      paperSourceMessage();
      await refreshRecentTasks();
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
    const modelRequestWasPending = textBusy;
    connectionGeneration++;
    connectionController?.abort();
    connectionController = null;
    connected = false;
    serviceBase = "";
    serviceToken = "";
    serviceClientId = "";
    capabilities = null;
    uploadId = "";
    uploadFingerprint = "";
    uploadRequestFingerprint = "";
    uploadIdempotencyKey = "";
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
    modelSettings.open = true;
    $("#translation-file").value = "";
    $("#translation-file").disabled = true;
    $("#translation-submit").disabled = false;
    $("#translation-submit").textContent = pendingSubmission ? "重试同一任务提交" : $("#translation-page-range").checked ? "试译所选页" : "开始全文翻译";
    $("#translation-upload-state").textContent = "";
    $("#translation-upload-delete").hidden = true;
    workbench.hidden = true;
    connectButton.hidden = false;
    disconnectButton.hidden = true;
    servicesDetails.open = true;
    servicesSummary.textContent = "连接自部署服务";
    tasks.clear();
    renderTasks();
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
        body: { provider: providerSettings(), target_language: "zh-CN" },
        timeout: null,
      });
      if (!isCurrentConnection(connection)) return;
      status(indicator, `模型可用 · ${usageText(result.usage)}`, "success");
      modelSettings.open = false;
    } catch (error) {
      if (!isCurrentConnection(connection)) return;
      status(indicator, modelRequestErrorMessage(error), "error");
      modelSettings.open = true;
    } finally {
      if (isCurrentConnection(connection)) button.disabled = false;
    }
  }

  async function translateText() {
    const button = $("#translate-text");
    const indicator = $("#provider-status");
    const connection = connectionSnapshot();
    if (!connection || !activePaper || textBusy) return;
    if (!$("#translation-text-rights").checked) {
      status(indicator, "请先确认你有权提交标题与摘要。", "error");
      return;
    }
    const paper = activePaper;
    const requestGeneration = ++textRequestGeneration;
    const requestPaperGeneration = paperGeneration;
    textBusy = true;
    button.disabled = true;
    status(indicator, "正在翻译标题与摘要…");
    try {
      const result = await requestService(connection, "/v1/translations/text", {
        method: "POST",
        body: {
          provider: providerSettings(),
          title: paper.title,
          abstract: paper.abstract || "",
          target_language: "zh-CN",
          rights_confirmed: true,
        },
        timeout: null,
      });
      if (!isCurrentConnection(connection) || requestPaperGeneration !== paperGeneration) return;
      $("#translation-source-title").innerHTML = renderRichText(paper.title, "", false);
      $("#translation-source-abstract").innerHTML = renderRichText(paper.abstract || "", "", false);
      $("#translation-text-title").innerHTML = renderRichText(result.title, "", false);
      $("#translation-text-abstract").innerHTML = renderRichText(result.abstract, "", false);
      $("#translation-text-usage").textContent = `自动完整性检查通过；语义忠实度需人工核对。${usageText(result.usage)}`;
      $("#translation-text-output").hidden = false;
      modelSettings.open = false;
      status(indicator, "标题与摘要已翻译。", "success");
    } catch (error) {
      if (!isCurrentConnection(connection) || requestPaperGeneration !== paperGeneration) return;
      status(indicator, modelRequestErrorMessage(error), "error");
    } finally {
      if (requestGeneration === textRequestGeneration) {
        textBusy = false;
        button.disabled = !activePaper?.title;
        if (isCurrentConnection(connection) && requestPaperGeneration !== paperGeneration) {
          status(indicator, "上一论文请求已结束；可翻译当前论文。", "");
        }
      }
    }
  }

  async function uploadSelectedFile(file, connection, submission) {
    if (!file || file.type !== "application/pdf" && !file.name.toLowerCase().endsWith(".pdf")) {
      throw new Error("请选择 PDF 文件。");
    }
    if (!isCurrentConnection(connection)) throw new NetworkFailure("Services 连接已断开。");
    const maxBytes = connection.capabilities?.limits?.max_pdf_bytes;
    if (maxBytes && file.size > maxBytes) throw new Error(`PDF 超过服务的 ${Math.floor(maxBytes / 1024 / 1024)} MB 限制。`);
    const fingerprint = `${file.name}\0${file.size}\0${file.lastModified}`;
    if (uploadId && uploadFingerprint === fingerprint) return uploadId;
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
    const result = await requestService(connection, "/v1/uploads", {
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
    if (!isCurrentConnection(connection)) throw new NetworkFailure("Services 连接已断开。");
    uploadId = result.upload_id;
    uploadFingerprint = fingerprint;
    status($("#translation-upload-state"), `已上传 · ${result.bytes.toLocaleString("en-US")} bytes · 24 小时后过期。`);
    $("#translation-upload-delete").hidden = false;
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
      provider: providerSettings(),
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
      $("#translation-task-error").textContent = "未确认任务属于原 Services 身份。请连接原地址和客户端令牌；不会把任务或上传文件发送到其他身份。";
      $("#translation-task-error").hidden = false;
      return;
    }
    if (value.needsProviderKey) {
      const key = $("#provider-key").value;
      if (!key) {
        $("#translation-task-error").textContent = "请重新输入模型 API Key，再使用同一请求标识重试。";
        $("#translation-task-error").hidden = false;
        return;
      }
      value.provider.api_key = key;
      value.needsProviderKey = false;
    }
    button.disabled = true;
    $("#translation-file").disabled = true;
    status(indicator, "正在提交翻译任务…");
    $("#translation-task-error").hidden = true;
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
        if (value.file) value.uploadId = await uploadSelectedFile(value.file, connection, value);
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
      storeTask(task, connection);
      status(
        indicator,
        "任务已提交；可安全关闭此窗口，服务会继续运行。",
        "success",
      );
    } catch (error) {
      if (!isCurrentConnection(connection)) return;
      const uploadInProgress = error instanceof ApiError && error.code === "UPLOAD_IN_PROGRESS";
      const isKnownResponse = error instanceof ApiError && !uploadInProgress;
      if (isKnownResponse && pendingSubmission === value) pendingSubmission = null;
      const message = uploadInProgress
        ? "PDF 上传仍在服务端接收中；重试会沿用同一上传标识。"
        : isKnownResponse
          ? errorMessage(error)
          : `${errorMessage(error)} 重试会沿用同一请求标识。`;
      $("#translation-task-error").textContent = message;
      $("#translation-task-error").hidden = false;
      status(indicator, isKnownResponse ? "任务未提交。" : "提交结果未知，可重试或查看最近任务。", "error");
    } finally {
      if (isCurrentConnection(connection)) {
        button.disabled = false;
        button.textContent = pendingSubmission ? "重试同一任务提交" : $("#translation-page-range").checked ? "试译所选页" : "开始全文翻译";
        $("#translation-file").disabled = Boolean(pendingSubmission) || !$("#translation-source-upload").checked;
      }
    }
  }

  async function submitTask() {
    if (pendingSubmission && pendingSubmission.paper?.id !== activePaper?.id) {
      $("#translation-task-error").textContent = "上一项任务的提交结果尚未确认。请先重试同一请求或连接原 Services 查看最近任务。";
      $("#translation-task-error").hidden = false;
      return;
    }
    if (!pendingSubmission) {
      try {
        pendingSubmission = {
          ...buildSubmission(),
          paper: activePaper,
          serviceBase,
          serviceClientId,
        };
      } catch (error) {
        $("#translation-task-error").textContent = error.message;
        $("#translation-task-error").hidden = false;
        return;
      }
    }
    await submitPending();
  }

  async function cancelTask(id) {
    const task = tasks.get(id);
    const connection = connectionSnapshot();
    if (!task || !connection) return;
    try {
      storeTask(await requestService(connection, `/v1/translations/${encodeURIComponent(id)}/cancel`, {
        method: "POST",
      }), connection);
    } catch (error) {
      if (!isCurrentConnection(connection)) return;
      status(servicesStatus, errorMessage(error), "error");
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
      renderTasks();
    } catch (error) {
      if (!isCurrentConnection(connection)) return;
      status(servicesStatus, errorMessage(error), "error");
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
      link.download = `translation_${id.slice(0, 8)}_${kind}.pdf`;
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(objectURL), 1000);
    } catch (error) {
      if (!isCurrentConnection(connection)) return;
      status(servicesStatus, errorMessage(error), "error");
    }
  }

  taskList.addEventListener("click", (event) => {
    const cancel = event.target.closest("[data-task-cancel]");
    const refresh = event.target.closest("[data-task-refresh]");
    const download = event.target.closest("[data-task-download]");
    const remove = event.target.closest("[data-task-delete]");
    if (cancel) cancelTask(cancel.dataset.taskCancel);
    else if (refresh) pollTask(refresh.dataset.taskRefresh);
    else if (download) downloadTask(download.dataset.taskDownload, download.dataset.kind);
    else if (remove) deleteTask(remove.dataset.taskDelete);
  });

  $("#translation-source-paper").addEventListener("change", () => {
    $("#translation-file").disabled = $("#translation-source-paper").checked;
  });
  $("#translation-source-upload").addEventListener("change", () => {
    $("#translation-file").disabled = !$("#translation-source-upload").checked;
  });
  $("#translation-page-range").addEventListener("change", (event) => {
    $("#translation-page-fields").hidden = !event.target.checked;
    $("#translation-submit").textContent = event.target.checked ? "试译所选页" : "开始全文翻译";
  });
  $("#translation-file").addEventListener("change", () => {
    uploadId = "";
    uploadFingerprint = "";
    uploadRequestFingerprint = "";
    uploadIdempotencyKey = "";
    $("#translation-upload-state").textContent = "";
    $("#translation-upload-delete").hidden = true;
  });
  $("#services-connect").addEventListener("click", connect);
  for (const button of [$("#translation-btn"), $("#translation-mobile-btn")]) {
    button.addEventListener("click", (event) => open(null, event.currentTarget));
    button.disabled = false;
  }
  $("#services-disconnect").addEventListener("click", disconnect);
  $("#provider-check").addEventListener("click", checkProvider);
  $("#translate-text").addEventListener("click", translateText);
  $("#translation-submit").addEventListener("click", submitTask);
  $("#services-url").addEventListener("change", () => { if (connected) disconnect(); });
  $("#translation-upload-delete").addEventListener("click", async () => {
    const connection = connectionSnapshot();
    if (!connection || !uploadId) return;
    try {
      await requestService(connection, `/v1/uploads/${encodeURIComponent(uploadId)}`, {
        method: "DELETE",
      });
      if (!isCurrentConnection(connection)) return;
      uploadId = "";
      uploadFingerprint = "";
      uploadRequestFingerprint = "";
      uploadIdempotencyKey = "";
      $("#translation-file").value = "";
      $("#translation-upload-state").textContent = "已删除上传文件。";
      $("#translation-upload-delete").hidden = true;
    } catch (error) {
      if (!isCurrentConnection(connection)) return;
      status($("#translation-upload-state"), errorMessage(error), "error");
    }
  });
  $("#translation-dialog").addEventListener("close", () => {
    if (connected) refreshRecentTasks();
  });
  document.addEventListener("acp:translate-open", (event) => open(event.detail?.paper, event.detail?.origin));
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

  renderTasks();
  return Object.freeze({ open });
}

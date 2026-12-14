import { $, announce, fmt, openDialog } from "./ui.js";
import { cleanLatex } from "../paper-format.js";
import { createSummaryCache } from "./summary-cache.js";
import { createPendingStore } from "./pending-submission.js";
import { createTaskBoard } from "./task-board.js";
import { createServiceConnection } from "./service-connection.js";
import { createUploadCache } from "./upload-cache.js";
import { createSubmission } from "./submission.js";
import {
  ApiError, NetworkFailure, providerSettings, requestJSON,
  serviceErrorText, serviceOrigin, usageText,
} from "./translation-service.js";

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

// The provider form lives in the workbench DOM; providerSettings
// itself is pure validation over these raw field values.
function readProviderSettings(capabilities) {
  const value = (selector) => $(selector).value;
  return providerSettings(capabilities, {
    apiKey: value("#provider-key"),
    baseUrl: value("#provider-url"),
    model: value("#provider-model"),
    timeout: value("#provider-timeout"),
    maxRequests: value("#provider-max-requests"),
    rpm: value("#provider-rpm"),
    tpm: value("#provider-tpm"),
    parallel: value("#provider-parallel"),
    maxPrompt: value("#provider-max-prompt"),
    maxCompletion: value("#provider-max-completion"),
    maxOutput: value("#provider-max-output"),
    reasoning: $("#provider-reasoning").checked,
    inputPrice: value("#provider-input-price"),
    outputPrice: value("#provider-output-price"),
    maxCost: value("#provider-max-cost"),
  });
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
  let frontendVersion = null;
  // Connection state and its race guards live in service-connection.js;
  // this closure owns the form UI around it.
  const link = createServiceConnection({ requestJSON });
  // Retained-upload state and its idempotency identity live in
  // upload-cache.js; this closure injects the connection and the
  // two display elements it reports through.
  const uploads = createUploadCache({
    link, ApiError, NetworkFailure, fmt,
    onState: (text) => status($("#translation-upload-state"), text),
    onDeleteVisible: (visible) => { $("#translation-upload-delete").hidden = !visible; },
  });
  const pendingStore = createPendingStore({ store });
  const summaryCache = createSummaryCache({ store, usageText });
  const pendingSummaryTranslations = new Map();
  // Task state, history, polling, and cards live in task-board.js;
  // this closure owns the connection and injects it.
  const board = createTaskBoard({
    taskList, taskSection, historyMoreButton, servicesStatus,
    link,
    getFrontendVersion: () => frontendVersion,
    getReaderPaper: () => readerPaper,
    isConnected: () => link.connected,
    getCapabilities: () => link.capabilities,
    errorMessage,
    status,
    announce,
  });

  // The live submission and its paid-task identity live in
  // submission.js; this closure injects the form readers and the
  // display callbacks around it.
  const submission = createSubmission({
    link, pendingStore, uploads, store, ApiError,
    providerSettings: readProviderSettings, errorMessage, taskError, status,
    elements: {
      submitButton: $("#translation-submit"),
      abandonButton: $("#translation-pending-abandon"),
      fileInput: $("#translation-file"),
      pageRangeToggle: $("#translation-page-range"),
      sourceUploadRadio: $("#translation-source-upload"),
      submitStatus: $("#translation-submit-status"),
    },
    pdfAvailable,
    getActivePaper: () => activePaper,
    getFrontendVersion: () => frontendVersion,
    readForm: () => {
      const outputs = [];
      if ($("#translation-output-bilingual").checked) outputs.push("bilingual");
      if ($("#translation-output-monolingual").checked) outputs.push("monolingual");
      return {
        rights: $("#translation-rights").checked,
        outputs,
        pageRange: $("#translation-page-range").checked,
        startPage: $("#translation-start-page").value,
        endPage: $("#translation-end-page").value,
        sourceType: $("#translation-source-upload").checked ? "upload" : "paper",
        file: $("#translation-file").files[0] || null,
      };
    },
    getProviderKey: () => $("#provider-key").value,
    getSelectedFile: () => $("#translation-file").files[0] || null,
    onAdopt: (pending) => {
      paperSourceWanted = pending.sourceType === "paper";
      $("#translation-source-paper").checked = paperSourceWanted;
      $("#translation-source-upload").checked = !paperSourceWanted;
    },
    onSubmitted: (task, value, connection) => {
      board.store(task, connection);
      status(
        $("#translation-submit-status"),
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
    },
  });

  async function getFrontendVersion() {
    if (frontendVersion) return frontendVersion;
    const response = await fetch("data-version.json", { cache: "no-store" });
    if (!response.ok) throw new Error("无法读取当前论文数据版本。");
    frontendVersion = await response.json();
    return frontendVersion;
  }

  const connectionSnapshot = link.snapshot;
  const isCurrentConnection = link.isCurrent;
  const requestService = link.request;

  window.addEventListener("storage", (event) => {
    if (!store) return;
    if (event.key === store.keys.translationPending) {
      // Another tab created, confirmed, or abandoned an unconfirmed
      // submission. Adopt a foreign record instead of minting a second
      // key here; drop ours when the other tab resolved it. A submission
      // in flight in this tab owns its outcome and is left alone.
      if (store.isTemporary(event.key) || submission.inFlight) return;
      store.forget(store.keys.translationPending);
      const record = pendingStore.read();
      if (!record) {
        if (submission.pending) {
          submission.drop();
          status($("#translation-submit-status"),
            "另一标签页已确认或放弃该未确认提交；如任务已创建，可在最近任务中查看。");
        }
      } else if (record.idempotency_key !== submission.pending?.idempotency_key) {
        submission.adopt(record);
        status($("#translation-submit-status"),
          `另一标签页有一项未确认提交：${pendingStore.description(record)}。重试将沿用同一请求标识，不会重复创建任务。`,
          "error");
      }
      return;
    }
    summaryCache.onRemoteChange(event);
  });

  // The service task record is the only authority for which paper a
  // task belongs to: paper-source tasks carry paper_id, uploads from
  // a reader page carry reader_paper_id. No browser-local task
  // references are kept or recovered.
  function applySourceSelection() {
    const paper = $("#translation-source-paper");
    paper.checked = paperSourceWanted && !paper.disabled;
    $("#translation-source-upload").checked = !paper.checked;
    submission.syncUI();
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
    const serviceDigest = link.capabilities?.source_options?.manifest_sha256;
    const sameData = Boolean(currentDigest && currentDigest === serviceDigest);
    radio.disabled = !hasPdf || !sameData || !pdfAvailable();
    if (!pdfAvailable()) message.textContent = "PDF 翻译当前不可用；标题与摘要翻译可在论文阅读页使用。";
    else if (!hasPdf) message.textContent = "此论文没有可用的 PDF 下载地址，请上传已取得的 PDF。";
    else if (!link.connected) message.textContent = "连接 Services 后将下载当前论文的 PDF 原文。";
    else if (!sameData) message.textContent = "前端与 Services 的论文数据版本不同。可上传 PDF 继续，或先更新 Services 数据 pin。";
    else message.textContent = "将下载当前论文的 PDF 原文。";
    applySourceSelection();
  }

  // Capabilities are granular: a service whose PDF engine is down still
  // translates titles and abstracts (translations.title_abstract), and
  // says so. Connection and the PDF section follow that split instead of
  // treating overall readiness as all-or-nothing.
  function pdfAvailable() {
    return link.pdfAvailable;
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
    if (submission.pending && submission.pending.paper?.id !== nextPaper?.id) {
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
    if (link.connected) board.refreshRecent();
    else if (servicesDetails.open && matchMedia("(pointer: fine)").matches) {
      const urlField = $("#services-url");
      (urlField.value.trim() ? $("#services-token") : urlField).focus({ preventScroll: true });
    }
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

  // Guards the form UI against a superseded connect attempt: only
  // the latest attempt may touch buttons, fields, or status lines.
  let connectAttempt = 0;

  async function connect() {
    if (connectButton.disabled) return;
    const urlField = $("#services-url");
    const tokenField = $("#services-token");
    const attempt = ++connectAttempt;
    connectButton.disabled = true;
    urlField.disabled = true;
    tokenField.disabled = true;
    status(servicesStatus, "正在连接服务…");
    try {
      const base = serviceOrigin(urlField.value);
      const token = tokenField.value.trim();
      if (!token) throw new Error("请输入 Services 客户端令牌。");
      const currentVersion = await getFrontendVersion();
      if (attempt !== connectAttempt) return;
      const result = await link.connect(base, token);
      if (!result || attempt !== connectAttempt) return;
      const { session } = result;
      workbench.hidden = false;
      board.forgetRefreshThrottle();
      $("#translation-file").disabled = !$("#translation-source-upload").checked;
      urlField.disabled = true;
      tokenField.disabled = true;
      connectButton.hidden = true;
      disconnectButton.hidden = false;
      servicesDetails.open = false;
      servicesSummary.textContent = "更改服务连接";
      const sameData = currentVersion.manifest_sha256 === link.capabilities.source_options?.manifest_sha256;
      status(
        servicesStatus,
        `已连接：${session.label}${sameData ? " · 论文数据一致" : " · 论文数据版本不同"}${pdfAvailable() ? "" : " · PDF 翻译不可用，标题与摘要翻译可用"}`,
        "success",
      );
      if (!submission.pending) {
        // A submission left unconfirmed by a closed tab, a reload, or
        // another tab is adopted here, before any new key can be minted.
        if (!store?.isTemporary(store.keys.translationPending)) {
          store?.forget(store.keys.translationPending);
        }
        const record = pendingStore.read();
        if (record) submission.adopt(record);
      }
      if (submission.pending && (
        submission.pending.serviceBase !== base || submission.pending.serviceClientId !== session.client_id
      )) {
        taskError("有一项未确认任务属于原 Services 身份。请连接原地址和客户端令牌；当前任务不会发送到其他身份。");
      } else if (submission.pending?.needsProviderKey) {
        status($("#translation-submit-status"),
          `已恢复未确认提交：${pendingStore.description(submission.pending)}。重新输入模型 API Key 后重试同一任务，不会重复创建。${pendingStore.needsFile(submission.pending) ? `请重新选择同一文件「${submission.pending.fileName || "PDF"}」。` : ""}`,
          "error");
      }
      submission.syncUI();
      paperSourceMessage();
      applyPdfAvailability();
      await board.refreshRecent();
      if (readerPaper) await board.loadPaper(readerPaper, connectionSnapshot());
    } catch (error) {
      if (attempt !== connectAttempt) return;
      workbench.hidden = true;
      servicesDetails.open = true;
      servicesSummary.textContent = "连接自部署服务";
      status(servicesStatus, errorMessage(error), "error");
    } finally {
      if (attempt === connectAttempt) {
        connectButton.disabled = false;
        if (!link.connected) {
          urlField.disabled = false;
          tokenField.disabled = false;
        }
      }
    }
  }

  function disconnect() {
    const hasPendingSubmission = Boolean(submission.pending);
    const modelRequestWasPending = pendingSummaryTranslations.size > 0;
    connectAttempt++;
    link.disconnect();
    clearUploadSelection();
    submission.prepareDisconnect();
    $("#services-token").value = "";
    $("#services-token").disabled = false;
    $("#services-url").disabled = false;
    $("#provider-key").value = "";
    $("#provider-check").disabled = false;
    $("#translation-file").disabled = true;
    $("#translation-submit").disabled = false;
    $("#translation-pdf-unavailable").hidden = true;
    submission.syncUI();
    workbench.hidden = true;
    connectButton.hidden = false;
    disconnectButton.hidden = true;
    servicesDetails.open = true;
    servicesSummary.textContent = "连接自部署服务";
    board.reset();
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
        body: { provider: readProviderSettings(connection.capabilities), target_language: "zh-CN" },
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
    if (!link.connected) {
      summaryState(paper, "先连接你管理的翻译服务并配置模型，再回到这里开始翻译。", { error: true });
      open(paper, origin);
      return;
    }
    let provider;
    try { provider = readProviderSettings(link.capabilities); }
    catch (error) {
      open(paper, origin);
      status($("#provider-status"), error.message, "error");
      summaryState(paper, "请完成模型设置，再回到这里开始翻译。", { error: true });
      return;
    }
    const connection = connectionSnapshot();
    if (!connection) return;
    let fingerprints;
    try { fingerprints = await summaryCache.fingerprints(paper); }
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
        const entry = await summaryCache.save(paper, fingerprints, result);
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
    const task = board.get(id);
    if (!task) return;
    const paper = [readerPaper, activePaper].find((item) => board.belongsToPaper(task, item)) || null;
    open(paper, document.activeElement);
    if (submission.pending) return;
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
    const retainedReusable = upload && uploads.retainedFor(task.source?.upload_id);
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
    const task = board.get(id);
    const connection = connectionSnapshot();
    if (!task || !connection) return;
    try {
      board.store(await requestService(connection, `/v1/translations/${encodeURIComponent(id)}/cancel`, {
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
      board.remove(id);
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
      link.download = board.artifactFilename(board.get(id) || {}, kind);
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
    else if (refresh) board.poll(refresh.dataset.taskRefresh, connectionSnapshot(), true);
    else if (download) downloadTask(download.dataset.taskDownload, download.dataset.kind);
    else if (retry) retryTask(retry.dataset.taskRetry);
    else if (remove) deleteTask(remove.dataset.taskDelete);
  });

  $("#translation-source-paper").addEventListener("change", () => {
    paperSourceWanted = $("#translation-source-paper").checked;
    submission.syncUI();
  });
  $("#translation-source-upload").addEventListener("change", () => {
    paperSourceWanted = !$("#translation-source-upload").checked;
    submission.syncUI();
  });
  $("#translation-page-range").addEventListener("change", (event) => {
    $("#translation-page-fields").hidden = !event.target.checked;
    submission.syncUI();
  });
  function clearUploadSelection(clearFile = true) {
    if (clearFile) $("#translation-file").value = "";
    uploads.invalidate();
  }
  $("#translation-file").addEventListener("change", () => uploads.noteSelection());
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
  $("#translation-submit").addEventListener("click", () => void submission.submitTask());
  historyMoreButton.addEventListener("click", () => board.loadOlder());
  $("#translation-pending-abandon").addEventListener("click", async () => {
    if (!await submission.abandon()) return;
    taskError("");
    status($("#translation-submit-status"),
      "已放弃未确认提交的本机记录。若任务已在 Services 创建，它仍会继续运行，可在最近任务中查看或取消。");
  });
  $("#settings-clear-translations").addEventListener("click", async () => {
    const persisted = await summaryCache.clear();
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
  $("#services-url").addEventListener("change", () => { if (link.connected) disconnect(); });
  $("#translation-upload-delete").addEventListener("click", async () => {
    const connection = connectionSnapshot();
    if (!connection || !uploads.id) return;
    try {
      await requestService(connection, `/v1/uploads/${encodeURIComponent(uploads.id)}`, {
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
    if (link.connected) board.refreshRecent();
  });
  document.addEventListener("acp:translate-open", (event) => open(event.detail?.paper, event.detail?.origin));
  document.addEventListener("acp:translate-summary", (event) => {
    void translateText(event.detail?.paper, event.detail?.origin);
  });
  document.addEventListener("acp:reader-paper-rendered", (event) => {
    readerPaper = event.detail?.paper || null;
    board.renderReader(readerPaper);
    const connection = connectionSnapshot();
    if (!connection || !readerPaper) return;
    const paper = readerPaper;
    void (async () => {
      await board.refreshRecent(connection);
      await board.loadPaper(paper, connection);
    })();
  });
  document.addEventListener("visibilitychange", board.resumeLive);
  window.addEventListener("online", board.resumeLive);
  window.addEventListener("pagehide", () => {
    // disconnect() also bumps the generation, so a handshake still
    // in flight cannot resurrect the connection (with its token)
    // if the page is restored from the back/forward cache.
    connectAttempt++;
    link.disconnect();
    submission.drop();
    $("#services-token").value = "";
    $("#provider-key").value = "";
  });

  // Adopt an unconfirmed submission left by a previous session or
  // another tab before any surface can offer a fresh submission.
  const storedPending = pendingStore.read();
  if (storedPending) submission.adopt(storedPending);
  else submission.syncUI();

  board.render();
  return Object.freeze({
    open,
    getSummaryTranslation: summaryCache.get,
    summaryTranslations: summaryCache.list,
    summaryCacheCount: summaryCache.count,
    clearSummaryTranslations: summaryCache.clear,
  });
}

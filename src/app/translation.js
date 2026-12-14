import { $, announce, fmt, openDialog } from "./ui.js";
import { cleanLatex } from "../paper-format.js";
import { createSummaryCache } from "./summary-cache.js";
import { createPendingStore } from "./pending-submission.js";
import { createTaskBoard } from "./task-board.js";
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
  const pendingStore = createPendingStore({ store });

  // The stored record lives in pending-submission.js; this closure
  // owns the live submission and its form state.
  function syncPendingUI() {
    $("#translation-submit").textContent = pendingSubmission
      ? "重试同一任务提交"
      : $("#translation-page-range").checked ? "试译所选页" : "开始全文翻译";
    $("#translation-pending-abandon").hidden = !pendingSubmission;
    $("#translation-file").disabled = !pdfAvailable()
      || !$("#translation-source-upload").checked
      || (Boolean(pendingSubmission) && !pendingStore.needsFile(pendingSubmission));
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

  const summaryCache = createSummaryCache({ store, usageText });
  const pendingSummaryTranslations = new Map();
  // Task state, history, polling, and cards live in task-board.js;
  // this closure owns the connection and injects it.
  const board = createTaskBoard({
    taskList, taskSection, historyMoreButton, servicesStatus,
    link: {
      snapshot: connectionSnapshot,
      isCurrent: isCurrentConnection,
      request: requestService,
    },
    getFrontendVersion: () => frontendVersion,
    getReaderPaper: () => readerPaper,
    isConnected: () => connected,
    getCapabilities: () => capabilities,
    errorMessage,
    status,
    announce,
  });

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


  window.addEventListener("storage", (event) => {
    if (!store) return;
    if (event.key === store.keys.translationPending) {
      // Another tab created, confirmed, or abandoned an unconfirmed
      // submission. Adopt a foreign record instead of minting a second
      // key here; drop ours when the other tab resolved it. A submission
      // in flight in this tab owns its outcome and is left alone.
      if (store.isTemporary(event.key) || submissionInFlight) return;
      store.forget(store.keys.translationPending);
      const record = pendingStore.read();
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
    if (connected) board.refreshRecent();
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
      board.forgetRefreshThrottle();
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
        const record = pendingStore.read();
        if (record) adoptStoredPending(record);
      }
      if (pendingSubmission && (
        pendingSubmission.serviceBase !== base || pendingSubmission.serviceClientId !== session.client_id
      )) {
        taskError("有一项未确认任务属于原 Services 身份。请连接原地址和客户端令牌；当前任务不会发送到其他身份。");
      } else if (pendingSubmission?.needsProviderKey) {
        status($("#translation-submit-status"),
          `已恢复未确认提交：${pendingStore.description(pendingSubmission)}。重新输入模型 API Key 后重试同一任务，不会重复创建。${pendingStore.needsFile(pendingSubmission) ? `请重新选择同一文件「${pendingSubmission.fileName || "PDF"}」。` : ""}`,
          "error");
      }
      syncPendingUI();
      paperSourceMessage();
      applyPdfAvailability();
      await board.refreshRecent();
      if (readerPaper) await board.loadPaper(readerPaper, connectionSnapshot());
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
    if (pendingStore.needsFile(value)) {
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
    const claim = await pendingStore.persist(value);
    if (claim.conflict) {
      adoptStoredPending(claim.conflict);
      taskError(`另一标签页已有一项未确认提交：${pendingStore.description(claim.conflict)}。请重试同一任务，或放弃后再提交新任务。`);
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
          await pendingStore.persist(value);
        }
        if (!isCurrentConnection(connection)) return;
        if (!value.uploadId) throw new Error("请选择要上传的 PDF。");
        source = { type: "upload", upload_id: value.uploadId };
        if (value.paper?.id &&
            connection.capabilities?.translations?.reader_paper_context === true) {
          source.reader_paper_id = value.paper.id;
          source.reader_paper_title = cleanLatex(value.paper.title || "");
        }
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
      await pendingStore.clear(value.idempotency_key);
      board.store(task, connection);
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
        await pendingStore.persist(value);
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
        await pendingStore.persist(value);
        status(indicator, "已上传的 PDF 已失效，正在重新上传并提交…");
        await submitPending();
        return;
      }
      const uploadInProgress = error instanceof ApiError && error.code === "UPLOAD_IN_PROGRESS";
      const isKnownResponse = error instanceof ApiError && !uploadInProgress;
      if (isKnownResponse && pendingSubmission === value) {
        pendingSubmission = null;
        await pendingStore.clear(value.idempotency_key);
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
      const record = pendingStore.read();
      if (record) {
        adoptStoredPending(record);
        taskError(`已有一项未确认提交：${pendingStore.description(record)}。请重试同一任务，或放弃后再提交新任务。`);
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
      const claim = await pendingStore.persist(pendingSubmission);
      if (claim.conflict) {
        adoptStoredPending(claim.conflict);
        taskError(`另一标签页已有一项未确认提交：${pendingStore.description(claim.conflict)}。请重试同一任务，或放弃后再提交新任务。`);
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
    const task = board.get(id);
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
  historyMoreButton.addEventListener("click", () => board.loadOlder());
  $("#translation-pending-abandon").addEventListener("click", async () => {
    if (!pendingSubmission || submissionInFlight) return;
    const value = pendingSubmission;
    pendingSubmission = null;
    await pendingStore.clear(value.idempotency_key);
    syncPendingUI();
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
    if (connected) board.refreshRecent();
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
  const storedPending = pendingStore.read();
  if (storedPending) adoptStoredPending(storedPending);
  else syncPendingUI();

  board.render();
  return Object.freeze({
    open,
    getSummaryTranslation: summaryCache.get,
    summaryTranslations: summaryCache.list,
    summaryCacheCount: summaryCache.count,
    clearSummaryTranslations: summaryCache.clear,
  });
}

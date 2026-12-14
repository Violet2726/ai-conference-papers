// The live PDF submission: one unconfirmed paid-task identity and
// the state machine that submits or retries it. The stored record
// lives in pending-submission.js and the retained upload in
// upload-cache.js; this module owns the in-memory submission, the
// persist-before-network ordering, and the recovery branches
// (cross-tab conflict, identity mismatch, stale retained upload,
// known vs unknown failure). The workbench closure owns the form
// DOM and injects element handles plus form readers, so the
// identity rules are node-testable without a browser.
import { cleanLatex } from "../paper-format.js";

export function createSubmission({
  link, pendingStore, uploads, store, ApiError,
  providerSettings, errorMessage, taskError, status,
  elements, pdfAvailable, getActivePaper, getFrontendVersion,
  readForm, getProviderKey, getSelectedFile, onAdopt, onSubmitted,
}) {
  const { submitButton, abandonButton, fileInput, pageRangeToggle, sourceUploadRadio, submitStatus } = elements;
  let pending = null;
  let inFlight = false;

  function syncUI() {
    submitButton.textContent = pending
      ? "重试同一任务提交"
      : pageRangeToggle.checked ? "试译所选页" : "开始全文翻译";
    abandonButton.hidden = !pending;
    fileInput.disabled = !pdfAvailable()
      || !sourceUploadRadio.checked
      || (Boolean(pending) && !pendingStore.needsFile(pending));
  }

  function adopt(record) {
    pending = {
      ...record,
      file: null,
      needsProviderKey: true,
      provider: { ...record.provider, api_key: "" },
    };
    // The form must show the source the retry will actually use,
    // especially when the same file has to be reselected.
    onAdopt(pending);
    syncUI();
    return pending;
  }

  // Another tab resolved the record, or the page is hiding: the
  // live identity is gone either way. The stored record is the
  // other tab's business and is not touched here.
  function drop() {
    pending = null;
    syncUI();
  }

  // Disconnect keeps the unconfirmed identity for a reconnect to
  // the same service, but never its secrets or upload binding.
  function prepareDisconnect() {
    if (!pending) return;
    pending.provider.api_key = "";
    pending.needsProviderKey = true;
    pending.uploadId = "";
  }

  async function abandon() {
    if (!pending || inFlight) return false;
    const value = pending;
    pending = null;
    await pendingStore.clear(value.idempotency_key);
    syncUI();
    return true;
  }

  function buildSubmission() {
    if (!link.connected) throw new Error("请先连接 Services。");
    const form = readForm();
    if (!form.rights) throw new Error("请先确认你有权提交这份 PDF。");
    if (!form.outputs.length) throw new Error("请至少选择一种 PDF 产物。");
    let startPage = null;
    let endPage = null;
    if (form.pageRange) {
      startPage = Number(form.startPage);
      endPage = Number(form.endPage);
      if (!Number.isInteger(startPage) || !Number.isInteger(endPage) || startPage < 1 || endPage < startPage || endPage > 500) {
        throw new Error("请输入有效的起止页码。");
      }
    }
    // Before the submission freezes it: no file, no submission.
    if (form.sourceType === "upload" && !form.file) {
      throw new Error("请选择要上传的 PDF。");
    }
    if (form.sourceType === "paper") {
      const activePaper = getActivePaper();
      if (!activePaper?.pdf_url) throw new Error("当前论文没有可用 PDF，请上传文件。");
      if (activePaper && link.capabilities?.source_options?.manifest_sha256 !== getFrontendVersion()?.manifest_sha256) {
        throw new Error("论文数据版本不一致；请更新服务数据或上传 PDF。");
      }
    }
    return {
      idempotency_key: crypto.randomUUID(),
      sourceType: form.sourceType,
      file: form.sourceType === "upload" ? form.file || null : null,
      provider: providerSettings(link.capabilities),
      outputs: form.outputs,
      startPage,
      endPage,
    };
  }

  async function submitPending() {
    const value = pending;
    const connection = link.snapshot();
    if (!value || !connection) return;
    if (value.serviceBase !== connection.base || value.serviceClientId !== connection.clientId) {
      taskError("未确认任务属于原 Services 身份。请连接原地址和客户端令牌；不会把任务或上传文件发送到其他身份。");
      return;
    }
    if (value.needsProviderKey) {
      const key = getProviderKey();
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
      const selected = getSelectedFile();
      if (!selected) {
        taskError(`请重新选择同一文件「${value.fileName || "PDF"}」，再重试同一任务提交。`);
        return;
      }
      if (value.uploadRequestFingerprint &&
          await uploads.fingerprint(selected) !== value.uploadRequestFingerprint) {
        taskError(`所选文件与原提交的「${value.fileName || "PDF"}」不一致；同一请求标识只能重试原文件。如需提交其他文件，请先放弃未确认提交。`);
        return;
      }
      value.file = selected;
    }
    if (value.sourceType === "upload" && value.file && !value.uploadId) {
      // Freeze the file identity before the upload network call: a tab
      // closed mid-upload must still know exactly which file (and which
      // upload idempotency key) the retry has to reuse.
      const fingerprint = await uploads.fingerprint(value.file);
      if (value.uploadRequestFingerprint !== fingerprint) {
        value.uploadRequestFingerprint = fingerprint;
        value.uploadIdempotencyKey = crypto.randomUUID();
      } else if (!value.uploadIdempotencyKey) {
        value.uploadIdempotencyKey = crypto.randomUUID();
      }
      uploads.adoptRequestIdentity(value.uploadRequestFingerprint, value.uploadIdempotencyKey);
    }
    // Re-persist before any network call (covers a first attempt whose
    // write failed and was retried after storage recovered, and the
    // frozen upload identity above). Another tab's claim wins; a
    // failed write stops the submission.
    const claim = await pendingStore.persist(value);
    if (claim.conflict) {
      adopt(claim.conflict);
      taskError(`另一标签页已有一项未确认提交：${pendingStore.description(claim.conflict)}。请重试同一任务，或放弃后再提交新任务。`);
      return;
    }
    if (!claim.persisted) {
      syncUI();
      taskError("无法把未确认提交保存到本机存储，已停止提交以免重复创建付费任务。请释放浏览器存储空间或退出隐私模式后重试同一任务，或放弃该提交。");
      status(submitStatus, "无法把未确认提交保存到本机存储，任务未提交。", "error");
      return;
    }
    inFlight = true;
    submitButton.disabled = true;
    fileInput.disabled = true;
    status(submitStatus, "正在提交翻译任务…");
    taskError("");
    try {
      let source;
      if (value.sourceType === "paper") {
        const frontendVersion = getFrontendVersion();
        source = {
          type: "paper",
          paper_id: value.paper.id,
          snapshot_ref: frontendVersion.revision,
          manifest_sha256: frontendVersion.manifest_sha256,
        };
      } else {
        if (value.file) {
          value.uploadId = await uploads.upload(value.file, connection, value);
          // Persist the retained upload identity before the task POST:
          // a reload after this point retries from the upload, without
          // needing the file reselected.
          await pendingStore.persist(value);
        }
        if (!link.isCurrent(connection)) return;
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
      const task = await link.request(connection, "/v1/translations", {
        method: "POST",
        body,
        timeout: 30000,
      });
      if (!link.isCurrent(connection)) return;
      if (pending === value) pending = null;
      await pendingStore.clear(value.idempotency_key);
      onSubmitted(task, value, connection);
    } catch (error) {
      if (!link.isCurrent(connection)) return;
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
        uploads.invalidate();
        await pendingStore.persist(value);
        taskError(`已上传的 PDF 已失效。请重新选择同一文件「${value.fileName || "PDF"}」，再重试同一任务提交。`);
        status(submitStatus, "提交结果仍未确认，可重试同一任务。", "error");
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
        uploads.invalidate();
        await pendingStore.persist(value);
        status(submitStatus, "已上传的 PDF 已失效，正在重新上传并提交…");
        await submitPending();
        return;
      }
      const uploadInProgress = error instanceof ApiError && error.code === "UPLOAD_IN_PROGRESS";
      const isKnownResponse = error instanceof ApiError && !uploadInProgress;
      if (isKnownResponse && pending === value) {
        pending = null;
        await pendingStore.clear(value.idempotency_key);
      }
      const message = uploadInProgress
        ? "PDF 上传仍在服务端接收中；重试会沿用同一上传标识。"
        : isKnownResponse
          ? errorMessage(error)
          : `${errorMessage(error)} 重试会沿用同一请求标识。`;
      taskError(message);
      status(submitStatus, isKnownResponse ? "任务未提交。" : "提交结果未知，可重试或查看最近任务。", "error");
    } finally {
      inFlight = false;
      if (link.isCurrent(connection)) {
        submitButton.disabled = !pdfAvailable();
        syncUI();
      }
    }
  }

  async function submitTask() {
    if (!pdfAvailable()) {
      taskError("所连接的 Services 当前无法处理 PDF（引擎未就绪）。标题与摘要翻译可在论文阅读页使用。");
      return;
    }
    const activePaper = getActivePaper();
    if (pending && pending.paper?.id !== activePaper?.id) {
      taskError("上一项任务的提交结果尚未确认。请先重试同一请求或连接原 Services 查看最近任务。");
      return;
    }
    if (!pending) {
      // Another tab may have left an unconfirmed submission after this
      // tab loaded (or its storage event was missed): adopt it instead
      // of minting a second key for a possibly-created paid task. The
      // click that discovers it does not also submit it.
      if (!store?.isTemporary(store.keys.translationPending)) {
        store?.forget(store.keys.translationPending);
      }
      const record = pendingStore.read();
      if (record) {
        adopt(record);
        taskError(`已有一项未确认提交：${pendingStore.description(record)}。请重试同一任务，或放弃后再提交新任务。`);
        return;
      }
      try {
        pending = {
          ...buildSubmission(),
          paper: activePaper,
          serviceBase: link.base,
          serviceClientId: link.clientId,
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
      const claim = await pendingStore.persist(pending);
      if (claim.conflict) {
        adopt(claim.conflict);
        taskError(`另一标签页已有一项未确认提交：${pendingStore.description(claim.conflict)}。请重试同一任务，或放弃后再提交新任务。`);
        return;
      }
      if (!claim.persisted) {
        syncUI();
        taskError("无法把未确认提交保存到本机存储，已停止提交以免重复创建付费任务。请释放浏览器存储空间或退出隐私模式后重试同一任务，或放弃该提交。");
        status(submitStatus, "无法把未确认提交保存到本机存储，任务未提交。", "error");
        return;
      }
      syncUI();
    }
    await submitPending();
  }

  return Object.freeze({
    get pending() { return pending; },
    get inFlight() { return inFlight; },
    syncUI,
    adopt,
    drop,
    prepareDisconnect,
    abandon,
    submitTask,
  });
}

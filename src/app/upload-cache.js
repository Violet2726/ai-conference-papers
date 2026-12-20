// The retained-upload cache: one upload the server keeps for reuse
// (preview, then full task). Identity is the file's content hash, and
// expiry is tracked so a stale entry is re-uploaded instead of being
// resubmitted into a dead upload_id. The workbench closure owns the
// form UI and injects the connection plus the two display callbacks;
// this module owns the upload state and its idempotency identity
// alone, so the reuse/replacement rules are node-testable.
export function createUploadCache({ link, ApiError, NetworkFailure, fmt, onState, onDeleteVisible }) {
  let uploadId = "";
  let uploadFingerprint = "";
  let uploadExpiresAt = 0;
  let uploadName = "";
  let uploadRequestFingerprint = "";
  let uploadIdempotencyKey = "";
  const fileFingerprints = new WeakMap();

  async function fingerprint(file) {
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

  function usable(fileFingerprint) {
    return Boolean(uploadId) && uploadFingerprint === fileFingerprint
      && uploadExpiresAt > Date.now() + 30000;
  }

  function invalidate() {
    uploadId = uploadFingerprint = uploadName = "";
    uploadExpiresAt = 0;
    uploadRequestFingerprint = uploadIdempotencyKey = "";
    onState("");
    onDeleteVisible(false);
  }

  // A pending submission freezes its upload identity before the
  // network call; the cache adopts the same identity so the upload
  // and any retry share one idempotency key.
  function adoptRequestIdentity(fileFingerprint, key) {
    uploadRequestFingerprint = fileFingerprint;
    uploadIdempotencyKey = key;
  }

  // True when the retained upload is exactly a task's source and
  // still valid, so reselecting the same file reuses it.
  function retainedFor(taskUploadId) {
    return Boolean(uploadId) && taskUploadId === uploadId
      && uploadExpiresAt > Date.now() + 30000;
  }

  // Selecting another file must not destroy the retained upload
  // before the new one is safely stored: if the new upload fails, or
  // the user switches back, it is still reusable and deletable.
  function noteSelection() {
    if (!uploadId) return;
    const expiry = uploadExpiresAt ? new Date(uploadExpiresAt).toLocaleString("zh-CN", { hour12: false }) : "保留期结束";
    onState(`已保留上传「${uploadName}」至 ${expiry}；提交同一文件将直接复用，提交其他文件成功后将替换它。`);
    onDeleteVisible(true);
  }

  // Retrying a terminal task clears the file input on purpose (no
  // residual file may be silently resubmitted), so the state line must
  // not keep claiming the upload is ready to submit: it names the
  // retained file the user has to reselect for reuse.
  function noteReselectRequired() {
    if (!uploadId) return;
    const expiry = uploadExpiresAt ? new Date(uploadExpiresAt).toLocaleString("zh-CN", { hour12: false }) : "保留期结束";
    onState(`原 PDF「${uploadName}」仍保留至 ${expiry}；请重新选择同一文件，提交时直接复用、无需重传。`);
    onDeleteVisible(true);
  }

  async function upload(file, connection, submission) {
    if (!file || file.type !== "application/pdf" && !file.name.toLowerCase().endsWith(".pdf")) {
      throw new Error("请选择 PDF 文件。");
    }
    if (!link.isCurrent(connection)) throw new NetworkFailure("Services 连接已断开。");
    const maxBytes = connection.capabilities?.limits?.max_pdf_bytes;
    if (maxBytes && file.size > maxBytes) throw new Error(`PDF 超过服务的 ${Math.floor(maxBytes / 1024 / 1024)} MB 限制。`);
    const fileFingerprint = await fingerprint(file);
    if (usable(fileFingerprint)) return uploadId;
    // A retained upload for different content is replaced only after
    // the new upload succeeds; until then it stays reusable and
    // deletable.
    const previousUploadId = uploadId && uploadFingerprint !== fileFingerprint
      && uploadExpiresAt > Date.now() ? uploadId : "";
    if (submission?.uploadRequestFingerprint === fileFingerprint && submission.uploadIdempotencyKey) {
      uploadRequestFingerprint = fileFingerprint;
      uploadIdempotencyKey = submission.uploadIdempotencyKey;
    }
    if (uploadRequestFingerprint !== fileFingerprint || !uploadIdempotencyKey) {
      uploadRequestFingerprint = fileFingerprint;
      uploadIdempotencyKey = crypto.randomUUID();
    }
    if (submission) {
      submission.uploadRequestFingerprint = fileFingerprint;
      submission.uploadIdempotencyKey = uploadIdempotencyKey;
    }
    onState("正在安全上传 PDF…");
    const encodedName = encodeURIComponent(file.name).slice(0, 512);
    const postUpload = () => link.request(connection, "/v1/uploads", {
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
      // different bytes (server tombstone). One fresh key re-uploads
      // the same file instead of looping on the dead binding.
      const staleKey = error instanceof ApiError && [
        "UPLOAD_EXPIRED", "UPLOAD_NOT_FOUND", "UPLOAD_IDEMPOTENCY_MISMATCH",
      ].includes(error.code);
      if (!staleKey || !link.isCurrent(connection)) throw error;
      uploadIdempotencyKey = crypto.randomUUID();
      if (submission) submission.uploadIdempotencyKey = uploadIdempotencyKey;
      result = await postUpload();
    }
    if (!link.isCurrent(connection)) throw new NetworkFailure("Services 连接已断开。");
    uploadId = result.upload_id;
    uploadFingerprint = fileFingerprint;
    uploadName = file.name;
    uploadExpiresAt = result.expires_at ? Date.parse(result.expires_at) || 0 : 0;
    const uploadExpiry = result.expires_at ? new Date(result.expires_at).toLocaleString("zh-CN", { hour12: false }) : "服务配置的保留期结束后过期";
    onState(`已上传 · ${fmt(result.bytes)} bytes · 保留至 ${uploadExpiry}。再次提交同一文件将直接复用。`);
    onDeleteVisible(true);
    if (previousUploadId && previousUploadId !== uploadId) {
      // The replaced retained upload would otherwise sit in the quota
      // as an invisible orphan; tasks already built from it hold
      // private copies, so deleting the retained source is safe.
      link.request(connection, `/v1/uploads/${encodeURIComponent(previousUploadId)}`, {
        method: "DELETE",
      }).catch(() => {});
    }
    return uploadId;
  }

  return Object.freeze({
    get id() { return uploadId; },
    fingerprint,
    upload,
    invalidate,
    adoptRequestIdentity,
    retainedFor,
    noteSelection,
    noteReselectRequired,
  });
}

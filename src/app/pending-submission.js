// Unconfirmed-submission identity: a paid-task identity, not tab
// state. If the tab closes, reloads, or a second tab opens while a
// submission result is unknown, minting a fresh idempotency key
// would create (and pay for) a duplicate task. The submission is
// therefore persisted before any network call and adopted by
// whichever tab connects next; the server's idempotency contract
// makes retrying the same key safe. The provider API key and the
// File itself never persist: the key is re-entered on retry, and an
// upload source retries from its retained upload_id or a
// fingerprint-checked reselection of the same file. This module owns
// the stored record; the workbench owns the live submission and UI.
import { cleanLatex } from "../paper-format.js";

export function createPendingStore({ store } = {}) {
  function needsFile(value) {
    return Boolean(value) && value.sourceType === "upload" && !value.file && !value.uploadId;
  }

  function read() {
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
  async function persist(value) {
    if (!store || !value) return { persisted: false };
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
      const existing = read();
      if (existing && existing.idempotency_key !== value.idempotency_key) {
        return { persisted: false, conflict: existing };
      }
      return { persisted: store.set(store.keys.translationPending, JSON.stringify(record)) };
    });
  }

  // Clear only our own record: another tab may already have replaced it
  // with its own unconfirmed submission.
  async function clear(idempotencyKey) {
    if (!store) return;
    await store.lock(store.keys.translationPending, () => {
      if (!store.isTemporary(store.keys.translationPending)) {
        store.forget(store.keys.translationPending);
      }
      if (read()?.idempotency_key === idempotencyKey) {
        store.set(store.keys.translationPending, "");
      }
    });
  }

  function description(value) {
    const source = value.sourceType === "paper"
      ? `论文「${cleanLatex(value.paper?.title || value.paper?.id || "")}」`
      : `上传文件「${value.fileName || "PDF"}」`;
    const range = value.startPage != null ? `第 ${value.startPage}–${value.endPage} 页` : "全文";
    return `${source}（${range}）`;
  }

  return { needsFile, read, persist, clear, description };
}

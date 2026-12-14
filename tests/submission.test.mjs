// Behavioural tests for the live PDF submission state machine
// (src/app/submission.js): the unconfirmed paid-task identity is
// persisted before any network call, a failed persist or another
// tab's claim stops submission instead of minting a duplicate, a
// known failure clears the identity while an unknown one keeps it,
// and a stale retained upload retries once under the same key.
import { strict as assert } from "node:assert";
import test from "node:test";
import { createSubmission } from "../src/app/submission.js";
import { ApiError, NetworkFailure } from "../src/app/translation-service.js";

const file = { name: "paper.pdf" };

function harness({ handler, persistResult = { persisted: true }, stored = null, form = {} } = {}) {
  const calls = [];
  const events = [];
  const errors = [];
  const connection = {
    base: "https://svc", clientId: "client-1",
    capabilities: { translations: { full_pdf: true, reader_paper_context: true } },
  };
  const link = {
    connected: true, base: "https://svc", clientId: "client-1",
    capabilities: connection.capabilities,
    snapshot: () => connection,
    isCurrent: () => true,
    request: async (conn, path, options) => {
      calls.push({ path, options });
      events.push("request");
      return handler(path, options, calls);
    },
  };
  const pendingStore = {
    needsFile: (v) => Boolean(v) && v.sourceType === "upload" && !v.file && !v.uploadId,
    read: () => stored,
    persist: async () => { events.push("persist"); return typeof persistResult === "function" ? persistResult(events) : persistResult; },
    clear: async (key) => { events.push(`clear:${key}`); },
    description: () => "上传文件「paper.pdf」（全文）",
  };
  const uploads = {
    fingerprint: async () => "sha256:abc",
    adoptRequestIdentity: () => {},
    invalidate: () => { events.push("invalidate-upload"); },
    upload: async () => { events.push("upload"); return "up-1"; },
  };
  const elements = {
    submitButton: { textContent: "", disabled: false },
    abandonButton: { hidden: true },
    fileInput: { disabled: false },
    pageRangeToggle: { checked: false },
    sourceUploadRadio: { checked: true },
    submitStatus: { textContent: "" },
  };
  const submission = createSubmission({
    link, pendingStore, uploads, ApiError,
    store: { keys: { translationPending: "pending" }, isTemporary: () => false, forget: () => {} },
    providerSettings: () => ({ model: "m", api_key: "k" }),
    errorMessage: (error) => error.message,
    taskError: (message) => { if (message) errors.push(message); },
    status: (element, message) => { element.textContent = message; },
    elements,
    pdfAvailable: () => true,
    getActivePaper: () => null,
    getFrontendVersion: () => ({ revision: "r1", manifest_sha256: "sha" }),
    readForm: () => ({
      rights: true, outputs: ["bilingual"], pageRange: false,
      startPage: "", endPage: "", sourceType: "upload", file, ...form,
    }),
    getProviderKey: () => "k2",
    getSelectedFile: () => file,
    onAdopt: () => {},
    onSubmitted: (task) => { events.push(`submitted:${task.id}`); },
  });
  return { submission, calls, events, errors, elements };
}

const okTask = () => ({ id: "task-1" });

test("identity persists before upload and task POST, then clears", async () => {
  const { submission, calls, events } = harness({ handler: okTask });
  await submission.submitTask();
  assert.deepEqual(events.slice(0, 4), ["persist", "upload", "persist", "request"]);
  assert.ok(events.indexOf("request") > events.indexOf("upload"));
  assert.equal(calls.length, 1);
  assert.equal(calls[0].path, "/v1/translations");
  assert.equal(calls[0].options.body.source.upload_id, "up-1");
  assert.ok(calls[0].options.body.idempotency_key);
  assert.equal(submission.pending, null);
  assert.ok(events.some((e) => e.startsWith("clear:")));
  assert.ok(events.includes("submitted:task-1"));
});

test("failed persist stops submission: no upload, no POST, identity kept", async () => {
  const { submission, calls, events, errors } = harness({
    handler: okTask, persistResult: { persisted: false },
  });
  await submission.submitTask();
  assert.equal(calls.length, 0);
  assert.ok(!events.includes("upload"));
  assert.ok(submission.pending);
  assert.ok(errors[0].includes("无法把未确认提交保存"));
});

test("another tab's claim is adopted, never submitted over", async () => {
  const conflict = {
    idempotency_key: "other-key", sourceType: "upload", paper: null,
    serviceBase: "https://svc", serviceClientId: "client-1",
    uploadId: "up-9", fileName: "paper.pdf", outputs: ["bilingual"],
    startPage: null, endPage: null, provider: { model: "m" },
  };
  const { submission, calls, errors } = harness({
    handler: okTask, persistResult: { persisted: false, conflict },
  });
  await submission.submitTask();
  assert.equal(calls.length, 0);
  assert.equal(submission.pending.idempotency_key, "other-key");
  assert.equal(submission.pending.needsProviderKey, true);
  assert.equal(submission.pending.provider.api_key, "");
  assert.ok(errors[0].includes("另一标签页"));
});

test("stored foreign record is adopted on click without submitting it", async () => {
  const stored = {
    idempotency_key: "stored-key", sourceType: "paper",
    paper: { id: "p1", title: "T" },
    serviceBase: "https://svc", serviceClientId: "client-1",
    uploadId: "", fileName: "", outputs: ["monolingual"],
    startPage: 1, endPage: 2, provider: { model: "m" },
  };
  const { submission, calls } = harness({ handler: okTask, stored });
  await submission.submitTask();
  assert.equal(calls.length, 0);
  assert.equal(submission.pending.idempotency_key, "stored-key");
});

test("known failure clears the identity; unknown failure keeps it", async () => {
  const known = harness({
    handler: () => { throw new ApiError("VALIDATION", "bad", 422); },
  });
  await known.submission.submitTask();
  assert.equal(known.submission.pending, null);

  const unknown = harness({
    handler: () => { throw new NetworkFailure("dropped"); },
  });
  await unknown.submission.submitTask();
  assert.ok(unknown.submission.pending);
  assert.ok(unknown.errors.at(-1).includes("同一请求标识"));
});

test("stale retained upload re-uploads once under the same task key", async () => {
  let posts = 0;
  const { submission, calls, events } = harness({
    handler: () => {
      posts++;
      if (posts === 1) throw new ApiError("UPLOAD_EXPIRED", "gone", 410);
      return { id: "task-2" };
    },
  });
  await submission.submitTask();
  assert.equal(posts, 2);
  assert.equal(
    calls[0].options.body.idempotency_key,
    calls[1].options.body.idempotency_key,
  );
  assert.ok(events.includes("invalidate-upload"));
  assert.equal(submission.pending, null);
});

test("identity bound to another service identity is never sent", async () => {
  const { submission, calls, errors } = harness({ handler: okTask });
  submission.adopt({
    idempotency_key: "k", sourceType: "upload", paper: null,
    serviceBase: "https://other", serviceClientId: "client-1",
    uploadId: "up-1", fileName: "paper.pdf", outputs: ["bilingual"],
    startPage: null, endPage: null, provider: { model: "m" },
  });
  await submission.submitTask();
  assert.equal(calls.length, 0);
  assert.ok(errors[0].includes("原 Services 身份"));
});

test("form validation rejects before any identity is minted", async () => {
  for (const form of [
    { rights: false },
    { outputs: [] },
    { pageRange: true, startPage: "5", endPage: "2" },
    { file: null },
  ]) {
    const { submission, calls, events } = harness({ handler: okTask, form });
    await submission.submitTask();
    assert.equal(calls.length, 0);
    assert.ok(!events.includes("persist"));
    assert.equal(submission.pending, null);
  }
});

test("abandon clears the stored identity; drop and disconnect keep it safe", async () => {
  const { submission, events } = harness({ handler: okTask });
  submission.adopt({
    idempotency_key: "k1", sourceType: "upload", paper: null,
    serviceBase: "https://svc", serviceClientId: "client-1",
    uploadId: "up-1", fileName: "paper.pdf", outputs: ["bilingual"],
    startPage: null, endPage: null, provider: { model: "m", api_key: "secret" },
  });
  submission.prepareDisconnect();
  assert.equal(submission.pending.provider.api_key, "");
  assert.equal(submission.pending.needsProviderKey, true);
  assert.equal(submission.pending.uploadId, "");
  assert.equal(await submission.abandon(), true);
  assert.equal(submission.pending, null);
  assert.ok(events.includes("clear:k1"));
  assert.equal(await submission.abandon(), false);
});

test("an upload whose identity cannot be saved never starts a paid job", async () => {
  const { submission, calls, events } = harness({
    handler: okTask,
    persistResult: (log) => ({ persisted: !log.includes("upload") }),
  });
  await submission.submitTask();
  assert.ok(events.includes("upload"));
  assert.equal(calls.length, 0);
  assert.equal(submission.pending.uploadId, "up-1");
});

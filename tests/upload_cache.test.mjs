// Behavioural tests for the retained-upload cache
// (src/app/upload-cache.js): content-hash identity, reuse until
// near expiry, replacement only after the new upload succeeds, and
// the one-fresh-key recovery from a dead idempotency binding.
import { strict as assert } from "node:assert";
import test from "node:test";
import { createUploadCache } from "../src/app/upload-cache.js";
import { ApiError, NetworkFailure } from "../src/app/translation-service.js";

const pdf = (name, bytes) => ({
  name, type: "application/pdf", size: bytes.length, lastModified: 1,
  arrayBuffer: async () => new TextEncoder().encode(bytes).buffer,
});
const future = () => new Date(Date.now() + 3600_000).toISOString();

function harness(handler) {
  const calls = [];
  const states = [];
  let current = true;
  const link = {
    isCurrent: () => current,
    request: async (connection, path, options = {}) => {
      calls.push({ path, options });
      return handler(path, options, calls);
    },
  };
  const uploads = createUploadCache({
    link, ApiError, NetworkFailure,
    fmt: (n) => String(n),
    onState: (text) => states.push(text),
    onDeleteVisible: () => {},
  });
  const connection = { capabilities: { limits: { max_pdf_bytes: 10 * 1024 * 1024 } } };
  return { uploads, calls, states, connection, disconnect: () => { current = false; } };
}
const ok = (id) => () => ({ upload_id: id, bytes: 4, expires_at: future() });

test("same file reuses the retained upload without a second POST", async () => {
  const { uploads, calls, connection } = harness(ok("up-1"));
  const file = pdf("a.pdf", "%PDF-a");
  assert.equal(await uploads.upload(file, connection, null), "up-1");
  assert.equal(await uploads.upload(file, connection, null), "up-1");
  assert.equal(calls.length, 1);
  assert.equal(uploads.id, "up-1");
  assert.equal(uploads.retainedFor("up-1"), true);
  assert.equal(uploads.retainedFor("up-2"), false);
});

test("different file replaces the retained upload and deletes the orphan", async () => {
  let n = 0;
  const { uploads, calls, connection } = harness((path, options) => {
    if (options.method === "DELETE") return {};
    return { upload_id: `up-${++n}`, bytes: 4, expires_at: future() };
  });
  await uploads.upload(pdf("a.pdf", "%PDF-a"), connection, null);
  assert.equal(await uploads.upload(pdf("b.pdf", "%PDF-b"), connection, null), "up-2");
  assert.deepEqual(calls.map((c) => `${c.options.method} ${c.path}`), [
    "POST /v1/uploads", "POST /v1/uploads", "DELETE /v1/uploads/up-1",
  ]);
});

test("failed replacement keeps the previous retained upload", async () => {
  let n = 0;
  const { uploads, connection } = harness(() => {
    if (++n === 1) return { upload_id: "up-1", bytes: 4, expires_at: future() };
    throw new ApiError("QUOTA", "quota", 409);
  });
  await uploads.upload(pdf("a.pdf", "%PDF-a"), connection, null);
  await assert.rejects(uploads.upload(pdf("b.pdf", "%PDF-b"), connection, null),
    (e) => e.code === "QUOTA");
  assert.equal(uploads.id, "up-1");
  assert.equal(uploads.retainedFor("up-1"), true);
});

test("dead idempotency binding retries once with a fresh key", async () => {
  const keys = [];
  const { uploads, connection } = harness((path, options) => {
    keys.push(options.headers["X-Upload-Idempotency-Key"]);
    if (keys.length === 1) throw new ApiError("UPLOAD_EXPIRED", "expired", 410);
    return { upload_id: "up-9", bytes: 4, expires_at: future() };
  });
  const submission = {};
  assert.equal(await uploads.upload(pdf("a.pdf", "%PDF-a"), connection, submission), "up-9");
  assert.equal(keys.length, 2);
  assert.notEqual(keys[0], keys[1]);
  assert.equal(submission.uploadIdempotencyKey, keys[1]);
});

test("submission-frozen identity is adopted, not reminted", async () => {
  const { uploads, calls, connection } = harness(ok("up-1"));
  const file = pdf("a.pdf", "%PDF-a");
  const submission = {
    uploadRequestFingerprint: await uploads.fingerprint(file),
    uploadIdempotencyKey: "frozen-key",
  };
  await uploads.upload(file, connection, submission);
  assert.equal(calls[0].options.headers["X-Upload-Idempotency-Key"], "frozen-key");
});

test("non-PDF, oversize, and disconnected uploads never POST", async () => {
  const { uploads, calls, connection, disconnect } = harness(ok("up-1"));
  await assert.rejects(
    uploads.upload({ name: "a.txt", type: "text/plain", size: 1 }, connection, null),
    /请选择 PDF/);
  const big = pdf("big.pdf", "%PDF");
  big.size = 11 * 1024 * 1024;
  await assert.rejects(uploads.upload(big, connection, null), /10 MB/);
  disconnect();
  await assert.rejects(uploads.upload(pdf("a.pdf", "%PDF-a"), connection, null),
    (e) => e instanceof NetworkFailure);
  assert.equal(calls.length, 0);
});

test("invalidate clears identity so the next submit re-uploads", async () => {
  let n = 0;
  const { uploads, calls, connection } = harness(() => (
    { upload_id: `up-${++n}`, bytes: 4, expires_at: future() }));
  const file = pdf("a.pdf", "%PDF-a");
  await uploads.upload(file, connection, null);
  uploads.invalidate();
  assert.equal(uploads.id, "");
  assert.equal(uploads.retainedFor("up-1"), false);
  assert.equal(await uploads.upload(file, connection, null), "up-2");
  assert.equal(calls.length, 2);
});

test("near-expiry retained upload is not reused", async () => {
  let n = 0;
  const { uploads, connection } = harness(() => ({
    upload_id: `up-${++n}`, bytes: 4,
    expires_at: new Date(Date.now() + 10_000).toISOString(),
  }));
  const file = pdf("a.pdf", "%PDF-a");
  await uploads.upload(file, connection, null);
  assert.equal(uploads.retainedFor("up-1"), false);
  assert.equal(await uploads.upload(file, connection, null), "up-2");
});

test("retry reselect state names the retained file instead of claiming readiness", async () => {
  const { uploads, states, connection } = harness(ok("up-1"));
  await uploads.upload(pdf("paper.pdf", "%PDF-a"), connection, null);
  uploads.noteReselectRequired();
  const state = states.at(-1);
  assert.ok(state.includes("请重新选择同一文件"), state);
  assert.ok(state.includes("paper.pdf"), state);
  assert.ok(!state.startsWith("已上传"), state);
});

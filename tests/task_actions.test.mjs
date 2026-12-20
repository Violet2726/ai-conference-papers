// Behavioural tests for task card actions (src/app/task-actions.js):
// cancel/delete/download apply only while the issuing connection is
// still current, and download failures surface the service error.
import { strict as assert } from "node:assert";
import test from "node:test";
import { createTaskActions } from "../src/app/task-actions.js";
import { ApiError } from "../src/app/translation-service.js";

function harness({ handler, fetchImpl } = {}) {
  const calls = [];
  const errors = [];
  const saved = [];
  const removed = [];
  const stored = [];
  const connection = {
    base: "https://svc", token: "tok",
    controller: new AbortController(),
  };
  let current = true;
  const link = {
    snapshot: () => connection,
    isCurrent: () => current,
    request: async (conn, path, options) => {
      calls.push({ path, options });
      return handler ? handler(path, options) : { id: "t1" };
    },
  };
  const board = {
    get: (id) => ({ id }),
    store: (task) => stored.push(task),
    remove: (id) => removed.push(id),
    artifactFilename: (task, kind) => `${task.id}-${kind}.pdf`,
  };
  const mod = createTaskActions({
    link, board, ApiError,
    onError: (e) => errors.push(e),
    fetchImpl: fetchImpl || (async () => { throw new Error("no fetch"); }),
    saveBlob: (blob, name) => saved.push([blob, name]),
  });
  return { mod, calls, errors, saved, removed, stored, setCurrent: (v) => { current = v; } };
}

test("cancel posts and stores the returned task", async () => {
  const h = harness();
  await h.mod.cancelTask("t1");
  assert.equal(h.calls[0].path, "/v1/translations/t1/cancel");
  assert.equal(h.stored.length, 1);
});

test("delete removes from board only while connection current", async () => {
  const h = harness();
  await h.mod.deleteTask("t1");
  assert.deepEqual(h.removed, ["t1"]);
  const stale = harness();
  stale.setCurrent(false);
  await stale.mod.deleteTask("t1");
  assert.deepEqual(stale.removed, []);
});

test("download saves blob under board filename with auth header", async () => {
  let seen;
  const h = harness({
    fetchImpl: async (url, options) => {
      seen = { url, options };
      return { ok: true, blob: async () => "PDF" };
    },
  });
  await h.mod.downloadTask("t1", "bilingual");
  assert.equal(seen.url, "https://svc/v1/translations/t1/artifacts/bilingual");
  assert.equal(seen.options.headers.Authorization, "Bearer tok");
  assert.deepEqual(h.saved, [["PDF", "t1-bilingual.pdf"]]);
});

test("download HTTP error surfaces service code and message", async () => {
  const h = harness({
    fetchImpl: async () => ({
      ok: false, status: 410,
      json: async () => ({ error: { code: "ARTIFACT_EXPIRED", message: "产物已过期" } }),
    }),
  });
  await h.mod.downloadTask("t1", "bilingual");
  assert.equal(h.saved.length, 0);
  assert.equal(h.errors[0].code, "ARTIFACT_EXPIRED");
  assert.equal(h.errors[0].message, "产物已过期");
});

test("stale connection download neither saves nor errors", async () => {
  const h = harness({
    fetchImpl: async () => ({ ok: true, blob: async () => "PDF" }),
  });
  h.setCurrent(false);
  await h.mod.downloadTask("t1", "bilingual");
  assert.equal(h.saved.length, 0);
  assert.equal(h.errors.length, 0);
});

test("expired download resyncs the card from the service record", async () => {
  const h = harness({
    handler: (path) => ({ id: "t1", status: "expired", available_outputs: [] }),
    fetchImpl: async () => ({
      ok: false, status: 410,
      json: async () => ({ error: { code: "ARTIFACT_EXPIRED", message: "gone" } }),
    }),
  });
  await h.mod.downloadTask("t1", "bilingual");
  assert.deepEqual(h.calls.map((c) => c.path), ["/v1/translations/t1"],
    "the stale card is refreshed, not left offering a dead download");
  assert.equal(h.stored[0].status, "expired");
  assert.equal(h.errors[0].code, "ARTIFACT_EXPIRED");
});

test("download of a deleted task removes the card", async () => {
  const gone = new ApiError("TASK_NOT_FOUND", "gone", 404);
  const h = harness({
    handler: () => { throw gone; },
    fetchImpl: async () => ({
      ok: false, status: 404,
      json: async () => ({ error: { code: "TASK_NOT_FOUND", message: "gone" } }),
    }),
  });
  await h.mod.downloadTask("t1", "bilingual");
  assert.deepEqual(h.removed, ["t1"]);
  assert.equal(h.errors[0].code, "TASK_NOT_FOUND");
});

test("download network failure is named, not raw browser text", async () => {
  const h = harness({
    fetchImpl: async () => { throw new TypeError("Failed to fetch"); },
  });
  await h.mod.downloadTask("t1", "bilingual");
  assert.equal(h.saved.length, 0);
  assert.ok(h.errors[0].message.includes("下载中断"));
  assert.ok(!h.errors[0].message.includes("Failed to fetch"));
});

test("deleting or cancelling an already-gone task clears the card", async () => {
  const gone = new ApiError("TASK_NOT_FOUND", "gone", 404);
  const del = harness({ handler: () => { throw gone; } });
  await del.mod.deleteTask("t1");
  assert.deepEqual(del.removed, ["t1"]);
  const cancel = harness({ handler: () => { throw gone; } });
  await cancel.mod.cancelTask("t1");
  assert.deepEqual(cancel.removed, ["t1"]);
});

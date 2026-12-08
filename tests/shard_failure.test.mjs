// Regression tests for shard-failure status (corpus.js load()).
// Run: node tests/shard_failure.test.mjs  (from the repo root; no framework, no browser)
// These guard the P1-3 fix: a failed shard fetch throws an Error carrying the
// HTTP status, so the UI can tell a removed shard (404) from any other
// failure by status instead of matching the message wording. The Worker
// round-trip of that status is covered by the browser fixture
// check_missing_shard_status; the main-thread fallback throws the same
// Error object directly, so this file covers both paths' contract.
import { strict as assert } from "node:assert";
import { createCorpus } from "../src/corpus.js";

const corpus = createCorpus();
const payload = { key: "neurips/2026", hash: "a".repeat(64), count: 1, venue: "NeurIPS", year: 2026 };
const realFetch = globalThis.fetch;

async function expectLoadFailure(stub, expectedMessage, expectedStatus) {
  globalThis.fetch = stub;
  try {
    await corpus("load", payload);
    assert.fail("load should have thrown");
  } catch (error) {
    assert.equal(error.message, expectedMessage);
    assert.equal(error.status, expectedStatus);
    console.log(`ok   ${expectedMessage} status=${String(expectedStatus)}`);
  } finally {
    globalThis.fetch = realFetch;
  }
}

let failed = 0;
const cases = [
  [async () => ({ ok: false, status: 404 }), "下载失败（HTTP 404）", 404],
  [async () => ({ ok: false, status: 500 }), "下载失败（HTTP 500）", 500],
  [async () => ({ ok: false, status: 403 }), "下载失败（HTTP 403）", 403],
  [async () => { throw new Error("offline"); }, "网络连接中断，论文下载失败", undefined],
];
for (const [stub, message, status] of cases) {
  try { await expectLoadFailure(stub, message, status); }
  catch (error) { failed++; console.log(`FAIL ${message}\n     ${error.message}`); }
}
if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log(`${cases.length} passed`);

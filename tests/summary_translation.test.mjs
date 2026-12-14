// Behavioural tests for title/abstract translation
// (src/app/summary-translation.js): duplicate requests for the same
// paper content never send twice, a superseded connection's result
// is dropped instead of saved, and setup failures open the workbench
// without sending a paid request.
import { strict as assert } from "node:assert";
import test from "node:test";
import { createSummaryTranslation } from "../src/app/summary-translation.js";

const paper = { id: "p1", title: "Title", abstract: "Abstract" };

function harness({ connected = true, providerError = null, handler } = {}) {
  const calls = [];
  const events = [];
  const opened = [];
  const connection = { base: "https://svc", capabilities: {} };
  let current = true;
  const link = {
    connected, capabilities: {},
    snapshot: () => connection,
    isCurrent: () => current,
    request: async (conn, path, options) => {
      calls.push({ path, options });
      return handler ? handler(path, options) : { title_zh: "标题" };
    },
  };
  const summaryCache = {
    fingerprints: async () => ({ title: "t", abstract: "a" }),
    save: async () => ({ persisted: true, evicted: 0, review_note: "" }),
  };
  const mod = createSummaryTranslation({
    link, summaryCache,
    readProviderSettings: () => {
      if (providerError) throw providerError;
      return { model: "m" };
    },
    modelRequestErrorMessage: (e) => `err:${e.message}`,
    openWorkbench: (p, origin) => opened.push([p, origin]),
    onProviderError: (e) => events.push(["provider-error", e.message]),
    dispatch: (name, detail) => events.push([name, detail]),
  });
  return { mod, calls, events, opened, setCurrent: (v) => { current = v; } };
}

test("not connected opens workbench and sends nothing", async () => {
  const h = harness({ connected: false });
  await h.mod.translateText(paper, null);
  assert.equal(h.calls.length, 0);
  assert.equal(h.opened.length, 1);
  assert.equal(h.events[0][1].error, true);
});

test("provider settings failure opens workbench and sends nothing", async () => {
  const h = harness({ providerError: new Error("缺少模型") });
  await h.mod.translateText(paper, null);
  assert.equal(h.calls.length, 0);
  assert.equal(h.opened.length, 1);
  assert.deepEqual(h.events[0], ["provider-error", "缺少模型"]);
});

test("success saves, dispatches ready, and clears pending", async () => {
  const h = harness();
  await h.mod.translateText(paper, null);
  assert.equal(h.calls.length, 1);
  assert.equal(h.calls[0].path, "/v1/translations/text");
  assert.equal(h.calls[0].options.body.rights_confirmed, true);
  assert.ok(h.events.some(([n]) => n === "acp:summary-translation-ready"));
  assert.equal(h.mod.pendingCount, 0);
});

test("duplicate in-flight request does not send twice", async () => {
  let release;
  const gate = new Promise((r) => { release = r; });
  const h = harness({ handler: async () => { await gate; return {}; } });
  const first = h.mod.translateText(paper, null);
  await new Promise((r) => setTimeout(r, 0));
  const second = h.mod.translateText(paper, null);
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(h.calls.length, 1);
  assert.equal(h.mod.pendingCount, 1);
  release();
  await Promise.all([first, second]);
  assert.equal(h.mod.pendingCount, 0);
});

test("result from a superseded connection is dropped, not saved", async () => {
  const h = harness();
  h.setCurrent(false);
  await h.mod.translateText(paper, null);
  assert.equal(h.calls.length, 1);
  assert.ok(!h.events.some(([n]) => n === "acp:summary-translation-ready"));
});

test("request failure reports through summary state", async () => {
  const h = harness({ handler: async () => { throw new Error("boom"); } });
  await h.mod.translateText(paper, null);
  const last = h.events.at(-1);
  assert.equal(last[0], "acp:translation-summary-state");
  assert.equal(last[1].message, "err:boom");
  assert.equal(last[1].error, true);
});

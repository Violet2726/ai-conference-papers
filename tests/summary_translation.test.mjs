// Behavioural tests for title/abstract translation
// (src/app/summary-translation.js): duplicate requests for the same
// paper content never send twice, a superseded connection's result
// is dropped instead of saved, and setup failures open the workbench
// without sending a paid request.
import { strict as assert } from "node:assert";
import test from "node:test";
import { createSummaryCache } from "../src/app/summary-cache.js";
import { createSummaryTranslation } from "../src/app/summary-translation.js";
import { createLocalStore } from "../src/app/storage.js";

const paper = { id: "p1", title: "Title", abstract: "Abstract" };

function harness({
  connected = true, providerError = null, handler, saveHandler, cache,
  locks = defaultLockManager,
  resolveCurrentPaper = async (currentPaper) => ({
    status: "current",
    paper: currentPaper,
    source: { key: "test/2026", hash: "current" },
  }),
  isCurrentSource = () => true,
} = {}) {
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
  let generation = "clear-0";
  const summaryCache = cache || {
    fingerprints: async () => ({ title: "t", abstract: "a" }),
    generation: () => generation,
    save: saveHandler || (async () => ({ persisted: true, evicted: 0, review_note: "" })),
  };
  const originalNavigator = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  Object.defineProperty(globalThis, "navigator", {
    configurable: true,
    value: { locks },
  });
  let mod;
  try {
    mod = createSummaryTranslation({
      link, summaryCache,
      readProviderSettings: () => {
        if (providerError) throw providerError;
        return { model: "m" };
      },
      modelRequestErrorMessage: (e) => `err:${e.message}`,
      resolveCurrentPaper,
      isCurrentSource,
      openWorkbench: (p, origin) => opened.push([p, origin]),
      onProviderError: (e) => events.push(["provider-error", e.message]),
      dispatch: (name, detail) => events.push([name, detail]),
    });
  } finally {
    if (originalNavigator) Object.defineProperty(globalThis, "navigator", originalNavigator);
    else delete globalThis.navigator;
  }
  return {
    mod, calls, events, opened,
    setCurrent: (v) => { current = v; },
    setGeneration: (v) => { generation = v; },
  };
}

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

function createWebLockManager() {
  const tails = new Map();
  return {
    request(name, operation) {
      const previous = tails.get(name) || Promise.resolve();
      let release;
      const current = new Promise((resolve) => { release = resolve; });
      const tail = previous.then(() => current);
      tails.set(name, tail);
      return previous.then(operation).finally(() => {
        release();
        if (tails.get(name) === tail) tails.delete(name);
      });
    },
  };
}

async function withNavigatorLocks(locks, run) {
  const original = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  Object.defineProperty(globalThis, "navigator", {
    configurable: true,
    value: { locks },
  });
  try {
    return await run();
  } finally {
    if (original) Object.defineProperty(globalThis, "navigator", original);
    else delete globalThis.navigator;
  }
}

const defaultLockManager = createWebLockManager();

function createSummaryStore({
  raw = null, shared, locksAvailable = true, readAvailable = true, onLockRequest = () => {},
} = {}) {
  const backing = shared || { persisted: raw };
  backing.summaryRequests ??= null;
  const memory = new Map();
  const temporary = new Set();
  const failedWrites = new Set();
  let canLock = locksAvailable;
  let canRead = readAvailable;
  let tail = Promise.resolve();
  const key = "acp-translation-summaries-v1";
  const requestKey = "acp-translation-summary-requests-v1";
  const persistedValue = (requestedKey) =>
    requestedKey === requestKey ? backing.summaryRequests : backing.persisted;
  const store = {
    keys: { translationSummaries: key, translationSummaryRequests: requestKey },
    get: (requestedKey = key) => {
      if (!memory.has(requestedKey)) {
        memory.set(requestedKey, persistedValue(requestedKey));
      }
      return memory.get(requestedKey);
    },
    readPersisted: (requestedKey = key) => ({
      available: canRead, value: persistedValue(requestedKey),
    }),
    set: (requestedKey, value) => {
      memory.set(requestedKey, value);
      if (failedWrites.has(requestedKey)) {
        temporary.add(requestedKey);
        return false;
      }
      if (requestedKey === requestKey) backing.summaryRequests = value;
      else backing.persisted = value;
      temporary.delete(requestedKey);
      return true;
    },
    setTemporary: (requestedKey, value) => {
      memory.set(requestedKey, value);
      temporary.add(requestedKey);
    },
    forget: (requestedKey, { force = false } = {}) => {
      if (force || !temporary.has(requestedKey)) {
        memory.delete(requestedKey);
        temporary.delete(requestedKey);
      }
    },
    isTemporary: (requestedKey) => temporary.has(requestedKey),
    lock: (_key, task, { requireLock = false } = {}) => {
      if (requireLock && !canLock) return Promise.resolve(undefined);
      onLockRequest({ requireLock });
      const result = tail.then(task);
      tail = result.catch(() => undefined);
      return result;
    },
    failWrites: (value, requestedKey = key) => {
      if (value) failedWrites.add(requestedKey);
      else failedWrites.delete(requestedKey);
    },
    setLocksAvailable: (value) => { canLock = value; },
    setReadAvailable: (value) => { canRead = value; },
    remoteSet: (value, requestedKey = key) => {
      if (requestedKey === requestKey) backing.summaryRequests = value;
      else backing.persisted = value;
    },
    persisted: () => backing.persisted,
    persistedFor: (requestedKey) => persistedValue(requestedKey),
  };
  return store;
}

function withDocumentEvents(events, run) {
  const originalDocument = Object.getOwnPropertyDescriptor(globalThis, "document");
  const originalCustomEvent = Object.getOwnPropertyDescriptor(globalThis, "CustomEvent");
  globalThis.CustomEvent = class {
    constructor(type, options = {}) {
      this.type = type;
      this.detail = options.detail;
    }
  };
  globalThis.document = {
    dispatchEvent: (event) => { events.push(event); return true; },
  };
  return Promise.resolve()
    .then(run)
    .finally(() => {
      if (originalDocument) Object.defineProperty(globalThis, "document", originalDocument);
      else delete globalThis.document;
      if (originalCustomEvent) Object.defineProperty(globalThis, "CustomEvent", originalCustomEvent);
      else delete globalThis.CustomEvent;
    });
}

test("not connected opens workbench and sends nothing", async () => {
  const h = harness({ connected: false });
  await h.mod.translateText(paper, null);
  assert.equal(h.calls.length, 0);
  assert.equal(h.opened.length, 1);
  assert.equal(h.events[0][1].error, true);
});

test("a changed catalog source stops translation before any provider request", async () => {
  const h = harness({
    resolveCurrentPaper: async (currentPaper) => ({
      status: "changed",
      paper: {
        ...currentPaper,
        title: "Corrected title",
        abstract: "Corrected abstract",
      },
      source: { key: "icml/2025", hash: "new-source" },
    }),
  });

  await h.mod.translateText(paper, null);

  assert.equal(h.calls.length, 0);
  assert.ok(h.events.some(([name, detail]) =>
    name === "acp:translation-summary-state" && detail.error &&
    /未提交翻译/.test(detail.message)));
});

test("paid request boundary demands a freshly revalidated catalog revision", async () => {
  const freshness = [];
  const h = harness({
    resolveCurrentPaper: async (currentPaper, options) => {
      freshness.push(options?.fresh === true);
      return {
        status: "current",
        paper: currentPaper,
        source: { key: "test/2026", hash: "current" },
      };
    },
  });

  await h.mod.translateText(paper, null);

  assert.equal(h.calls.length, 1);
  assert.deepEqual(freshness, [false, true, true, true]);
});

test("a source change after cache lookup prevents the paid claim and provider call", async () => {
  let changed = false;
  let claimAttempts = 0;
  const corrected = {
    id: paper.id, title: "Corrected title", abstract: "Corrected abstract",
  };
  const cache = {
    generation: () => "clear-0",
    fingerprints: async () => ({ title: "t", abstract: "a" }),
    get: async () => {
      changed = true;
      return null;
    },
    claimRequest: async () => {
      claimAttempts += 1;
      return { claimed: true };
    },
  };
  const h = harness({
    cache,
    resolveCurrentPaper: async (candidate) => ({
      status: changed ? "changed" : "current",
      paper: changed ? corrected : candidate,
      source: { key: "icml/2025", hash: changed ? "new" : "old" },
    }),
  });

  await h.mod.translateText(paper, null);

  assert.equal(claimAttempts, 0);
  assert.equal(h.calls.length, 0);
  assert.ok(h.events.some(([name, detail]) =>
    name === "acp:translation-summary-state" && detail.error &&
    /未提交翻译/.test(detail.message)));
});

test("a catalog change while cache save waits on its lock blocks the commit", async () => {
  let sourceCurrent = true;
  let saves = 0;
  const saveStarted = deferred();
  const releaseSave = deferred();
  const source = { key: "icml/2025", hash: "current" };
  const cache = {
    generation: () => "clear-0",
    fingerprints: async () => ({ title: "t", abstract: "a" }),
    get: async () => null,
    claimRequest: async () => ({ claimed: true }),
    save: async (...args) => {
      const commitIsValid = args[4];
      saveStarted.resolve();
      await releaseSave.promise;
      if (!commitIsValid()) return null;
      saves += 1;
      return { persisted: true, evicted: 0, review_note: "" };
    },
  };
  const h = harness({
    cache,
    resolveCurrentPaper: async (candidate) => ({
      status: "current",
      paper: candidate,
      source,
    }),
    isCurrentSource: () => sourceCurrent,
  });

  const translation = h.mod.translateText(paper, null);
  await Promise.race([
    saveStarted.promise,
    new Promise((_, reject) => {
      const timeout = setTimeout(
        () => reject(new Error("translation did not reach cache commit")),
        5000,
      );
      saveStarted.promise.finally(() => clearTimeout(timeout));
    }),
  ]);
  sourceCurrent = false;
  releaseSave.resolve();
  await translation;

  assert.equal(saves, 0);
  assert.ok(h.events.some(([name, detail]) =>
    name === "acp:translation-summary-state" && detail.error &&
    /模型可能已处理旧版内容/.test(detail.message)));
});

test("a source changed during the provider request is never saved as current", async () => {
  let changed = false;
  let saves = 0;
  const corrected = {
    id: paper.id, title: "Corrected title", abstract: "Corrected abstract",
  };
  const cache = {
    generation: () => "clear-0",
    fingerprints: async () => ({ title: "t", abstract: "a" }),
    get: async () => null,
    claimRequest: async () => ({ claimed: true }),
    save: async () => {
      saves += 1;
      return { persisted: true, evicted: 0, review_note: "" };
    },
  };
  const h = harness({
    cache,
    handler: async () => {
      changed = true;
      return { title: "Old title translation", abstract: "Old abstract translation" };
    },
    resolveCurrentPaper: async (candidate) => ({
      status: changed ? "changed" : "current",
      paper: changed ? corrected : candidate,
      source: { key: "icml/2025", hash: changed ? "new" : "old" },
    }),
  });

  await h.mod.translateText(paper, null);

  assert.equal(h.calls.length, 1);
  assert.equal(saves, 0);
  assert.ok(h.events.some(([name, detail]) =>
    name === "acp:translation-summary-state" && detail.error &&
    /模型可能已处理旧版内容/.test(detail.message)));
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
  const state = h.events.find(([name]) => name === "acp:translation-summary-state");
  assert.equal(state[1].sourceTitle, paper.title);
  assert.equal(state[1].sourceAbstract, paper.abstract);
  assert.equal(h.mod.pendingCount, 0);
});

test("a late earlier-source result cannot overwrite a newer translation", async () => {
  const shared = {
    persisted: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
  };
  const store = createSummaryStore({ shared });
  const oldCache = createSummaryCache({ store, usageText: () => "" });
  const newCache = createSummaryCache({ store, usageText: () => "" });
  const oldPaper = { id: "same-paper", title: "Old title", abstract: "Old abstract" };
  const newPaper = { id: "same-paper", title: "Corrected title", abstract: "Old abstract" };
  const oldResponse = deferred();
  const newResponse = deferred();
  const oldStarted = deferred();
  const newStarted = deferred();
  const oldTranslation = harness({
    cache: oldCache,
    handler: async () => {
      oldStarted.resolve();
      return oldResponse.promise;
    },
  });
  const newTranslation = harness({
    cache: newCache,
    handler: async () => {
      newStarted.resolve();
      return newResponse.promise;
    },
  });

  const oldRequest = oldTranslation.mod.translateText(oldPaper, null);
  await oldStarted.promise;
  const newRequest = newTranslation.mod.translateText(newPaper, null);
  await newStarted.promise;
  newResponse.resolve({ title: "新版译题", abstract: "新版译文" });
  await newRequest;
  oldResponse.resolve({ title: "旧版译题", abstract: "旧版译文" });
  await oldRequest;

  const saved = JSON.parse(store.persisted()).items.find(
    (entry) => entry.paper_id === oldPaper.id,
  );
  assert.equal(saved.source_title, newPaper.title);
  assert.equal(saved.title, "新版译题");
  assert.equal(saved.abstract, "新版译文");
  assert.ok(oldTranslation.events.some(
    ([name, detail]) =>
      name === "acp:translation-summary-state" && detail.message.includes("未覆盖"),
  ));
  assert.ok(!oldTranslation.events.some(
    ([name]) => name === "acp:summary-translation-ready",
  ));
});

test("an old-source lookup after a newer save cannot prune that translation", async () => {
  const shared = {
    persisted: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
  };
  const store = createSummaryStore({ shared });
  const oldBaseCache = createSummaryCache({ store, usageText: () => "" });
  const newerCache = createSummaryCache({ store, usageText: () => "" });
  const oldFingerprintStarted = deferred();
  const releaseOldFingerprint = deferred();
  const oldCache = {
    ...oldBaseCache,
    fingerprints: async (source) => {
      oldFingerprintStarted.resolve();
      await releaseOldFingerprint.promise;
      return oldBaseCache.fingerprints(source);
    },
  };
  const oldPaper = { id: "same-paper", title: "Old title", abstract: "Old abstract" };
  const newPaper = { id: "same-paper", title: "Corrected title", abstract: "Old abstract" };
  const newResponse = deferred();
  const newStarted = deferred();
  const oldTranslation = harness({
    cache: oldCache,
    handler: async () => {
      assert.fail("the old source was already superseded before its provider request");
    },
  });
  const newTranslation = harness({
    cache: newerCache,
    handler: async () => {
      newStarted.resolve();
      return newResponse.promise;
    },
  });

  const oldRequest = oldTranslation.mod.translateText(oldPaper, null);
  await oldFingerprintStarted.promise;
  const newRequest = newTranslation.mod.translateText(newPaper, null);
  await newStarted.promise;
  newResponse.resolve({ title: "新版译题", abstract: "新版译文" });
  await newRequest;
  releaseOldFingerprint.resolve();
  await oldRequest;

  const saved = JSON.parse(store.persisted()).items.find(
    (entry) => entry.paper_id === oldPaper.id,
  );
  assert.equal(saved.source_title, newPaper.title);
  assert.equal(saved.title, "新版译题");
  assert.equal(oldTranslation.calls.length, 0);
  assert.ok(oldTranslation.events.some(
    ([name, detail]) =>
      name === "acp:translation-summary-state" && detail.message.includes("未重复请求"),
  ));
});

test("a durable request claim blocks duplicate spending when the translation cache write fails", async () => {
  const shared = {
    persisted: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
  };
  const firstStore = createSummaryStore({ shared });
  firstStore.failWrites(true, firstStore.keys.translationSummaries);
  const firstCache = createSummaryCache({ store: firstStore, usageText: () => "" });
  const first = harness({
    cache: firstCache,
    handler: async () => ({ title: "暂存译题", abstract: "暂存译文摘要" }),
  });

  await first.mod.translateText(paper, null);
  assert.equal(first.calls.length, 1);
  assert.equal(JSON.parse(shared.persisted).items.length, 0);
  assert.equal(JSON.parse(shared.summaryRequests).items.length, 1);

  const secondStore = createSummaryStore({ shared });
  const secondCache = createSummaryCache({ store: secondStore, usageText: () => "" });
  const second = harness({
    cache: secondCache,
    handler: async () => ({ title: "不应自动请求", abstract: "不应自动请求" }),
  });
  await second.mod.translateText(paper, null);
  assert.equal(second.calls.length, 0);
  const blockedState = second.events.findLast(([name]) =>
    name === "acp:translation-summary-state");
  assert.equal(blockedState[1].retryRequiresConfirmation, true);
  assert.match(blockedState[1].message, /避免重复费用/);

  // The reader exposes this deliberate override as a second action that
  // names the potential duplicate charge.
  await second.mod.translateText(paper, null, { force: true });
  assert.equal(second.calls.length, 1);
  assert.equal(JSON.parse(shared.persisted).items[0].title, "不应自动请求");
  assert.equal(JSON.parse(shared.summaryRequests).items.length, 0);
});

test("a failed request-claim write does not block a normal retry after storage recovers", async () => {
  const shared = {
    persisted: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
  };
  const store = createSummaryStore({ shared });
  const requestKey = store.keys.translationSummaryRequests;
  store.failWrites(true, requestKey);
  const cache = createSummaryCache({ store, usageText: () => "" });
  const h = harness({
    cache,
    handler: async () => ({ title: "译文标题", abstract: "译文摘要" }),
  });

  await h.mod.translateText(paper, null);
  assert.equal(h.calls.length, 0);
  assert.equal(store.persistedFor(requestKey), null);
  assert.equal(store.isTemporary(requestKey), false);
  assert.equal(
    h.events.find(([name]) => name === "acp:translation-summary-state")[1]
      .retryRequiresConfirmation,
    false,
  );

  store.failWrites(false, requestKey);
  await h.mod.translateText(paper, null);
  assert.equal(h.calls.length, 1);
  assert.equal(JSON.parse(store.persisted()).items[0].title, "译文标题");
  assert.equal(
    h.events.findLast(([name]) => name === "acp:translation-summary-state")[1]
      .retryRequiresConfirmation,
    false,
  );
});

test("a temporary claim snapshot cannot hide a durable claim from another tab", async () => {
  const shared = {
    persisted: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
  };
  const store = createSummaryStore({ shared });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const fingerprints = await cache.fingerprints(paper);
  const requestKey = JSON.stringify([
    "clear-0", paper.id, fingerprints.title, fingerprints.abstract,
  ]);
  const key = store.keys.translationSummaryRequests;

  // Model a failed release leaving a stale tab-local request snapshot, then
  // another tab durably committing a claim while this tab is inactive.
  store.setTemporary(key, JSON.stringify({ version: 1, items: [] }));
  store.remoteSet(JSON.stringify({
    version: 1,
    items: [{
      request_key: requestKey,
      clear_id: "clear-0",
      paper_id: paper.id,
      title_digest: fingerprints.title,
      abstract_digest: fingerprints.abstract,
      created_at: "2026-12-19T00:00:00.000Z",
    }],
  }), key);

  const result = await cache.claimRequest(paper, fingerprints, "clear-0");

  assert.deepEqual(result, { claimed: false, reason: "already-attempted" });
  assert.equal(store.isTemporary(key), false);
  assert.equal(JSON.parse(store.persistedFor(key)).items.length, 1);
});

test("a clear that finishes while request-claim acquisition waits prevents the paid request", async () => {
  const store = createSummaryStore({
    raw: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
  });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const claimStarted = deferred();
  const releaseClaim = deferred();
  const delayedCache = {
    ...cache,
    claimRequest: async (...args) => {
      claimStarted.resolve();
      await releaseClaim.promise;
      return cache.claimRequest(...args);
    },
  };
  const h = harness({ cache: delayedCache });
  const pending = h.mod.translateText(paper, null);

  await claimStarted.promise;
  assert.equal(await cache.clear(), true);
  releaseClaim.resolve();
  await pending;

  assert.equal(h.calls.length, 0);
  assert.equal(JSON.parse(store.persisted()).items.length, 0);
  const claims = store.persistedFor(store.keys.translationSummaryRequests);
  assert.ok(claims === null || JSON.parse(claims).items.length === 0);
  assert.match(h.events.at(-1)[1].message, /清除.*未提交/);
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

test("parallel tabs share a paid request lock and reuse the committed translation", async () => {
  const lockManager = createWebLockManager();
  const store = createSummaryStore({
    raw: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
  });
  const caches = [
    createSummaryCache({ store, usageText: () => "" }),
    createSummaryCache({ store, usageText: () => "" }),
  ];
  const responseStarted = deferred();
  const releaseResponse = deferred();
  const events = [[], []];
  let requests = 0;

  await withNavigatorLocks(lockManager, async () => {
    const translations = caches.map((summaryCache, index) => createSummaryTranslation({
      link: {
        connected: true,
        capabilities: {},
        snapshot: () => ({ base: "https://svc", capabilities: {} }),
        isCurrent: () => true,
        request: async () => {
          requests += 1;
          responseStarted.resolve();
          await releaseResponse.promise;
          return { title: "译题", abstract: "译文摘要" };
        },
      },
      summaryCache,
      readProviderSettings: () => ({ model: "m" }),
      modelRequestErrorMessage: (error) => error.message,
      resolveCurrentPaper: async (currentPaper) => ({
        status: "current",
        paper: currentPaper,
        source: { key: "test/2026", hash: "current" },
      }),
      isCurrentSource: () => true,
      openWorkbench: () => {},
      onProviderError: () => {},
      dispatch: (name, detail) => events[index].push([name, detail]),
    }));

    const first = translations[0].translateText(paper, null);
    await responseStarted.promise;
    const second = translations[1].translateText(paper, null);
    await new Promise((resolve) => setTimeout(resolve, 0));
    assert.equal(requests, 1);
    releaseResponse.resolve();
    await Promise.all([first, second]);
  });

  assert.equal(requests, 1);
  assert.ok(events[0].some(([name]) => name === "acp:summary-translation-ready"));
  assert.ok(events[1].some(([name]) => name === "acp:summary-translation-ready"));
  assert.ok(events[1].some(([name, detail]) =>
    name === "acp:translation-summary-state" && /未重复请求/.test(detail.message)));
  assert.equal((await caches[1].get(paper, { refresh: true })).title, "译题");
});

test("a clear committed while a tab waits on the paper lock blocks its paid request", async () => {
  const lockManager = createWebLockManager();
  const store = createSummaryStore({
    raw: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
  });
  const caches = [
    createSummaryCache({ store, usageText: () => "" }),
    createSummaryCache({ store, usageText: () => "" }),
  ];
  const responseStarted = deferred();
  const releaseResponse = deferred();
  const events = [[], []];
  let requests = 0;
  const makeTranslation = (summaryCache, tabEvents, holdResponse) => createSummaryTranslation({
    link: {
      connected: true,
      capabilities: {},
      snapshot: () => ({ base: "https://svc", capabilities: {} }),
      isCurrent: () => true,
      request: async () => {
        requests += 1;
        if (holdResponse) {
          responseStarted.resolve();
          await releaseResponse.promise;
        }
        return { title: "译题", abstract: "译文摘要" };
      },
    },
    summaryCache,
    readProviderSettings: () => ({ model: "m" }),
    modelRequestErrorMessage: (error) => error.message,
    resolveCurrentPaper: async (currentPaper) => ({
      status: "current",
      paper: currentPaper,
      source: { key: "test/2026", hash: "current" },
    }),
    isCurrentSource: () => true,
    openWorkbench: () => {},
    onProviderError: () => {},
    dispatch: (name, detail) => tabEvents.push([name, detail]),
  });

  store.failWrites(true);
  const temporaryPaper = { id: "temporary", title: "Temporary", abstract: "Local only" };
  const temporaryFingerprints = await caches[0].fingerprints(temporaryPaper);
  await caches[0].save(temporaryPaper, temporaryFingerprints, {
    title: "临时标题", abstract: "临时摘要",
  });
  store.failWrites(false);
  assert.equal(store.isTemporary(store.keys.translationSummaries), true);

  await withNavigatorLocks(lockManager, async () => {
    const first = makeTranslation(caches[0], events[0], true);
    const waiting = makeTranslation(caches[1], events[1], false);
    const firstRequest = first.translateText(paper, null);
    await responseStarted.promise;
    const waitingRequest = waiting.translateText(paper, null);
    await new Promise((resolve) => setTimeout(resolve, 0));

    // Model localStorage for another tab's clear, but withhold its queued
    // storage event from both cache instances until after the requests settle.
    store.remoteSet(JSON.stringify({
      version: 2, clear_id: "clear-remote", items: [],
    }));
    releaseResponse.resolve();
    await Promise.all([firstRequest, waitingRequest]);
  });

  assert.equal(requests, 1);
  assert.equal(caches[1].refreshGeneration(), "clear-remote");
  assert.ok(events[1].some(([name, detail]) =>
    name === "acp:translation-summary-state" && detail.error &&
    /清除|未保存/.test(detail.message)), JSON.stringify(events));
  assert.equal(events.some((tabEvents) =>
    tabEvents.some(([name]) => name === "acp:summary-translation-ready")), false);
});

test("repeated failed local clears keep a waiting request in the new generation", async () => {
  const lockManager = createWebLockManager();
  const firstStore = createSummaryStore({
    raw: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
  });
  const waitingStore = createSummaryStore({
    raw: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
  });
  const caches = [
    createSummaryCache({ store: firstStore, usageText: () => "" }),
    createSummaryCache({ store: waitingStore, usageText: () => "" }),
  ];
  const responseStarted = deferred();
  const releaseResponse = deferred();
  const events = [[], []];
  let requests = 0;
  const makeTranslation = (summaryCache, tabEvents, holdResponse) => createSummaryTranslation({
    link: {
      connected: true,
      capabilities: {},
      snapshot: () => ({ base: "https://svc", capabilities: {} }),
      isCurrent: () => true,
      request: async () => {
        requests += 1;
        if (holdResponse) {
          responseStarted.resolve();
          await releaseResponse.promise;
        }
        return { title: "译题", abstract: "译文摘要" };
      },
    },
    summaryCache,
    readProviderSettings: () => ({ model: "m" }),
    modelRequestErrorMessage: (error) => error.message,
    resolveCurrentPaper: async (currentPaper) => ({
      status: "current",
      paper: currentPaper,
      source: { key: "test/2026", hash: "current" },
    }),
    isCurrentSource: () => true,
    openWorkbench: () => {},
    onProviderError: () => {},
    dispatch: (name, detail) => tabEvents.push([name, detail]),
  });

  await withNavigatorLocks(lockManager, async () => {
    const first = makeTranslation(caches[0], events[0], true);
    const waiting = makeTranslation(caches[1], events[1], false);
    const firstRequest = first.translateText(paper, null);
    await responseStarted.promise;
    const waitingRequest = waiting.translateText(paper, null);
    await new Promise((resolve) => setTimeout(resolve, 0));

    waitingStore.failWrites(true);
    assert.equal(await caches[1].clear(), false);
    const firstClearGeneration = caches[1].generation();
    assert.notEqual(firstClearGeneration, "clear-0");
    assert.equal(await caches[1].clear(), false);
    assert.notEqual(caches[1].generation(), firstClearGeneration);
    assert.equal(JSON.parse(waitingStore.persisted()).clear_id, "clear-0");

    releaseResponse.resolve();
    await Promise.all([firstRequest, waitingRequest]);
  });

  assert.equal(requests, 1);
  assert.notEqual(caches[1].refreshGeneration(), "clear-0");
  assert.ok(events[1].some(([name, detail]) =>
    name === "acp:translation-summary-state" && detail.error &&
    /清除|未保存/.test(detail.message)));
  assert.equal(events[1].some(([name]) =>
    name === "acp:summary-translation-ready"), false);
});

test("an older successful clear cannot erase a newer failed pending clear", {
  timeout: 2000,
}, async () => {
  const store = createSummaryStore({
    raw: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
  });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const lockEntered = deferred();
  const releaseClear = deferred();
  const originalLock = store.lock.bind(store);
  let lockTasks = 0;
  store.lock = (key, task, options = {}) => originalLock(key, async () => {
    const taskIndex = lockTasks++;
      if (taskIndex === 0) {
        lockEntered.resolve();
        await releaseClear.promise;
      } else if (taskIndex === 1) {
        store.failWrites(true);
      }
      return task();
    }, options);

  const clearA = cache.clear();
  await lockEntered.promise;
  const clearGenerationA = cache.generation();
  const clearB = cache.clear();
  const clearGenerationB = cache.generation();
  assert.notEqual(clearGenerationA, clearGenerationB);

  // Clear B is queued behind A and is made to fail when its task reaches the
  // lock. Releasing A before awaiting either completion keeps this ordering
  // deterministic without waiting for a provider request that cannot pass
  // the shared cache lock yet.
  releaseClear.resolve();
  assert.equal(await clearA, true);
  assert.equal(await clearB, false);
  assert.equal(JSON.parse(store.persisted()).clear_id, clearGenerationA);
  assert.equal(cache.generation(), clearGenerationB);
});

for (const generationState of [
  "committed",
  "unavailable",
  "malformed",
  "legacy",
  "missing-clear-id",
]) {
  test(`older clear claim cleanup preserves the latest claim when generation is ${generationState}`, async () => {
    const store = createSummaryStore({
      raw: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
    });
    const cache = createSummaryCache({ store, usageText: () => "" });
    const olderCleanupStarted = deferred();
    const releaseOlderCleanup = deferred();
    const originalLock = store.lock.bind(store);
    let lockRequests = 0;
    store.lock = (key, task, options = {}) => {
      const index = lockRequests++;
      // Let clear A commit its cache generation, but postpone its separate
      // request-claim cleanup until clear B and a claim in B have completed.
      if (index === 1) {
        olderCleanupStarted.resolve();
        return releaseOlderCleanup.promise.then(() =>
          originalLock(key, task, options));
      }
      return originalLock(key, task, options);
    };

    const clearA = cache.clearDetailed();
    await olderCleanupStarted.promise;
    const generationA = cache.generation();

    const clearB = cache.clearDetailed();
    const generationB = cache.generation();
    assert.notEqual(generationA, generationB);
    assert.deepEqual(await clearB, {
      persisted: true, claimsCleared: true,
    });

    const fingerprints = await cache.fingerprints(paper);
    assert.deepEqual(
      await cache.claimRequest(paper, fingerprints, generationB),
      { claimed: true, reason: "" },
    );

    if (generationState === "unavailable") {
      store.setReadAvailable(false);
    } else if (generationState === "malformed") {
      store.remoteSet("not-json");
    } else if (generationState === "legacy") {
      store.remoteSet(JSON.stringify({ version: 1, items: [] }));
    } else if (generationState === "missing-clear-id") {
      store.remoteSet(JSON.stringify({ version: 2, items: [] }));
    }

    releaseOlderCleanup.resolve();
    assert.deepEqual(await clearA, {
      persisted: true,
      claimsCleared: generationState === "committed",
    });

    if (generationState !== "committed") {
      store.setReadAvailable(true);
      store.remoteSet(JSON.stringify({
        version: 2, clear_id: generationB, items: [],
      }));
    }
    const claims = JSON.parse(store.persistedFor(
      store.keys.translationSummaryRequests,
    ));
    assert.equal(claims.items.length, 1);
    assert.equal(claims.items[0].clear_id, generationB);
    assert.deepEqual(
      await cache.claimRequest(paper, fingerprints, generationB),
      { claimed: false, reason: "already-attempted" },
    );
  });
}

test("a persisted summary clear stays successful when request-claim cleanup fails", async () => {
  const shared = {
    persisted: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
    summaryRequests: JSON.stringify({
      version: 1,
      items: [{
        request_key: "claim",
        clear_id: "clear-0",
        paper_id: paper.id,
        title_digest: "t",
        abstract_digest: "a",
        created_at: "created",
      }],
    }),
  };
  const store = createSummaryStore({ shared });
  store.failWrites(true, store.keys.translationSummaryRequests);
  const cache = createSummaryCache({ store, usageText: () => "" });

  assert.deepEqual(await cache.clearDetailed(), {
    persisted: true, claimsCleared: false,
  });
  assert.equal(JSON.parse(store.persisted()).items.length, 0);
  assert.equal(store.isTemporary(store.keys.translationSummaryRequests), true);

  // The legacy boolean API reports whether the cache clear persisted, not
  // whether best-effort claim cleanup also succeeded.
  assert.equal(await cache.clear(), true);
});

test("a translation during a pending clear never reuses the old persisted cache", async () => {
  const store = createSummaryStore({
    raw: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
  });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const fingerprints = await cache.fingerprints(paper);
  await cache.save(
    paper, fingerprints, { title: "旧译题", abstract: "旧译摘要" }, "clear-0",
  );
  const lockEntered = deferred();
  const claimLockAttempted = deferred();
  const releaseClear = deferred();
  const originalLock = store.lock.bind(store);
  let holdFirstLock = true;
  store.lock = (key, task, options = {}) => {
    if (options.requireLock) claimLockAttempted.resolve();
    return originalLock(key, async () => {
      if (holdFirstLock) {
        holdFirstLock = false;
        lockEntered.resolve();
        await releaseClear.promise;
      }
      return task();
    }, options);
  };

  const providerStarted = deferred();
  const translation = harness({
    cache,
    handler: async () => {
      providerStarted.resolve();
      return { title: "新译题", abstract: "新译摘要" };
    },
  });
  const clear = cache.clear();
  await lockEntered.promise;
  const translationPromise = translation.mod.translateText(paper, null);
  await claimLockAttempted.promise;
  assert.equal(translation.calls.length, 0);
  assert.equal(translation.events.some(([name]) =>
    name === "acp:summary-translation-ready"), false);

  releaseClear.resolve();
  assert.equal(await clear, true);
  await providerStarted.promise;
  assert.equal(translation.calls.length, 1);
  await translationPromise;

  const ready = translation.events.find(([name]) =>
    name === "acp:summary-translation-ready");
  assert.equal(ready?.[1]?.translation?.title, "新译题");
  assert.equal(cache.generation() === "clear-0", false);
  assert.equal((await cache.get(paper)).title, "新译题");
});

test("a remote clear during a lockless save fallback withholds the paid result", async () => {
  const store = createSummaryStore({
    raw: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
  });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const originalLock = store.lock.bind(store);
  let requireLockCalls = 0;
  store.lock = (key, task, options = {}) => {
    if (options.requireLock) {
      requireLockCalls += 1;
      if (requireLockCalls === 2) {
        // The durable request claim succeeds; another tab commits a clear
        // while the post-provider cache-save lock is unavailable.
        store.remoteSet(JSON.stringify({
          version: 2, clear_id: "clear-remote", items: [],
        }));
        return Promise.resolve(undefined);
      }
    }
    return originalLock(key, task, options);
  };
  const translation = harness({
    cache,
    handler: async () => ({ title: "新译题", abstract: "新译摘要" }),
  });

  await translation.mod.translateText(paper, null);

  assert.equal(translation.calls.length, 1);
  assert.equal(requireLockCalls, 2);
  assert.equal(cache.generation(), "clear-remote");
  assert.equal(translation.events.some(([name]) =>
    name === "acp:summary-translation-ready"), false);
});

test("an unreadable committed generation fails closed for a tab waiting on the lock", async () => {
  const lockManager = createWebLockManager();
  const store = createSummaryStore({
    raw: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
  });
  const caches = [
    createSummaryCache({ store, usageText: () => "" }),
    createSummaryCache({ store, usageText: () => "" }),
  ];
  store.failWrites(true);
  const localPaper = { id: "temporary", title: "Temporary", abstract: "Local only" };
  const localFingerprints = await caches[0].fingerprints(localPaper);
  await caches[0].save(localPaper, localFingerprints, {
    title: "临时标题", abstract: "临时摘要",
  });
  store.failWrites(false);
  assert.equal(store.isTemporary(store.keys.translationSummaries), true);

  const responseStarted = deferred();
  const releaseResponse = deferred();
  const events = [[], []];
  let requests = 0;
  const makeTranslation = (summaryCache, tabEvents, holdResponse) => createSummaryTranslation({
    link: {
      connected: true,
      capabilities: {},
      snapshot: () => ({ base: "https://svc", capabilities: {} }),
      isCurrent: () => true,
      request: async () => {
        requests += 1;
        if (holdResponse) {
          responseStarted.resolve();
          await releaseResponse.promise;
        }
        return { title: "译题", abstract: "译文摘要" };
      },
    },
    summaryCache,
    readProviderSettings: () => ({ model: "m" }),
    modelRequestErrorMessage: (error) => error.message,
    resolveCurrentPaper: async (currentPaper) => ({
      status: "current",
      paper: currentPaper,
      source: { key: "test/2026", hash: "current" },
    }),
    isCurrentSource: () => true,
    openWorkbench: () => {},
    onProviderError: () => {},
    dispatch: (name, detail) => tabEvents.push([name, detail]),
  });

  await withNavigatorLocks(lockManager, async () => {
    const first = makeTranslation(caches[0], events[0], true);
    const waiting = makeTranslation(caches[1], events[1], false);
    const firstRequest = first.translateText(paper, null);
    await responseStarted.promise;
    const waitingRequest = waiting.translateText(paper, null);
    await new Promise((resolve) => setTimeout(resolve, 0));

    store.setReadAvailable(false);
    releaseResponse.resolve();
    await Promise.all([firstRequest, waitingRequest]);
  });

  assert.equal(requests, 1);
  assert.ok(events[1].some(([name, detail]) =>
    name === "acp:translation-summary-state" && detail.error &&
    /无法确认/.test(detail.message)));
  assert.equal(events.some((tabEvents) =>
    tabEvents.some(([name]) => name === "acp:summary-translation-ready")), false);
});

test("an explicit retranslation skips cache reuse", async () => {
  const h = harness({
    cache: {
      fingerprints: async () => ({ title: "t", abstract: "a" }),
      generation: () => "clear-0",
      refreshGeneration: () => "clear-0",
      get: async () => ({ title: "已缓存标题", abstract: "已缓存摘要", stale: null }),
      save: async () => ({ persisted: true, evicted: 0, review_note: "" }),
    },
  });

  await h.mod.translateText(paper, null, { force: true });
  assert.equal(h.calls.length, 1);
  assert.ok(h.events.some(([name, detail]) =>
    name === "acp:translation-summary-state" && /重新翻译/.test(detail.message)));
});

test("paid summary translation fails closed when cross-tab locks are unavailable", async () => {
  const h = harness({ locks: null });
  await h.mod.translateText(paper, null);

  assert.equal(h.calls.length, 0);
  assert.ok(h.events.some(([name, detail]) =>
    name === "acp:translation-summary-state" && detail.error &&
    /未发送请求/.test(detail.message)));
});

test("result from a superseded connection is dropped, not saved", async () => {
  let release;
  let started;
  const startedRequest = new Promise((resolve) => { started = resolve; });
  const response = new Promise((resolve) => { release = resolve; });
  const h = harness({
    handler: async () => {
      started();
      return response;
    },
  });
  const pending = h.mod.translateText(paper, null);
  await startedRequest;
  h.setCurrent(false);
  release({ title_zh: "旧连接译文" });
  await pending;
  assert.equal(h.calls.length, 1);
  assert.ok(!h.events.some(([n]) => n === "acp:summary-translation-ready"));
  const states = h.events
    .filter(([name]) => name === "acp:translation-summary-state")
    .map(([, detail]) => detail);
  assert.equal(states[0].busy, true);
  assert.equal(states.at(-1).busy, false);
  assert.equal(states.at(-1).error, true);
  assert.match(states.at(-1).message, /连接已变更/);
});

test("a clear invalidates a pending result before it can be saved", async () => {
  let release;
  let started;
  const startedRequest = new Promise((resolve) => { started = resolve; });
  const response = new Promise((resolve) => { release = resolve; });
  let saves = 0;
  const h = harness({
    handler: async () => {
      started();
      return response;
    },
    saveHandler: async () => {
      saves += 1;
      return { persisted: true, evicted: 0, review_note: "" };
    },
  });
  const pending = h.mod.translateText(paper, null);
  await startedRequest;
  h.setGeneration("clear-1");
  release({ title_zh: "清除前的迟到译文" });
  await pending;
  assert.equal(saves, 0);
  assert.ok(!h.events.some(([name]) => name === "acp:summary-translation-ready"));
  assert.match(h.events.at(-1)[1].message, /另一标签页清除/);
  assert.equal(h.events.at(-1)[1].busy, false);
});

test("a locked cache write can reject a result cleared by another tab", async () => {
  const h = harness({ saveHandler: async () => null });
  await h.mod.translateText(paper, null);
  assert.ok(!h.events.some(([name]) => name === "acp:summary-translation-ready"));
  assert.match(h.events.at(-1)[1].message, /另一标签页清除/);
  assert.equal(h.events.at(-1)[1].error, true);
});

test("a queued old-generation save cannot restore memory after clear", async () => {
  const lockStarted = deferred();
  const releaseLock = deferred();
  const emptyCache = JSON.stringify({ version: 2, clear_id: "clear-0", items: [] });
  const store = createSummaryStore({ raw: emptyCache });
  const blocker = store.lock(store.keys.translationSummaries, async () => {
    lockStarted.resolve();
    await releaseLock.promise;
  });
  await lockStarted.promise;

  const cache = createSummaryCache({ store, usageText: () => "" });
  const oldGeneration = cache.generation();
  const save = cache.save(paper, { title: "t", abstract: "a" }, {
    title: "迟到标题", abstract: "迟到摘要",
  }, oldGeneration);
  const clear = cache.clear();
  releaseLock.resolve();
  await blocker;
  assert.equal(await save, null);
  assert.equal(await clear, true);
  assert.deepEqual(cache.list(), []);
  assert.equal(cache.count(), 0);
  assert.equal(await cache.get(paper), null);
  assert.deepEqual(cache.list(), []);
  assert.equal(cache.count(), 0);
});

test("remote clear event generation clears temporary memory despite a later write", async () => {
  const events = [];
  await withDocumentEvents(events, async () => {
    const oldPaper = { id: "old", title: "Old", abstract: "Abstract" };
    const oldFingerprints = await createSummaryCache({
      store: null, usageText: () => "",
    }).fingerprints(oldPaper);
    const oldRecord = {
      paper_id: oldPaper.id,
      title_digest: oldFingerprints.title,
      abstract_digest: oldFingerprints.abstract,
      source_title: "Old", title: "旧标题", abstract: "旧摘要", created_at: "old",
    };
    const store = createSummaryStore({
      raw: JSON.stringify({ version: 2, clear_id: "clear-0", items: [oldRecord] }),
    });
    const cache = createSummaryCache({ store, usageText: () => "" });
    await cache.get(oldPaper);
    store.failWrites(true);
    await cache.save(
      paper, { title: "c".repeat(64), abstract: "d".repeat(64) },
      { title: "当前标签页临时译文", abstract: "临时摘要" }, "clear-0",
    );
    assert.equal(store.isTemporary(store.keys.translationSummaries), true);
    assert.ok(cache.list().some((item) => item.id === paper.id));

    const clearValue = JSON.stringify({ version: 2, clear_id: "clear-remote", items: [] });
    const laterRecord = {
      paper_id: "later", title_digest: "e".repeat(64), abstract_digest: "f".repeat(64),
      source_title: "Later", title: "后续译文", abstract: "后续摘要", created_at: "later",
    };
    // The storage event is queued with the clear snapshot, while localStorage
    // already contains a subsequent write in that same clear generation.
    store.remoteSet(JSON.stringify({
      version: 2, clear_id: "clear-remote", items: [laterRecord],
    }));
    cache.onRemoteChange({
      key: store.keys.translationSummaries,
      oldValue: null,
      newValue: clearValue,
    });

    assert.equal(cache.generation(), "clear-remote");
    assert.equal(store.isTemporary(store.keys.translationSummaries), false);
    assert.ok(!cache.list().some((item) => item.id === paper.id));
    assert.ok(cache.list().some((item) => item.id === "later"));
    assert.equal(cache.count(), 1);
    assert.ok(events.some((event) => event.type === "acp:summary-translations-cleared"));
    assert.ok(events.some((event) => event.type === "acp:summary-translations-synced"));
  });
});

test("a delayed remote clear cannot reuse a complete translation from an older temporary snapshot", async () => {
  await withDocumentEvents([], async () => {
    const store = createSummaryStore({
      raw: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
    });
    const cache = createSummaryCache({ store, usageText: () => "" });
    const fingerprints = await cache.fingerprints(paper);

    store.failWrites(true);
    const oldEntry = await cache.save(
      paper, fingerprints, { title: "旧译题", abstract: "旧译摘要" }, "clear-0",
    );
    assert.equal(oldEntry.persisted, false);
    assert.equal(store.isTemporary(store.keys.translationSummaries), true);
    assert.equal((await cache.get(paper)).title, "旧译题");

    // localStorage now contains a clear from another tab, but its storage
    // event is delayed. The temporary session snapshot still has a complete
    // translation from the previous generation.
    store.failWrites(false);
    store.remoteSet(JSON.stringify({
      version: 2, clear_id: "clear-remote", items: [],
    }));

    const translation = harness({
      cache,
      handler: async () => ({ title: "新译题", abstract: "新译摘要" }),
    });
    await translation.mod.translateText(paper, null);

    assert.equal(translation.calls.length, 1);
    assert.equal(cache.generation(), "clear-remote");
    const ready = translation.events.find(([name]) =>
      name === "acp:summary-translation-ready");
    assert.equal(ready?.[1]?.translation?.title, "新译题");
    assert.equal((await cache.get(paper)).title, "新译题");
  });
});

test("ordinary get rejects a lockless translation after a remote clear without its storage event", async () => {
  const store = createSummaryStore({
    raw: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
    locksAvailable: false,
  });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const fingerprints = await cache.fingerprints(paper);
  const saved = await cache.save(paper, fingerprints, {
    title: "旧标签页译题", abstract: "旧标签页译文摘要",
  }, "clear-0");
  assert.equal(saved.lockUnavailable, true);
  assert.equal((await cache.get(paper)).title, "旧标签页译题");

  // Persist a remote clear but deliberately do not deliver its storage event.
  store.remoteSet(JSON.stringify({
    version: 2, clear_id: "clear-remote", items: [],
  }));

  assert.equal(await cache.get(paper), null);
  assert.equal(cache.generation(), "clear-remote");
  assert.deepEqual(cache.list(), []);
  assert.equal(cache.count(), 0);
});

test("cold cache reads reconcile a stale temporary generation before returning another paper", async () => {
  const remotePaper = {
    id: "cold-remote", title: "Remote source title", abstract: "Remote source abstract",
  };
  const oldFingerprints = await createSummaryCache({
    store: null, usageText: () => "",
  }).fingerprints(remotePaper);
  const oldRecord = {
    paper_id: remotePaper.id,
    title_digest: oldFingerprints.title,
    abstract_digest: oldFingerprints.abstract,
    source_title: remotePaper.title,
    title: "已清除的标题译文",
    abstract: "已清除的摘要译文",
    created_at: "old",
  };
  const store = createSummaryStore({
    raw: JSON.stringify({ version: 2, clear_id: "clear-0", items: [oldRecord] }),
  });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const localFingerprints = await cache.fingerprints(paper);
  store.failWrites(true);
  const local = await cache.save(paper, localFingerprints, {
    title: "本地临时译文", abstract: "本地临时摘要",
  }, "clear-0");
  assert.equal(local.persisted, false);
  assert.equal(store.isTemporary(store.keys.translationSummaries), true);
  assert.equal(cache.count(), 2);

  store.remoteSet(JSON.stringify({
    version: 2, clear_id: "clear-remote", items: [],
  }));

  // This paper has not been read into summaryMemory. A stale whole-cache
  // temporary snapshot must still be reconciled before its old translation
  // can escape through an ordinary cache lookup.
  assert.equal(await cache.get(remotePaper), null);
  assert.equal(cache.generation(), "clear-remote");
  assert.deepEqual(cache.list(), []);
  assert.equal(cache.count(), 0);
});

test("ordinary get rejects a warmed durable translation after a delayed remote clear", async () => {
  const fingerprints = await createSummaryCache({
    store: null, usageText: () => "",
  }).fingerprints(paper);
  const durableRecord = {
    paper_id: paper.id,
    title_digest: fingerprints.title,
    abstract_digest: fingerprints.abstract,
    source_title: paper.title,
    title: "持久译题",
    abstract: "持久译文摘要",
    created_at: "durable",
  };
  const store = createSummaryStore({
    raw: JSON.stringify({
      version: 2, clear_id: "clear-0", items: [durableRecord],
    }),
  });
  const cache = createSummaryCache({ store, usageText: () => "" });

  assert.equal((await cache.get(paper)).title, durableRecord.title);
  store.remoteSet(JSON.stringify({
    version: 2, clear_id: "clear-delayed", items: [],
  }));

  assert.equal(await cache.get(paper), null);
  assert.equal(cache.generation(), "clear-delayed");
  assert.deepEqual(cache.list(), []);
  assert.equal(cache.count(), 0);
});

test("a cold first lookup rejects a primed stale store memo after a remote clear", async () => {
  const fingerprints = await createSummaryCache({
    store: null, usageText: () => "",
  }).fingerprints(paper);
  const oldRecord = {
    paper_id: paper.id,
    title_digest: fingerprints.title,
    abstract_digest: fingerprints.abstract,
    source_title: paper.title,
    title: "已清除标题",
    abstract: "已清除摘要",
    created_at: "old",
  };
  const store = createSummaryStore({
    raw: JSON.stringify({
      version: 2, clear_id: "clear-0", items: [oldRecord],
    }),
  });
  // Prime localStore.get() without touching the summary-cache instance.
  assert.equal(store.get(store.keys.translationSummaries).includes("已清除标题"), true);
  const cache = createSummaryCache({ store, usageText: () => "" });

  // Another tab commits its clear, but its storage event is not delivered.
  store.remoteSet(JSON.stringify({
    version: 2, clear_id: "clear-remote", items: [],
  }));

  assert.equal(await cache.get(paper), null);
  assert.equal(cache.generation(), "clear-remote");
});

test("a first stored-cache lookup fails closed when persisted generation is unreadable", async () => {
  const fingerprints = await createSummaryCache({
    store: null, usageText: () => "",
  }).fingerprints(paper);
  const store = createSummaryStore({
    raw: JSON.stringify({
      version: 2,
      clear_id: "clear-0",
      items: [{
        paper_id: paper.id,
        title_digest: fingerprints.title,
        abstract_digest: fingerprints.abstract,
        source_title: paper.title,
        title: "不可确认的标题",
        abstract: "不可确认的摘要",
        created_at: "old",
      }],
    }),
  });
  store.get(store.keys.translationSummaries);
  store.setReadAvailable(false);
  const cache = createSummaryCache({ store, usageText: () => "" });

  assert.equal(await cache.get(paper), null);
});

test("legacy translations stay hidden and uncounted until their whole source is verified", async () => {
  const legacyPaper = { id: "legacy", title: "Current title", abstract: "Current abstract" };
  const sourceCache = createSummaryCache({ store: null, usageText: () => "" });
  const fingerprints = await sourceCache.fingerprints(legacyPaper);
  const makeLegacy = (sourceDigest) => ({
    paper_id: legacyPaper.id,
    source_digest: sourceDigest,
    title: "旧格式标题译文",
    abstract: "旧格式摘要译文",
    created_at: "legacy",
  });

  await withDocumentEvents([], async () => {
    for (const locksAvailable of [true, false]) {
      const validStore = createSummaryStore({
        raw: JSON.stringify({ version: 1, items: [makeLegacy(fingerprints.legacy)] }),
        locksAvailable,
      });
      const validCache = createSummaryCache({ store: validStore, usageText: () => "" });
      assert.deepEqual(validCache.list(), []);
      assert.equal(validCache.count(), 0);
      const upgraded = await validCache.get(legacyPaper);
      assert.equal(upgraded.title, "旧格式标题译文");
      assert.equal(validCache.list()[0].sourceTitle, legacyPaper.title);
      assert.equal(validCache.count(), 1);

      const staleStore = createSummaryStore({
        raw: JSON.stringify({ version: 1, items: [makeLegacy("0".repeat(64))] }),
        locksAvailable,
      });
      const staleCache = createSummaryCache({ store: staleStore, usageText: () => "" });
      assert.deepEqual(staleCache.list(), []);
      assert.equal(staleCache.count(), 0);
      const stale = await staleCache.get(legacyPaper);
      assert.equal(stale.stale, "both");
      assert.deepEqual(staleCache.list(), []);
      assert.equal(staleCache.count(), 0);
    }
  });
});

test("a queued legacy upgrade cannot restore a translation after a committed clear", async () => {
  const legacyPaper = { id: "legacy-clear-race", title: "Current title", abstract: "Current abstract" };
  const fingerprintCache = createSummaryCache({ store: null, usageText: () => "" });
  const fingerprints = await fingerprintCache.fingerprints(legacyPaper);
  const legacyRecord = {
    paper_id: legacyPaper.id,
    source_digest: fingerprints.legacy,
    title: "旧格式标题译文",
    abstract: "旧格式摘要译文",
    created_at: "legacy",
  };
  const store = createSummaryStore({
    raw: JSON.stringify({ version: 1, items: [legacyRecord] }),
  });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const lockEntered = deferred();
  const migrationQueued = deferred();
  const releaseClear = deferred();
  const originalLock = store.lock.bind(store);
  let holdClear = true;
  store.lock = (key, task, options = {}) => {
    if (holdClear) {
      holdClear = false;
      return originalLock(key, async () => {
        lockEntered.resolve();
        await releaseClear.promise;
        return task();
      }, options);
    }
    if (options.requireLock) migrationQueued.resolve();
    return originalLock(key, task, options);
  };

  await withDocumentEvents([], async () => {
    const clear = cache.clear();
    await lockEntered.promise;
    const lookup = cache.get(legacyPaper);
    await migrationQueued.promise;

    releaseClear.resolve();
    assert.equal(await clear, true);
    assert.equal(await lookup, null);
    assert.deepEqual(cache.list(), []);
    assert.equal(cache.count(), 0);
    assert.equal(cache.hasEntries(), false);
    assert.deepEqual(JSON.parse(store.persisted()).items, []);
  });
});

test("a queued legacy upgrade adopts a same-generation modern replacement", async () => {
  const currentPaper = {
    id: "legacy-replaced", title: "Current title", abstract: "Current abstract",
  };
  const fingerprintCache = createSummaryCache({ store: null, usageText: () => "" });
  const fingerprints = await fingerprintCache.fingerprints(currentPaper);
  const legacyRecord = {
    paper_id: currentPaper.id,
    source_digest: fingerprints.legacy,
    title: "旧版标题译文",
    abstract: "旧版摘要译文",
    created_at: "legacy",
  };
  const legacySnapshot = JSON.stringify({ version: 1, items: [legacyRecord] });
  const lockEntered = deferred();
  const migrationQueued = deferred();
  const releaseLock = deferred();
  const store = createSummaryStore({
    raw: legacySnapshot,
    onLockRequest: ({ requireLock }) => {
      if (requireLock) migrationQueued.resolve();
    },
  });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const blocker = store.lock(store.keys.translationSummaries, async () => {
    lockEntered.resolve();
    await releaseLock.promise;
  });
  await lockEntered.promise;

  const lookup = cache.get(currentPaper);
  await migrationQueued.promise;

  const modernRecord = {
    paper_id: currentPaper.id,
    title_digest: fingerprints.title,
    abstract_digest: fingerprints.abstract,
    source_title: currentPaper.title,
    title: "新版本标题译文",
    abstract: "新版本摘要译文",
    created_at: "modern",
  };
  const modernSnapshot = JSON.stringify({
    version: 2, clear_id: "", items: [modernRecord],
  });
  store.remoteSet(modernSnapshot);
  releaseLock.resolve();
  await blocker;

  const adopted = await lookup;
  assert.equal(adopted.title, modernRecord.title);
  assert.equal(adopted.abstract, modernRecord.abstract);
  assert.equal(adopted.stale, null);
  assert.deepEqual(cache.list(), [{
    id: currentPaper.id, title: modernRecord.title, sourceTitle: currentPaper.title,
  }]);
  assert.equal(cache.count(), 1);
  assert.equal(store.persisted(), modernSnapshot);
});

test("temporary cache snapshots never overwrite a remote commit or clear", async () => {
  const paperA = { id: "temporary-a", title: "A", abstract: "Abstract A" };
  const paperB = { id: "temporary-b", title: "B", abstract: "Abstract B" };
  const paperC = { id: "temporary-c", title: "C", abstract: "Abstract C" };
  const emptyCache = JSON.stringify({ version: 2, clear_id: "clear-0", items: [] });
  const store = createSummaryStore({ raw: emptyCache });
  const cache = createSummaryCache({ store, usageText: () => "" });

  store.failWrites(true);
  const aFingerprints = await cache.fingerprints(paperA);
  const first = await cache.save(
    paperA, aFingerprints, { title: "甲", abstract: "摘要甲" }, "clear-0",
  );
  assert.equal(first.persisted, false);
  assert.equal(store.isTemporary(store.keys.translationSummaries), true);

  const remoteRecord = {
    paper_id: "remote",
    title_digest: "a".repeat(64),
    abstract_digest: "b".repeat(64),
    source_title: "Remote title",
    title: "远程标题",
    abstract: "远程摘要",
    created_at: "remote",
  };
  const remoteCommit = JSON.stringify({
    version: 2, clear_id: "clear-0", items: [remoteRecord],
  });
  store.remoteSet(remoteCommit);
  const events = [];
  await withDocumentEvents(events, async () => {
    cache.onRemoteChange({
      key: store.keys.translationSummaries, oldValue: emptyCache, newValue: remoteCommit,
    });
  });
  assert.ok(cache.list().some((item) => item.id === paperA.id));
  assert.ok(cache.list().some((item) => item.id === "remote"));
  assert.equal(store.persisted(), remoteCommit);

  store.failWrites(false);
  const bFingerprints = await cache.fingerprints(paperB);
  const second = await cache.save(
    paperB, bFingerprints, { title: "乙", abstract: "摘要乙" }, "clear-0",
  );
  assert.equal(second.persisted, false);
  assert.equal(store.persisted(), remoteCommit);
  assert.ok(cache.list().some((item) => item.id === paperA.id));
  assert.ok(cache.list().some((item) => item.id === paperB.id));

  const remoteClear = JSON.stringify({
    version: 2, clear_id: "clear-remote", items: [],
  });
  store.remoteSet(remoteClear);
  const cFingerprints = await cache.fingerprints(paperC);
  await cache.save(
    paperC, cFingerprints, { title: "丙", abstract: "摘要丙" }, "clear-0",
  );
  assert.equal(store.persisted(), remoteClear);
  await withDocumentEvents(events, async () => {
    cache.onRemoteChange({
      key: store.keys.translationSummaries, oldValue: remoteCommit, newValue: remoteClear,
    });
    assert.equal(cache.generation(), "clear-remote");
    assert.deepEqual(cache.list(), []);
    assert.equal(cache.count(), 0);
  });
  assert.ok(events.some((event) => event.type === "acp:summary-translations-cleared"));
  assert.ok(events.some((event) => event.type === "acp:summary-translations-synced"));
});

test("a delayed storage event cannot trigger a duplicate request from a temporary cache", async () => {
  const paperWithRemoteTranslation = {
    id: "remote-same-paper", title: "Current title", abstract: "Current abstract",
  };
  const empty = JSON.stringify({ version: 2, clear_id: "clear-0", items: [] });
  const shared = { persisted: empty };
  const localStore = createSummaryStore({ shared });
  const remoteStore = createSummaryStore({ shared });
  const localCache = createSummaryCache({ store: localStore, usageText: () => "" });
  const remoteCache = createSummaryCache({ store: remoteStore, usageText: () => "" });

  localStore.failWrites(true);
  const localFingerprints = await localCache.fingerprints(paperWithRemoteTranslation);
  await localCache.save(
    paperWithRemoteTranslation, localFingerprints,
    { title: "较旧的临时译文", abstract: "较旧的临时摘要" }, "clear-0",
  );
  const remoteFingerprints = await remoteCache.fingerprints(paperWithRemoteTranslation);
  await remoteCache.save(
    paperWithRemoteTranslation, remoteFingerprints,
    { title: "已提交的译文", abstract: "已提交的摘要" }, "clear-0",
  );
  assert.notEqual(shared.persisted, empty);

  // No storage event was delivered. A refresh under the paper's translation
  // lock must merge the same-generation commit before deciding to call the provider.
  const h = harness({ cache: localCache });
  await h.mod.translateText(paperWithRemoteTranslation, null);
  assert.equal(h.calls.length, 0);
  const ready = h.events.find(([name]) => name === "acp:summary-translation-ready");
  assert.equal(ready[1].translation.title, "已提交的译文");
});

test("temporary paid translations survive version conflicts and a full remote cache", async () => {
  const currentPaper = {
    id: "same-paper-different-version", title: "Current title", abstract: "Current abstract",
  };
  const oldPaper = {
    ...currentPaper, title: "Previous title", abstract: "Previous abstract",
  };
  const fingerprintCache = createSummaryCache({ store: null, usageText: () => "" });
  const currentFingerprints = await fingerprintCache.fingerprints(currentPaper);
  const oldFingerprints = await fingerprintCache.fingerprints(oldPaper);

  // Another tab committed a different source version under the same paper ID
  // after this tab's storage write failed. The current tab's paid result must
  // remain available and pass the normal source-fingerprint check.
  {
    const empty = JSON.stringify({ version: 2, clear_id: "clear-0", items: [] });
    const shared = { persisted: empty };
    const localStore = createSummaryStore({ shared });
    const remoteStore = createSummaryStore({ shared });
    const localCache = createSummaryCache({ store: localStore, usageText: () => "" });
    const remoteCache = createSummaryCache({ store: remoteStore, usageText: () => "" });

    localStore.failWrites(true);
    await localCache.save(
      currentPaper, currentFingerprints,
      { title: "当前版本译文", abstract: "当前版本摘要" }, "clear-0",
    );
    await remoteCache.save(
      oldPaper, oldFingerprints,
      { title: "旧版本译文", abstract: "旧版本摘要" }, "clear-0",
    );

    const h = harness({ cache: localCache });
    await h.mod.translateText(currentPaper, null);
    assert.equal(h.calls.length, 0);
    const ready = h.events.find(([name]) => name === "acp:summary-translation-ready");
    assert.equal(ready[1].translation.title, "当前版本译文");
  }

  // A full committed cache can push a temporary record out of the merged
  // snapshot. It must still be reusable in this tab instead of being charged
  // for again merely because the cache bound was reached elsewhere.
  {
    const fillers = Array.from({ length: 500 }, (_, index) => ({
      paper_id: `remote-${index}`,
      title_digest: "a".repeat(64),
      abstract_digest: "b".repeat(64),
      source_title: `Remote ${index}`,
      title: `译题 ${index}`,
      abstract: `译文摘要 ${index}`,
      created_at: `remote-${index}`,
    }));
    const shared = {
      persisted: JSON.stringify({ version: 2, clear_id: "clear-0", items: fillers }),
    };
    const localStore = createSummaryStore({ shared });
    const localCache = createSummaryCache({ store: localStore, usageText: () => "" });
    localStore.failWrites(true);
    await localCache.save(
      currentPaper, currentFingerprints,
      { title: "当前版本译文", abstract: "当前版本摘要" }, "clear-0",
    );
    assert.equal(JSON.parse(shared.persisted).items.length, 500);

    const h = harness({ cache: localCache });
    await h.mod.translateText(currentPaper, null);
    assert.equal(h.calls.length, 0);
    const ready = h.events.find(([name]) => name === "acp:summary-translation-ready");
    assert.equal(ready[1].translation.title, "当前版本译文");
  }
});

test("stale pruning and legacy upgrades stay temporary across queued remote writes", async () => {
  const stalePaper = { id: "stale-temporary", title: "Current title", abstract: "Current abstract" };
  const legacyPaper = { id: "legacy-temporary", title: "Legacy title", abstract: "Legacy abstract" };
  const localPaper = { id: "local-temporary", title: "Local title", abstract: "Local abstract" };
  const remoteRecord = {
    paper_id: "remote-commit",
    title_digest: "a".repeat(64),
    abstract_digest: "b".repeat(64),
    source_title: "Remote title",
    title: "远程标题",
    abstract: "远程摘要",
    created_at: "remote",
  };

  for (const operation of ["prune", "legacy-upgrade"]) {
    for (const remoteChange of ["commit", "clear"]) {
      const fingerprintCache = createSummaryCache({ store: null, usageText: () => "" });
      const legacyFingerprints = await fingerprintCache.fingerprints(legacyPaper);
      const staleRecord = {
        paper_id: stalePaper.id,
        title_digest: "0".repeat(64),
        abstract_digest: "1".repeat(64),
        source_title: "Old title",
        title: "过期标题",
        abstract: "过期摘要",
        created_at: "old",
      };
      const legacyRecord = {
        paper_id: legacyPaper.id,
        source_digest: legacyFingerprints.legacy,
        title: "旧格式标题",
        abstract: "旧格式摘要",
        created_at: "legacy",
      };
      const initial = operation === "prune"
        ? JSON.stringify({ version: 2, clear_id: "clear-0", items: [staleRecord] })
        : JSON.stringify({ version: 1, items: [legacyRecord] });
      const clearId = operation === "prune" ? "clear-0" : "";
      const store = createSummaryStore({ raw: initial });
      const cache = createSummaryCache({ store, usageText: () => "" });
      const events = [];

      await withDocumentEvents(events, async () => {
        store.failWrites(true);
        const localFingerprints = await cache.fingerprints(localPaper);
        await cache.save(localPaper, localFingerprints, {
          title: "本地临时标题", abstract: "本地临时摘要",
        }, clearId);
        assert.equal(store.isTemporary(store.keys.translationSummaries), true);

        const remote = remoteChange === "commit"
          ? JSON.stringify({ version: 2, clear_id: clearId, items: [remoteRecord] })
          : JSON.stringify({ version: 2, clear_id: "remote-clear", items: [] });
        store.remoteSet(remote);
        store.failWrites(false);

        if (operation === "prune") {
          const stale = await cache.get(stalePaper);
          if (remoteChange === "clear") assert.equal(stale, null);
          else assert.equal(
            stale?.stale,
            "both",
            JSON.stringify({
              operation, remoteChange, stale, generation: cache.generation(),
              snapshot: JSON.parse(store.get()).items.map((item) => item.paper_id),
              temporary: store.isTemporary(store.keys.translationSummaries),
            }),
          );
        } else {
          const legacy = await cache.get(legacyPaper);
          if (remoteChange === "clear") {
            // A committed remote clear retires every old-generation row,
            // including a v1 record queued for migration in this tab.
            assert.equal(legacy, null);
          } else {
            assert.equal(legacy.title, "旧格式标题");
          }
        }
        // The delayed storage event may not have run yet, but pruning and
        // schema migration must never write their stale temporary snapshot
        // over the already committed remote value.
        assert.equal(store.persisted(), remote);
        assert.equal(store.isTemporary(store.keys.translationSummaries), true);

        cache.onRemoteChange({
          key: store.keys.translationSummaries,
          oldValue: initial,
          newValue: remote,
        });
        assert.equal(store.persisted(), remote);
        if (remoteChange === "clear") {
          assert.equal(cache.generation(), "remote-clear");
          assert.deepEqual(cache.list(), []);
          assert.equal(cache.count(), 0);
        } else {
          assert.ok(cache.list().some((item) => item.id === "remote-commit"));
          assert.ok(cache.list().some((item) => item.id === localPaper.id));
        }
      });
    }
  }
});

test("a failed local clear is not undone by an old-generation remote write", async () => {
  const oldRecord = {
    paper_id: "already-cleared-locally",
    title_digest: "a".repeat(64),
    abstract_digest: "b".repeat(64),
    source_title: "Old title",
    title: "旧标题",
    abstract: "旧摘要",
    created_at: "old",
  };
  const oldCache = JSON.stringify({ version: 2, clear_id: "clear-0", items: [oldRecord] });
  const store = createSummaryStore({ raw: oldCache });
  const cache = createSummaryCache({ store, usageText: () => "" });
  assert.equal(cache.count(), 1);

  store.failWrites(true);
  assert.equal(await cache.clear(), false);
  assert.notEqual(cache.generation(), "clear-0");
  assert.equal(cache.count(), 0);
  assert.deepEqual(cache.list(), []);

  const remoteRecord = {
    ...oldRecord,
    paper_id: "remote-old-generation",
    title: "另一个标签页的译文",
  };
  const staleRemoteWrite = JSON.stringify({
    version: 2, clear_id: "clear-0", items: [oldRecord, remoteRecord],
  });
  store.remoteSet(staleRemoteWrite);
  cache.onRemoteChange({
    key: store.keys.translationSummaries, oldValue: oldCache, newValue: staleRemoteWrite,
  });

  assert.equal(store.persisted(), staleRemoteWrite);
  assert.notEqual(cache.generation(), "clear-0");
  assert.equal(cache.count(), 0);
  assert.deepEqual(cache.list(), []);
});

test("a delayed clear event cannot rewind a newer local clear generation", async () => {
  const oldCache = JSON.stringify({
    version: 2,
    clear_id: "clear-0",
    items: [],
  });
  const store = createSummaryStore({ raw: oldCache });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const earlierClear = JSON.stringify({
    version: 2,
    clear_id: "clear-event-earlier",
    items: [],
  });
  const events = [];

  assert.equal(await cache.clear(), true);
  const latestGeneration = cache.generation();
  assert.notEqual(latestGeneration, "clear-0");
  assert.notEqual(latestGeneration, "clear-event-earlier");
  await withDocumentEvents(events, async () => {
    const fingerprints = await cache.fingerprints(paper);
    const saved = await cache.save(paper, fingerprints, {
      title: "新标题", abstract: "新摘要",
    }, latestGeneration);
    assert.equal(saved.persisted, true);

    cache.onRemoteChange({
      key: store.keys.translationSummaries,
      oldValue: oldCache,
      newValue: earlierClear,
    });
    assert.equal(cache.generation(), latestGeneration);
    assert.equal((await cache.get(paper)).title, "新标题");
    assert.equal(JSON.parse(store.persisted()).items[0].title, "新标题");
    assert.ok(!events.some((event) => event.type === "acp:summary-translations-cleared"));
  });
});

test("a delayed old clear preserves a paid session-only translation in the newer generation", async () => {
  const oldCache = JSON.stringify({
    version: 2, clear_id: "clear-0", items: [],
  });
  const firstClear = JSON.stringify({
    version: 2, clear_id: "clear-event-earlier", items: [],
  });
  const store = createSummaryStore({ raw: oldCache });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const events = [];

  await withDocumentEvents(events, async () => {
    // Another tab's G0 -> G1 clear is queued while this tab commits G2.
    store.remoteSet(firstClear);
    assert.equal(await cache.clear(), true);
    const latestGeneration = cache.generation();
    assert.notEqual(latestGeneration, "clear-event-earlier");

    store.failWrites(true);
    const fingerprints = await cache.fingerprints(paper);
    const saved = await cache.save(
      paper, fingerprints, { title: "G2 标题译文", abstract: "G2 摘要译文" },
      latestGeneration,
    );
    assert.equal(saved.persisted, false);
    assert.equal(cache.generation(), latestGeneration);
    assert.equal((await cache.get(paper)).title, "G2 标题译文");

    // The delayed payload describes G1, but localStorage and this tab's
    // only copy of the paid result are both already in G2.
    cache.onRemoteChange({
      key: store.keys.translationSummaries,
      oldValue: oldCache,
      newValue: firstClear,
    });

    assert.equal(cache.generation(), latestGeneration);
    assert.equal((await cache.get(paper)).title, "G2 标题译文");
    assert.ok(cache.list().some((item) => item.id === paper.id));
    assert.ok(!events.some((event) => event.type === "acp:summary-translations-cleared"));
  });
});

test("a delayed current clear preserves a paid session-only translation in its generation", async () => {
  const oldCache = JSON.stringify({
    version: 2, clear_id: "clear-0", items: [],
  });
  const firstClear = JSON.stringify({
    version: 2, clear_id: "clear-event-first", items: [],
  });
  const store = createSummaryStore({ raw: oldCache });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const events = [];

  await withDocumentEvents(events, async () => {
    // Queue G0 -> G1, then commit G2 in this tab before its event is handled.
    store.remoteSet(firstClear);
    assert.equal(await cache.clear(), true);
    const latestGeneration = cache.generation();
    const secondClear = store.persisted();
    assert.equal(JSON.parse(secondClear).clear_id, latestGeneration);
    assert.deepEqual(JSON.parse(secondClear).items, []);

    store.failWrites(true);
    const fingerprints = await cache.fingerprints(paper);
    const saved = await cache.save(
      paper, fingerprints, { title: "当前代标题译文", abstract: "当前代摘要译文" },
      latestGeneration,
    );
    assert.equal(saved.persisted, false);

    // This event's clear ID equals G2: the clear is still queued, while the
    // paid translation was saved later within that same generation.
    cache.onRemoteChange({
      key: store.keys.translationSummaries,
      oldValue: firstClear,
      newValue: secondClear,
    });

    assert.equal(cache.generation(), latestGeneration);
    assert.equal((await cache.get(paper)).title, "当前代标题译文");
    assert.ok(cache.list().some((item) => item.id === paper.id));
    assert.ok(!events.some((event) => event.type === "acp:summary-translations-cleared"));
  });
});

test("a delayed clear preserves a paid lockless result saved in its generation", async () => {
  const oldCache = JSON.stringify({ version: 2, clear_id: "clear-0", items: [] });
  const currentClear = JSON.stringify({
    version: 2, clear_id: "clear-lockless", items: [],
  });
  const store = createSummaryStore({ raw: oldCache, locksAvailable: false });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const fingerprints = await cache.fingerprints(paper);
  store.remoteSet(currentClear);

  const saved = await cache.save(
    paper, fingerprints,
    { title: "锁外标题译文", abstract: "锁外摘要译文" },
    "clear-lockless",
  );
  assert.equal(saved.persisted, false);
  assert.equal(saved.lockUnavailable, true);
  assert.equal(store.isTemporary(store.keys.translationSummaries), false);

  const events = [];
  await withDocumentEvents(events, async () => {
    cache.onRemoteChange({
      key: store.keys.translationSummaries,
      oldValue: oldCache,
      newValue: currentClear,
    });

    assert.equal(cache.generation(), "clear-lockless");
    assert.equal((await cache.get(paper)).title, "锁外标题译文");
    assert.ok(cache.list().some((item) => item.id === paper.id));
    assert.equal(cache.count(), 1);
    assert.ok(!events.some((event) => event.type === "acp:summary-translations-cleared"));
  });
});

test("a delayed current clear does not notify consumers after a paid result is persisted", async () => {
  const oldCache = JSON.stringify({ version: 2, clear_id: "clear-0", items: [] });
  const firstClear = JSON.stringify({
    version: 2, clear_id: "clear-event-first", items: [],
  });
  const store = createSummaryStore({ raw: oldCache });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const events = [];

  await withDocumentEvents(events, async () => {
    store.remoteSet(firstClear);
    assert.equal(await cache.clear(), true);
    const latestGeneration = cache.generation();
    const currentClear = store.persisted();
    assert.equal(JSON.parse(currentClear).clear_id, latestGeneration);

    const fingerprints = await cache.fingerprints(paper);
    const saved = await cache.save(paper, fingerprints, {
      title: "当前代标题译文", abstract: "当前代摘要译文",
    }, latestGeneration);
    assert.equal(saved.persisted, true);

    // The clear event has the current generation ID, but its empty payload
    // predates this durable translation in that generation.
    cache.onRemoteChange({
      key: store.keys.translationSummaries,
      oldValue: firstClear,
      newValue: currentClear,
    });

    assert.equal(cache.generation(), latestGeneration);
    assert.equal((await cache.get(paper)).title, "当前代标题译文");
    assert.ok(!events.some((event) => event.type === "acp:summary-translations-cleared"));
  });
});

test("a delayed clear reconciles an old temporary snapshot to the latest committed generation", async () => {
  await withDocumentEvents([], async () => {
    const oldCache = JSON.stringify({ version: 2, clear_id: "clear-0", items: [] });
    const store = createSummaryStore({ raw: oldCache });
    const cache = createSummaryCache({ store, usageText: () => "" });
    const oldFingerprints = await cache.fingerprints(paper);

    store.failWrites(true);
    await cache.save(paper, oldFingerprints, {
      title: "旧代临时标题", abstract: "旧代临时摘要",
    }, "clear-0");
    assert.equal(store.isTemporary(store.keys.translationSummaries), true);

    const delayedClear = JSON.stringify({
      version: 2, clear_id: "clear-event", items: [],
    });
    const laterRecord = {
      paper_id: "later-generation",
      title_digest: "a".repeat(64),
      abstract_digest: "b".repeat(64),
      source_title: "Later generation",
      title: "后续代标题",
      abstract: "后续代摘要",
      created_at: "later",
    };
    const latestCommit = JSON.stringify({
      version: 2, clear_id: "clear-latest", items: [laterRecord],
    });
    store.failWrites(false);
    store.remoteSet(delayedClear);
    store.remoteSet(latestCommit);

    cache.onRemoteChange({
      key: store.keys.translationSummaries,
      oldValue: oldCache,
      newValue: delayedClear,
    });

    assert.equal(cache.generation(), "clear-latest");
    assert.equal(store.isTemporary(store.keys.translationSummaries), false);
    assert.equal(store.persisted(), latestCommit);
    assert.deepEqual(cache.list(), [{
      id: "later-generation",
      title: "后续代标题",
      sourceTitle: "Later generation",
    }]);
    assert.equal(cache.count(), 1);
    assert.equal(await cache.get(paper), null);
  });
});

test("stale modern entries stop counting when storage cannot obtain a prune lock", async () => {
  const currentPaper = { id: "stale-modern", title: "Corrected title", abstract: "Corrected abstract" };
  const store = createSummaryStore({
    raw: JSON.stringify({
      version: 2,
      clear_id: "clear-0",
      items: [{
        paper_id: currentPaper.id,
        title_digest: "0".repeat(64),
        abstract_digest: "1".repeat(64),
        source_title: "Old title",
        title: "过期标题",
        abstract: "过期摘要",
        created_at: "old",
      }],
    }),
    locksAvailable: false,
  });
  const cache = createSummaryCache({ store, usageText: () => "" });

  // Before this paper is read, the synchronous Settings count reports stored
  // records, not records verified against a currently loaded source snapshot.
  assert.equal(cache.count(), 1);
  assert.deepEqual(await cache.get(currentPaper), {
    paper_id: currentPaper.id, title: "", abstract: "", stale: "both",
  });
  assert.deepEqual(cache.list(), []);
  assert.equal(cache.count(), 0);
  assert.equal(cache.hasEntries(), true);
  assert.ok(JSON.parse(store.persisted()).items.length > 0);
  assert.equal(await cache.clear(), true);
  assert.equal(cache.hasEntries(), false);
  assert.equal(JSON.parse(store.persisted()).items.length, 0);
});

test("a stale marker can recover if the same source returns during the session", async () => {
  const originalPaper = { id: "same-source", title: "Original title", abstract: "Original abstract" };
  const stalePaper = { id: originalPaper.id, title: "Corrected title", abstract: "Corrected abstract" };
  const originalFingerprints = await createSummaryCache({
    store: null, usageText: () => "",
  }).fingerprints(originalPaper);
  const store = createSummaryStore({
    raw: JSON.stringify({
      version: 2,
      clear_id: "clear-0",
      items: [{
        paper_id: originalPaper.id,
        title_digest: originalFingerprints.title,
        abstract_digest: originalFingerprints.abstract,
        source_title: originalPaper.title,
        title: "Paid title translation",
        abstract: "Paid abstract translation",
        created_at: "old",
      }],
    }),
    locksAvailable: false,
  });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const original = JSON.parse(store.persisted()).items[0];
  const stale = await cache.get(stalePaper);
  assert.equal(stale.stale, "both");
  assert.deepEqual(cache.list(), []);

  store.setLocksAvailable(true);
  const restored = await cache.get(originalPaper);
  assert.equal(restored.title, original.title);
  assert.equal(restored.abstract, original.abstract);
  assert.equal(restored.stale, null);
  assert.equal(cache.list()[0].id, originalPaper.id);
});

test("ordinary stale-source reads retain newer paid records without request order", async () => {
  const currentPaper = {
    id: "newer-paid", title: "Current title", abstract: "Current abstract",
  };
  const fingerprints = await createSummaryCache({
    store: null, usageText: () => "",
  }).fingerprints(currentPaper);
  const newerRecord = {
    paper_id: currentPaper.id,
    title_digest: fingerprints.title,
    abstract_digest: fingerprints.abstract,
    source_title: currentPaper.title,
    title: "付费的新标题译文",
    abstract: "付费的新摘要译文",
    created_at: "newer-paid-record",
  };
  const snapshot = JSON.stringify({
    version: 2, clear_id: "clear-0", items: [newerRecord],
  });
  const store = createSummaryStore({ raw: snapshot });
  const cache = createSummaryCache({ store, usageText: () => "" });

  const abstractStale = await cache.get({
    id: currentPaper.id,
    title: currentPaper.title,
    abstract: "Older abstract",
  });
  assert.equal(abstractStale.title, newerRecord.title);
  assert.equal(abstractStale.abstract, "");
  assert.equal(abstractStale.stale, "abstract");

  const oldPaper = {
    id: currentPaper.id, title: "Older title", abstract: "Older abstract",
  };
  const fullyStale = await cache.get(oldPaper);
  assert.equal(fullyStale.title, "");
  assert.equal(fullyStale.abstract, "");
  assert.equal(fullyStale.stale, "both");
  assert.equal(store.persisted(), snapshot);
  assert.deepEqual(JSON.parse(store.persisted()).items, [newerRecord]);

  const restored = await cache.get(currentPaper);
  assert.equal(restored.title, newerRecord.title);
  assert.equal(restored.abstract, newerRecord.abstract);
  assert.equal(restored.stale, null);
  assert.equal(cache.list()[0]?.title, newerRecord.title);
});

test("a v1-to-empty cache upgrade does not look like a user clear", async () => {
  const legacySnapshot = JSON.stringify({
    version: 1,
    items: [{
      paper_id: "old-record",
      source_digest: "a".repeat(64),
      title: "Old title",
      abstract: "Old abstract",
      created_at: "old",
    }],
  });
  const store = createSummaryStore({ raw: legacySnapshot, locksAvailable: false });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const localPaper = { id: "session-only", title: "Local title", abstract: "Local abstract" };
  const fingerprints = await cache.fingerprints(localPaper);
  const events = [];

  await withDocumentEvents(events, async () => {
    await cache.save(localPaper, fingerprints, {
      title: "本地译题", abstract: "本地译文摘要",
    });
    const migratedEmpty = JSON.stringify({ version: 2, clear_id: "", items: [] });
    store.remoteSet(migratedEmpty);
    cache.onRemoteChange({
      key: store.keys.translationSummaries,
      oldValue: legacySnapshot,
      newValue: migratedEmpty,
    });
    assert.deepEqual(cache.list().map((item) => item.id), [localPaper.id]);
    assert.equal(cache.count(), 1);

    const actualClear = JSON.stringify({ version: 2, clear_id: "clear-after-v1", items: [] });
    store.remoteSet(actualClear);
    cache.onRemoteChange({
      key: store.keys.translationSummaries,
      oldValue: migratedEmpty,
      newValue: actualClear,
    });
    assert.deepEqual(cache.list(), []);
    assert.equal(cache.count(), 0);
  });
});

test("an older-source lookup does not request or prune a newer record found while waiting", async () => {
  const lockStarted = deferred();
  const releaseLock = deferred();
  const pruneQueued = deferred();
  const stalePaper = { id: "stale", title: "Old title", abstract: "Shared abstract" };
  const currentPaper = { id: "stale", title: "Current title", abstract: "Shared abstract" };
  const currentFingerprints = await createSummaryCache({
    store: null, usageText: () => "",
  }).fingerprints(currentPaper);
  const staleRecord = {
    paper_id: stalePaper.id,
    title_digest: "0".repeat(64),
    abstract_digest: "1".repeat(64),
    source_title: "Oldest title",
    request_order: { started_at: 0, request_id: "earliest" },
    title: "Old translation",
    abstract: "Old abstract translation",
    created_at: "old",
  };
  const store = createSummaryStore({
    raw: JSON.stringify({ version: 2, clear_id: "clear-0", items: [staleRecord] }),
    onLockRequest: ({ requireLock }) => {
      if (requireLock) pruneQueued.resolve();
    },
  });
  const blocker = store.lock(store.keys.translationSummaries, async () => {
    lockStarted.resolve();
    await releaseLock.promise;
  });
  await lockStarted.promise;
  const cache = createSummaryCache({ store, usageText: () => "" });
  const translation = harness({
    cache,
    handler: async () => {
      assert.fail("the older source must not issue a request after a newer save");
    },
  });
  const lookup = translation.mod.translateText(stalePaper, null);
  await pruneQueued.promise;

  const newerRecord = {
    paper_id: stalePaper.id,
    title_digest: currentFingerprints.title,
    abstract_digest: currentFingerprints.abstract,
    source_title: currentPaper.title,
    request_order: { started_at: Number.MAX_SAFE_INTEGER, request_id: "newest" },
    title: "New translation",
    abstract: "New abstract translation",
    created_at: "new",
  };
  store.remoteSet(JSON.stringify({
    version: 2, clear_id: "clear-0", items: [newerRecord],
  }));
  releaseLock.resolve();
  await blocker;

  await lookup;
  assert.equal(translation.calls.length, 0);
  const saved = JSON.parse(store.persisted()).items[0];
  assert.equal(saved.title, "New translation");
  assert.equal(saved.source_title, currentPaper.title);
  assert.equal(saved.created_at, "new");
  assert.equal(cache.list()[0].id, stalePaper.id);
});

test("without Web Locks cache saves stay tab-local instead of racing whole-cache writes", async () => {
  const initial = JSON.stringify({ version: 2, clear_id: "clear-0", items: [] });
  const store = createSummaryStore({ raw: initial, locksAvailable: false });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const entry = await cache.save(
    paper, { title: "t", abstract: "a" },
    { title: "本地标题", abstract: "本地摘要" }, "clear-0",
  );

  assert.equal(entry.persisted, false);
  assert.equal(entry.lockUnavailable, true);
  assert.equal(store.persisted(), initial);
  assert.ok(cache.list().some((item) => item.id === paper.id));
});

test("cache count is the unique union of durable and lockless session-only papers", async () => {
  const durableEntries = ["durable-one", "durable-two"].map((paperId, index) => ({
    paper_id: paperId,
    title_digest: String(index + 1).repeat(64),
    abstract_digest: String(index + 3).repeat(64),
    source_title: `Durable ${index}`,
    title: `持久标题 ${index}`,
    abstract: `持久摘要 ${index}`,
    created_at: `durable-${index}`,
  }));
  const store = createSummaryStore({
    raw: JSON.stringify({
      version: 2, clear_id: "clear-0", items: durableEntries,
    }),
    locksAvailable: false,
  });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const sessionPaper = {
    id: "session-only", title: "Session paper", abstract: "Session abstract",
  };
  const fingerprints = await cache.fingerprints(sessionPaper);
  const saved = await cache.save(sessionPaper, fingerprints, {
    title: "临时标题", abstract: "临时摘要",
  }, "clear-0");

  assert.equal(saved.lockUnavailable, true);
  assert.equal(cache.list().length, 3);
  assert.equal(cache.count(), 3);
});

test("an unseen clear never reuses session-only text and waits for lock recovery", async () => {
  const store = createSummaryStore({
    raw: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
    locksAvailable: false,
  });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const fingerprints = await cache.fingerprints(paper);
  await cache.save(
    paper, fingerprints, { title: "旧译题", abstract: "旧译摘要" }, "clear-0",
  );
  assert.equal(cache.list()[0]?.title, "旧译题");

  // Model another tab committing a clear whose storage event is delayed or
  // missed. The authoritative persisted generation has changed regardless.
  store.remoteSet(JSON.stringify({
    version: 2, clear_id: "clear-remote", items: [],
  }));
  const translation = harness({
    cache,
    handler: async () => ({ title: "新译题", abstract: "新译摘要" }),
  });

  await translation.mod.translateText(paper, null);

  assert.equal(translation.calls.length, 0);
  assert.ok(!translation.events.some(([name]) =>
    name === "acp:summary-translation-ready"));
  assert.match(translation.events.at(-1)[1].message, /重复计费/);
  assert.equal(cache.generation(), "clear-remote");

  // A clear-generation refresh invalidates the old local value. Once the
  // required lock is available, a new request can proceed in that generation.
  store.setLocksAvailable(true);
  await translation.mod.translateText(paper, null);

  assert.equal(translation.calls.length, 1);
  const ready = translation.events.find(([name]) =>
    name === "acp:summary-translation-ready");
  assert.equal(ready?.[1]?.translation?.title, "新译题");
  assert.equal(cache.generation(), "clear-remote");
});

test("lockless cache memory and display snapshots remain bounded at 500 entries", async () => {
  const initial = JSON.stringify({ version: 2, clear_id: "clear-0", items: [] });
  const store = createSummaryStore({ raw: initial, locksAvailable: false });
  const cache = createSummaryCache({ store, usageText: () => "" });
  for (let index = 0; index <= 500; index += 1) {
    const current = { id: `lockless-${index}`, title: `Title ${index}`, abstract: `Abstract ${index}` };
    await cache.save(current, { title: `title-${index}`, abstract: `abstract-${index}` }, {
      title: `译题 ${index}`, abstract: `译文摘要 ${index}`,
    }, "clear-0");
  }

  const snapshot = cache.list();
  assert.equal(store.persisted(), initial);
  assert.equal(snapshot.length, 500);
  assert.ok(snapshot.some((item) => item.id === "lockless-500"));
  assert.ok(!snapshot.some((item) => item.id === "lockless-0"));
  assert.equal(cache.count(), 500);
});

test("lockless same-paper translation wins over its older persisted display record", async () => {
  const paper = { id: "retranslated", title: "Corrected source title", abstract: "Updated source abstract" };
  const fingerprints = await createSummaryCache({
    store: null, usageText: () => "",
  }).fingerprints({ id: paper.id, title: "Old source title", abstract: "Old source abstract" });
  const oldRecord = {
    paper_id: paper.id,
    title_digest: fingerprints.title,
    abstract_digest: fingerprints.abstract,
    source_title: "Old source title",
    title: "旧标题译文",
    abstract: "旧摘要译文",
    created_at: "old",
  };
  const store = createSummaryStore({
    raw: JSON.stringify({ version: 2, clear_id: "clear-0", items: [oldRecord] }),
    locksAvailable: false,
  });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const currentFingerprints = await cache.fingerprints(paper);
  await cache.save(paper, currentFingerprints, {
    title: "新标题译文", abstract: "新摘要译文",
  }, "clear-0");

  assert.deepEqual(cache.list(), [{
    id: paper.id, title: "新标题译文", sourceTitle: paper.title,
  }]);
  const oldCache = store.persisted();
  assert.equal(JSON.parse(oldCache).items[0].title, oldRecord.title);

  const remoteRecord = {
    ...oldRecord,
    source_title: paper.title,
    title: "另一标签页的新译文",
    abstract: "另一标签页的新摘要",
    request_order: { started_at: Number.MAX_SAFE_INTEGER, request_id: "remote-newer" },
    created_at: "newer",
  };
  const remoteCache = JSON.stringify({
    version: 2, clear_id: "clear-0", items: [remoteRecord],
  });
  store.remoteSet(remoteCache);
  await withDocumentEvents([], async () => cache.onRemoteChange({
    key: store.keys.translationSummaries,
    oldValue: oldCache,
    newValue: remoteCache,
  }));
  assert.deepEqual(cache.list(), [{
    id: paper.id, title: remoteRecord.title, sourceTitle: paper.title,
  }]);
  assert.equal(cache.count(), 1);
});

test("a later remote cache event preserves a paid session-only result omitted from the full snapshot", async () => {
  const initialItems = Array.from({ length: 500 }, (_, index) => ({
    paper_id: `initial-${index}`,
    title_digest: "0".repeat(64),
    abstract_digest: "1".repeat(64),
    source_title: `Initial source ${index}`,
    title: `Initial translation ${index}`,
    abstract: `Initial abstract ${index}`,
    created_at: `initial-${index}`,
  }));
  const initial = JSON.stringify({
    version: 2, clear_id: "clear-0", items: initialItems,
  });
  const store = createSummaryStore({ raw: initial });
  store.failWrites(true, store.keys.translationSummaries);
  const cache = createSummaryCache({ store, usageText: () => "" });
  const localPaper = {
    id: "session-paid", title: "Paid source title", abstract: "Paid source abstract",
  };
  const fingerprints = await cache.fingerprints(localPaper);
  const saved = await cache.save(localPaper, fingerprints, {
    title: "仅本标签页的付费译题", abstract: "仅本标签页的付费译文摘要",
  }, "clear-0");
  assert.equal(saved.persisted, false);

  const makeRemote = (prefix) => JSON.stringify({
    version: 2,
    clear_id: "clear-0",
    items: Array.from({ length: 500 }, (_, index) => ({
      paper_id: `${prefix}-${index}`,
      title_digest: "2".repeat(64),
      abstract_digest: "3".repeat(64),
      source_title: `${prefix} source ${index}`,
      title: `${prefix} translation ${index}`,
      abstract: `${prefix} abstract ${index}`,
      created_at: `${prefix}-${index}`,
    })),
  });
  const remoteOne = makeRemote("remote-one");
  store.remoteSet(remoteOne);

  // A normal paper lookup reconciles the tab's full temporary snapshot
  // with 500 committed entries. The paid local result then survives only
  // in summaryMemory, outside the serialized snapshot.
  await withDocumentEvents([], () => cache.get({
    id: "remote-one-0",
    title: "remote-one source 0",
    abstract: "remote-one abstract 0",
  }, { refresh: true }));
  assert.equal(cache.list()[0]?.id, localPaper.id);

  const remoteTwo = makeRemote("remote-two");
  store.remoteSet(remoteTwo);
  await withDocumentEvents([], async () => cache.onRemoteChange({
    key: store.keys.translationSummaries,
    oldValue: remoteOne,
    newValue: remoteTwo,
  }));

  const restored = await withDocumentEvents([], () =>
    cache.get(localPaper, { refresh: true }));
  assert.equal(restored.title, "仅本标签页的付费译题");
  assert.equal(restored.abstract, "仅本标签页的付费译文摘要");
  assert.equal(cache.list()[0]?.id, localPaper.id);
});

test("a same-paper remote update replaces an older session-only translation", async () => {
  const paper = { id: "session-replaced", title: "Current title", abstract: "Current abstract" };
  const fingerprints = await createSummaryCache({
    store: null, usageText: () => "",
  }).fingerprints(paper);
  const oldRecord = {
    paper_id: paper.id,
    title_digest: fingerprints.title,
    abstract_digest: fingerprints.abstract,
    source_title: paper.title,
    title: "Previously stored title",
    abstract: "Previously stored abstract",
    created_at: "old",
  };
  const oldSnapshot = JSON.stringify({
    version: 2, clear_id: "clear-0", items: [oldRecord],
  });
  const store = createSummaryStore({ raw: oldSnapshot });
  store.failWrites(true, store.keys.translationSummaries);
  const cache = createSummaryCache({ store, usageText: () => "" });
  await cache.save(paper, fingerprints, {
    title: "Local session title",
    abstract: "Local session abstract",
  }, "clear-0");
  assert.equal(cache.list()[0]?.title, "Local session title");

  const remoteRecord = {
    ...oldRecord,
    title: "Newer remote title",
    abstract: "Newer remote abstract",
    request_order: { started_at: Number.MAX_SAFE_INTEGER, request_id: "remote-newer" },
    created_at: "new",
  };
  const newSnapshot = JSON.stringify({
    version: 2, clear_id: "clear-0", items: [remoteRecord],
  });
  store.remoteSet(newSnapshot);
  await withDocumentEvents([], async () => cache.onRemoteChange({
    key: store.keys.translationSummaries,
    oldValue: oldSnapshot,
    newValue: newSnapshot,
  }));

  assert.equal(cache.list()[0]?.title, "Newer remote title");
  assert.equal(JSON.parse(store.persisted()).items[0].title, "Newer remote title");
  const current = await cache.get(paper, { refresh: true });
  assert.equal(current.title, "Newer remote title");
  assert.equal(current.abstract, "Newer remote abstract");
  assert.equal(cache.list()[0]?.title, "Newer remote title");
});

test("a delayed older same-paper event cannot replace a later session-only request", async () => {
  const paper = {
    id: "session-request-order", title: "Current title", abstract: "Current abstract",
  };
  const fingerprints = await createSummaryCache({
    store: null, usageText: () => "",
  }).fingerprints(paper);
  const oldRecord = {
    paper_id: paper.id,
    title_digest: fingerprints.title,
    abstract_digest: fingerprints.abstract,
    source_title: paper.title,
    request_order: { started_at: 10, request_id: "old" },
    title: "Old persisted title",
    abstract: "Old persisted abstract",
    created_at: "old",
  };
  const oldSnapshot = JSON.stringify({
    version: 2, clear_id: "clear-0", items: [oldRecord],
  });
  const localOrder = { started_at: 100, request_id: "local-later" };
  const remoteOrder = { started_at: 50, request_id: "remote-earlier" };

  for (const temporary of [false, true]) {
    const store = createSummaryStore({
      raw: oldSnapshot,
      locksAvailable: temporary,
    });
    if (temporary) store.failWrites(true);
    const cache = createSummaryCache({ store, usageText: () => "" });
    const saved = await cache.save(
      paper, fingerprints,
      { title: "Later local title", abstract: "Later local abstract" },
      "clear-0", () => true, localOrder,
    );
    assert.equal(saved.persisted, false);
    if (temporary) {
      assert.equal(store.isTemporary(store.keys.translationSummaries), true);
      store.failWrites(false);
    }

    // The persisted event has newer-looking text/timestamp, but its request
    // began before the paid result retained only in this tab.
    const remoteRecord = {
      ...oldRecord,
      request_order: remoteOrder,
      title: "Older delayed remote title",
      abstract: "Older delayed remote abstract",
      created_at: "later-looking",
    };
    const remoteSnapshot = JSON.stringify({
      version: 2, clear_id: "clear-0", items: [remoteRecord],
    });
    store.remoteSet(remoteSnapshot);
    await withDocumentEvents([], async () => cache.onRemoteChange({
      key: store.keys.translationSummaries,
      oldValue: oldSnapshot,
      newValue: remoteSnapshot,
    }));

    assert.equal(store.persisted(), remoteSnapshot);
    assert.deepEqual(cache.list(), [{
      id: paper.id, title: "Later local title", sourceTitle: paper.title,
    }]);
  }
});

test("a legacy cache schema upgrade cannot replace a newer lockless translation", async () => {
  const paper = { id: "legacy-upgrade", title: "Current source title", abstract: "Current source abstract" };
  const oldPaper = { id: paper.id, title: "Old source title", abstract: "Old source abstract" };
  const oldFingerprints = await createSummaryCache({
    store: null, usageText: () => "",
  }).fingerprints(oldPaper);
  const legacyRecord = {
    paper_id: paper.id,
    source_digest: oldFingerprints.legacy,
    title: "旧版本标题译文",
    abstract: "旧版本摘要译文",
    created_at: "shared-created-at",
  };
  const legacySnapshot = JSON.stringify({ version: 1, items: [legacyRecord] });
  const store = createSummaryStore({ raw: legacySnapshot, locksAvailable: false });
  const cache = createSummaryCache({ store, usageText: () => "" });
  const currentFingerprints = await cache.fingerprints(paper);
  await cache.save(paper, currentFingerprints, {
    title: "当前标题译文", abstract: "当前摘要译文",
  });

  const upgradedSnapshot = JSON.stringify({
    version: 2,
    clear_id: "",
    items: [{
      paper_id: paper.id,
      title_digest: oldFingerprints.title,
      abstract_digest: oldFingerprints.abstract,
      source_title: oldPaper.title,
      title: legacyRecord.title,
      abstract: legacyRecord.abstract,
      created_at: legacyRecord.created_at,
    }],
  });
  store.remoteSet(upgradedSnapshot);
  await withDocumentEvents([], async () => cache.onRemoteChange({
    key: store.keys.translationSummaries,
    oldValue: legacySnapshot,
    newValue: upgradedSnapshot,
  }));

  assert.deepEqual(cache.list(), [{
    id: paper.id, title: "当前标题译文", sourceTitle: paper.title,
  }]);
  assert.equal(cache.count(), 1);
});

test("required storage locks do not run their task when Web Locks are absent", async () => {
  const previousNavigator = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  Object.defineProperty(globalThis, "navigator", {
    configurable: true, value: {},
  });
  try {
    const store = createLocalStore(() => {});
    let ran = false;
    assert.equal(await store.lock("cache", () => { ran = true; }, { requireLock: true }), undefined);
    assert.equal(ran, false);
  } finally {
    if (previousNavigator) Object.defineProperty(globalThis, "navigator", previousNavigator);
    else delete globalThis.navigator;
  }
});

test("superseded connection during cache-lock wait cannot commit its result", async () => {
  const lockStarted = deferred();
  const releaseLock = deferred();
  const saveQueued = deferred();
  const store = createSummaryStore({
    raw: JSON.stringify({ version: 2, clear_id: "clear-0", items: [] }),
    onLockRequest: ({ requireLock }) => {
      if (requireLock) saveQueued.resolve();
    },
  });
  const blocker = store.lock(store.keys.translationSummaries, async () => {
    lockStarted.resolve();
    await releaseLock.promise;
  });
  await lockStarted.promise;
  const cache = createSummaryCache({ store, usageText: () => "" });
  const h = harness({ cache });
  const pending = h.mod.translateText(paper, null);
  await saveQueued.promise;
  h.setCurrent(false);
  releaseLock.resolve();
  await blocker;
  await pending;

  assert.deepEqual(JSON.parse(store.persisted()).items, []);
  assert.deepEqual(cache.list(), []);
  assert.equal(cache.count(), 0);
  assert.ok(!h.events.some(([name]) => name === "acp:summary-translation-ready"));
  assert.match(h.events.at(-1)[1].message, /连接已变更/);
});

test("lockless persistence warning is explicit", async () => {
  const h = harness({
    saveHandler: async () => ({
      persisted: false, lockUnavailable: true, evicted: 0, review_note: "",
    }),
  });
  await h.mod.translateText(paper, null);
  assert.match(h.events.at(-1)[1].message, /无法取得跨标签安全写入锁/);
});

test("request failure reports through summary state", async () => {
  const h = harness({ handler: async () => { throw new Error("boom"); } });
  await h.mod.translateText(paper, null);
  const last = h.events.at(-1);
  assert.equal(last[0], "acp:translation-summary-state");
  assert.equal(last[1].message, "err:boom");
  assert.equal(last[1].error, true);
});

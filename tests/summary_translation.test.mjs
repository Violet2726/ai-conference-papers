// Behavioural tests for the summary translation cache and lifecycle
// (src/app/summary-cache.js, src/app/summary-translation.js):
// a cached entry is shown only for the exact source fingerprint it
// was translated from, clearing prevents late results from
// repopulating the cache, and concurrent requests for the same
// paper content send one paid request — across tabs via Web Locks
// when available, within the tab otherwise.
import { strict as assert } from "node:assert";
import test from "node:test";
import { createSummaryCache } from "../src/app/summary-cache.js";
import { createSummaryTranslation } from "../src/app/summary-translation.js";

const paper = { id: "p1", title: "Title", abstract: "Abstract" };
const KEY = "acp-translation-summaries-v1";

// Minimal store with the createLocalStore surface the cache uses.
// `shared` lets two stores act as two tabs over one localStorage.
function createStore({ shared, writeFails = false, locks = null } = {}) {
  const backing = shared || { value: null };
  const memory = new Map();
  return {
    keys: { translationSummaries: KEY },
    get(key) {
      if (!memory.has(key)) memory.set(key, backing.value);
      return memory.get(key);
    },
    set(key, value) {
      memory.set(key, value);
      if (writeFails) return false;
      backing.value = value;
      return true;
    },
    forget(key) { memory.delete(key); },
    readPersisted() { return { available: true, value: backing.value }; },
    async lock(key, task) {
      if (locks) return locks.request(key, task);
      return task();
    },
  };
}

function createLockManager() {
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

function createCache(options) {
  return createSummaryCache({ store: createStore(options), usageText: () => "" });
}

async function saveEntry(cache, forPaper = paper, result = { title: "标题", abstract: "摘要" }) {
  const digest = await cache.fingerprint(forPaper);
  return cache.save(forPaper, digest, result, cache.generation());
}

test("cache hit returns the entry for the exact source", async () => {
  const cache = createCache();
  await saveEntry(cache);
  const hit = await cache.get(paper);
  assert.equal(hit.title, "标题");
  assert.equal(hit.abstract, "摘要");
  assert.equal(hit.stale, null);
  assert.equal(cache.count(), 1);
  assert.deepEqual(cache.list(), [
    { id: "p1", title: "标题", sourceTitle: "Title" },
  ]);
});

test("any source change invalidates the whole entry", async () => {
  const cache = createCache();
  await saveEntry(cache);
  for (const changed of [
    { ...paper, title: "Corrected title" },
    { ...paper, abstract: "Corrected abstract" },
  ]) {
    const stale = await cache.get(changed);
    assert.equal(stale.stale, true);
    assert.equal(stale.title, "");
    assert.equal(stale.abstract, "");
  }
  assert.equal(await cache.get({ id: "other", title: "T", abstract: "" }), null);
});

test("clear bumps the generation and late results do not repopulate", async () => {
  const cache = createCache();
  await saveEntry(cache);
  const generationBefore = cache.generation();
  assert.equal(await cache.clear(), true);
  assert.equal(cache.generation(), generationBefore + 1);
  assert.equal(await cache.get(paper), null);
  assert.equal(cache.hasEntries(), false);
  const digest = await cache.fingerprint(paper);
  const late = await cache.save(
    paper, digest, { title: "迟到", abstract: "迟到" }, generationBefore,
  );
  assert.equal(late, null);
  assert.equal(await cache.get(paper), null);
});

test("a clear in another tab is honored at save time", async () => {
  const shared = { value: null };
  const tabA = createCache({ shared });
  const tabB = createCache({ shared });
  const generation = tabA.generation();
  await tabB.clear();
  const digest = await tabA.fingerprint(paper);
  const saved = await tabA.save(
    paper, digest, { title: "标题", abstract: "摘要" }, generation,
  );
  assert.equal(saved, null);
});

test("persist failure keeps the entry for this tab only", async () => {
  const shared = { value: null };
  const cache = createCache({ shared, writeFails: true });
  const saved = await saveEntry(cache);
  assert.equal(saved.persisted, false);
  assert.equal((await cache.get(paper)).title, "标题");
  const otherTab = createCache({ shared });
  assert.equal(await otherTab.get(paper), null);
  await cache.clear();
  assert.equal(await cache.get(paper), null);
});

test("corrupt stored value reads as empty but stays clearable", async () => {
  const shared = { value: "x" };
  const cache = createCache({ shared });
  assert.equal(await cache.get(paper), null);
  assert.equal(cache.hasEntries(), true);
  assert.equal(await cache.clear(), true);
  assert.equal(cache.hasEntries(), false);
});

test("translations are never evicted to make room", async () => {
  const cache = createCache();
  for (let i = 0; i < 501; i += 1) {
    const entry = { id: `p${i}`, title: `Title ${i}`, abstract: "" };
    await saveEntry(cache, entry, { title: `标题${i}`, abstract: "" });
  }
  assert.equal(cache.count(), 501);
  assert.equal((await cache.get({ id: "p0", title: "Title 0", abstract: "" })).title, "标题0");
});

// --- translation lifecycle -------------------------------------------------

function harness({ cache, handler, locks, connected = true, providerError = null }) {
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
      return handler ? handler(path, options)
        : { title: "标题", abstract: "摘要", usage: null, quality_checks: [] };
    },
  };
  const original = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  Object.defineProperty(globalThis, "navigator", {
    configurable: true,
    value: locks === undefined ? {} : { locks },
  });
  let mod;
  try {
    mod = createSummaryTranslation({
      link, summaryCache: cache,
      readProviderSettings: () => {
        if (providerError) throw providerError;
        return { model: "m" };
      },
      modelRequestErrorMessage: (e) => `err:${e.message}`,
      openWorkbench: (p, origin) => opened.push([p, origin]),
      onProviderError: (e) => events.push(["provider-error", e.message]),
      dispatch: (name, detail) => events.push([name, detail]),
    });
  } finally {
    if (original) Object.defineProperty(globalThis, "navigator", original);
    else delete globalThis.navigator;
  }
  return { mod, calls, events, opened, setCurrent: (v) => { current = v; } };
}

const states = (events) => events
  .filter(([name]) => name === "acp:translation-summary-state")
  .map(([, detail]) => detail);

test("translate saves through the cache and reports ready", async () => {
  const cache = createCache();
  const { mod, calls, events } = harness({ cache, locks: createLockManager() });
  await mod.translateText(paper, null);
  assert.equal(calls.length, 1);
  assert.equal((await cache.get(paper)).title, "标题");
  assert.ok(events.some(([name]) => name === "acp:summary-translation-ready"));
  assert.match(states(events).at(-1).message, /译文已保存到本机/);
});

test("cached translation is reused without a second request", async () => {
  const cache = createCache();
  await saveEntry(cache);
  const { mod, calls, events } = harness({ cache, locks: createLockManager() });
  await mod.translateText(paper, null);
  assert.equal(calls.length, 0);
  assert.match(states(events).at(-1).message, /未重复请求/);
});

test("force re-translates despite a cached entry", async () => {
  const cache = createCache();
  await saveEntry(cache);
  const { mod, calls } = harness({ cache, locks: createLockManager() });
  await mod.translateText(paper, null, { force: true });
  assert.equal(calls.length, 1);
});

test("concurrent same-paper requests in one tab send once", async () => {
  const cache = createCache();
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const { mod, calls } = harness({
    cache,
    locks: createLockManager(),
    handler: async () => {
      await gate;
      return { title: "标题", abstract: "摘要", usage: null, quality_checks: [] };
    },
  });
  const first = mod.translateText(paper, null);
  const second = mod.translateText(paper, null);
  release();
  await Promise.all([first, second]);
  assert.equal(calls.length, 1);
});

test("two tabs with Web Locks send one paid request", async () => {
  const shared = { value: null };
  const locks = createLockManager();
  const cacheA = createCache({ shared });
  assert.equal(await cacheA.get(paper), null);
  const tabA = harness({ cache: cacheA, locks });
  const cacheB = createCache({ shared });
  // Both readers checked the cache before the first request completed.
  assert.equal(await cacheB.get(paper), null);
  const tabB = harness({ cache: cacheB, locks });
  await Promise.all([
    tabA.mod.translateText(paper, null),
    tabB.mod.translateText(paper, null),
  ]);
  assert.equal(tabA.calls.length + tabB.calls.length, 1);
});

test("without Web Locks translation still runs", async () => {
  const cache = createCache();
  const { mod, calls, events } = harness({ cache });
  await mod.translateText(paper, null);
  assert.equal(calls.length, 1);
  assert.equal(states(events).at(-1).error, false);
  assert.equal((await cache.get(paper)).title, "标题");
});

test("not connected opens the workbench without sending", async () => {
  const cache = createCache();
  const { mod, calls, opened } = harness({ cache, connected: false });
  await mod.translateText(paper, "origin");
  assert.equal(calls.length, 0);
  assert.equal(opened.length, 1);
});

test("provider setup failure opens the workbench without sending", async () => {
  const cache = createCache();
  const { mod, calls, opened } = harness({
    cache, providerError: new Error("missing key"),
  });
  await mod.translateText(paper, null);
  assert.equal(calls.length, 0);
  assert.equal(opened.length, 1);
});

test("a superseded connection's result is dropped, not saved", async () => {
  const cache = createCache();
  const { mod, events, setCurrent } = harness({
    cache,
    locks: createLockManager(),
    handler: async () => {
      setCurrent(false);
      return { title: "标题", abstract: "摘要", usage: null, quality_checks: [] };
    },
  });
  await mod.translateText(paper, null);
  assert.equal(await cache.get(paper), null);
  assert.match(states(events).at(-1).message, /连接已变更/);
});

test("clearing during the request discards the result", async () => {
  const cache = createCache();
  const { mod, events } = harness({
    cache,
    locks: createLockManager(),
    handler: async () => {
      await cache.clear();
      return { title: "标题", abstract: "摘要", usage: null, quality_checks: [] };
    },
  });
  await mod.translateText(paper, null);
  assert.equal(await cache.get(paper), null);
  assert.match(states(events).at(-1).message, /已清除/);
});

test("provider failure surfaces one error message", async () => {
  const cache = createCache();
  const { mod, events } = harness({
    cache,
    locks: createLockManager(),
    handler: async () => { throw new Error("boom"); },
  });
  await mod.translateText(paper, null);
  const last = states(events).at(-1);
  assert.equal(last.error, true);
  assert.equal(last.message, "err:boom");
});

// Bulk verification (the reading list's 已译 count over hundreds of
// saved papers, re-run on every render) must not re-digest every
// paper or re-parse the whole stored cache per paper: one filter
// keystroke with 300 saved papers and 50 cached translations used
// to cost 309 SHA-256 digests, 310 full cache parses and a 510 ms
// long task.
test("bulk get digests each unchanged paper once and parses the cache once", async () => {
  const papers = Array.from({ length: 60 }, (_, i) => ({
    id: `p${i}`, title: `Title ${i}`, abstract: `Abstract ${i} `.repeat(40),
  }));
  const shared = { value: null };
  const cache = createSummaryCache({
    store: createStore({ shared }), usageText: () => "",
  });
  for (const entry of papers.slice(0, 10)) await saveEntry(cache, entry);

  const subtle = globalThis.crypto.subtle;
  const originalDigest = subtle.digest.bind(subtle);
  const originalParse = JSON.parse;
  let digests = 0;
  let parses = 0;
  subtle.digest = (...args) => { digests += 1; return originalDigest(...args); };
  JSON.parse = (...args) => { parses += 1; return originalParse(...args); };
  try {
    for (let round = 0; round < 3; round += 1) {
      for (const entry of papers) await cache.get(entry);
    }
  } finally {
    subtle.digest = originalDigest;
    JSON.parse = originalParse;
  }
  // The 10 saved papers were fingerprinted while saving; the first
  // round digests the other 50 once, later rounds are all memo hits.
  assert.equal(digests, papers.length - 10);
  // The stored cache parses once for read() and once for the
  // persisted generation, not once per paper per round.
  assert.ok(parses <= 2, `expected <=2 cache parses, got ${parses}`);
});

test("a corrected source re-digests and reads stale, never the memo", async () => {
  const cache = createCache();
  const mutable = { id: "p9", title: "Title", abstract: "Abstract" };
  await saveEntry(cache, mutable);
  assert.equal((await cache.get(mutable)).stale, null);
  mutable.abstract = "Abstract, corrected";
  assert.equal((await cache.get(mutable)).stale, true);
  // A fresh object with the original source still hits the entry.
  const fresh = { id: "p9", title: "Title", abstract: "Abstract" };
  assert.equal((await cache.get(fresh)).stale, null);
});

test("generation honors a remote clear without re-parsing per call", async () => {
  const shared = { value: null };
  const mine = createSummaryCache({
    store: createStore({ shared }), usageText: () => "",
  });
  const other = createSummaryCache({
    store: createStore({ shared }), usageText: () => "",
  });
  await saveEntry(mine);
  assert.equal(mine.generation(), other.generation());
  await other.clear();
  const cleared = mine.generation();
  assert.equal(cleared, other.generation());
  assert.ok(cleared > 0);
  // Repeated calls against the same persisted string stay stable.
  assert.equal(mine.generation(), cleared);
});

test("concurrent asks for the same paper share one digest", async () => {
  const cache = createCache();
  await saveEntry(cache);
  const fresh = { id: "p1", title: "Title", abstract: "Abstract" };
  const subtle = globalThis.crypto.subtle;
  const originalDigest = subtle.digest.bind(subtle);
  let digests = 0;
  subtle.digest = (...args) => { digests += 1; return originalDigest(...args); };
  try {
    const hits = await Promise.all(
      Array.from({ length: 20 }, () => cache.get(fresh)),
    );
    assert.ok(hits.every((hit) => hit.title === "标题"));
  } finally {
    subtle.digest = originalDigest;
  }
  assert.equal(digests, 1);
});

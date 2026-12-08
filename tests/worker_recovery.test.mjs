// Regression tests for worker lifecycle (corpus-client.js).
// Run: node tests/worker_recovery.test.mjs  (from the repo root; no framework, no browser)
// These guard the P1-8 fix: a worker that never starts must say so once
// instead of silently running the in-page engine, and a worker that dies
// after loading must restart in place — replaying the shard loads that had
// succeeded and re-posting the in-flight requests — so the user never has to
// reload the page. Only when the restart also fails does the client go
// terminal and ask for a reload.
import { strict as assert } from "node:assert";
import { connectCorpus } from "../src/app/corpus-client.js";

const instances = [];
class FakeWorker {
  constructor(url, options) {
    this.url = url;
    this.options = options;
    this.listeners = { message: [], error: [] };
    this.received = [];
    this.terminated = false;
    instances.push(this);
    queueMicrotask(() => this.emit({ ready: true }));
  }
  addEventListener(type, fn) { this.listeners[type].push(fn); }
  postMessage(data) {
    this.received.push(data);
    setTimeout(() => {
      if (this.terminated) return;
      const value = FakeWorker.respond(data);
      if (value instanceof Error) this.emit({ id: data.id, error: { message: value.message, status: value.status ?? null } });
      else this.emit({ id: data.id, value });
    }, 0);
  }
  terminate() { this.terminated = true; }
  emit(data) { for (const fn of this.listeners.message) fn({ data }); }
  crash() { for (const fn of this.listeners.error) fn({ preventDefault() {} }); }
}
FakeWorker.respond = (data) => data.action === "load"
  ? { total: 6, facets: {}, counts: {}, byShard: {} }
  : { page: 1, total: 25, papers: [] };

const tick = (ms = 10) => new Promise((resolve) => setTimeout(resolve, ms));
const loadPayload = { key: "neurips/2026", hash: "a".repeat(64), count: 6, venue: "NeurIPS", year: 2026 };
const searchPayload = {
  filters: { q: "recovery", venue: "", year: "", track: "", topic: "", presentation: "", author: "", any: false, sort: "relevance" },
  keys: ["neurips/2026"], page: 1, per: 20,
};
const refreshMessage = "检索进程中断，请刷新页面恢复已加载范围";

let failed = 0;
async function run(name, test) {
  try { await test(); console.log(`ok   ${name}`); }
  catch (error) { failed++; console.log(`FAIL ${name}\n     ${error.message}`); }
}

await run("worker construction failure falls back and says so once", async () => {
  const realWorker = globalThis.Worker;
  globalThis.Worker = class { constructor() { throw new Error("Worker unavailable"); } };
  try {
    let fallbackCalls = 0;
    const corpus = connectCorpus({ onWorkerFallback: () => { fallbackCalls++; } });
    const result = await corpus("search", searchPayload);
    assert.equal(result.total, 0);
    assert.equal(fallbackCalls, 1);
    assert.equal(instances.length, 0);
  } finally { globalThis.Worker = realWorker; }
});

await run("worker error before ready replays pending work to the fallback", async () => {
  const realWorker = globalThis.Worker;
  globalThis.Worker = FakeWorker;
  instances.length = 0;
  try {
    let fallbackCalls = 0, failureCalls = 0;
    const corpus = connectCorpus({
      onWorkerFallback: () => { fallbackCalls++; },
      onWorkerFailure: () => { failureCalls++; },
    });
    const pending = corpus("search", searchPayload);
    instances[0].crash();
    const result = await pending;
    assert.equal(result.total, 0);
    assert.equal(fallbackCalls, 1);
    assert.equal(failureCalls, 0);
    const later = await corpus("search", searchPayload);
    assert.equal(later.total, 0);
    assert.equal(fallbackCalls, 1);
  } finally { globalThis.Worker = realWorker; }
});

await run("post-ready crash restarts, replays loads, re-posts the search", async () => {
  const realWorker = globalThis.Worker;
  globalThis.Worker = FakeWorker;
  instances.length = 0;
  try {
    let recoveredCalls = 0, failureCalls = 0;
    const corpus = connectCorpus({
      onWorkerRecovered: () => { recoveredCalls++; },
      onWorkerFailure: () => { failureCalls++; },
    });
    await tick();
    const loaded = await corpus("load", loadPayload);
    assert.equal(loaded.total, 6);
    const pending = corpus("search", searchPayload);
    const duringRestart = corpus("search", searchPayload);
    instances[0].crash();
    const result = await pending;
    assert.equal(result.total, 25);
    assert.equal(await duringRestart.then((value) => value.total), 25);
    assert.equal(recoveredCalls, 1);
    assert.equal(failureCalls, 0);
    assert.equal(instances.length, 2);
    assert.equal(instances[1].received[0].action, "load");
    assert.deepEqual(instances[1].received[0].payload, loadPayload);
    assert.equal(instances[1].received[1].action, "search");
    const later = await corpus("search", searchPayload);
    assert.equal(later.total, 25);
  } finally { globalThis.Worker = realWorker; }
});

await run("second crash goes terminal and asks for a reload", async () => {
  const realWorker = globalThis.Worker;
  globalThis.Worker = FakeWorker;
  instances.length = 0;
  try {
    let recoveredCalls = 0, failureCalls = 0;
    const corpus = connectCorpus({
      onWorkerRecovered: () => { recoveredCalls++; },
      onWorkerFailure: () => { failureCalls++; },
    });
    await tick();
    await corpus("load", loadPayload);
    instances[0].crash();
    await tick(50);
    assert.equal(recoveredCalls, 1);
    const pending = corpus("search", searchPayload);
    instances[1].crash();
    await assert.rejects(pending, { message: refreshMessage });
    assert.equal(failureCalls, 1);
    assert.equal(recoveredCalls, 1);
    assert.equal(instances.length, 2);
    await assert.rejects(corpus("search", searchPayload), { message: refreshMessage });
  } finally { globalThis.Worker = realWorker; }
});

await run("restart worker dying before ready goes terminal, no third worker", async () => {
  const realWorker = globalThis.Worker;
  globalThis.Worker = FakeWorker;
  instances.length = 0;
  try {
    let recoveredCalls = 0, failureCalls = 0;
    const corpus = connectCorpus({
      onWorkerRecovered: () => { recoveredCalls++; },
      onWorkerFailure: () => { failureCalls++; },
    });
    await tick();
    await corpus("load", loadPayload);
    const pending = corpus("search", searchPayload);
    instances[0].crash();
    instances[1].crash();
    await assert.rejects(pending, { message: refreshMessage });
    assert.equal(recoveredCalls, 0);
    assert.equal(failureCalls, 1);
    assert.equal(instances.length, 2);
  } finally { globalThis.Worker = realWorker; }
});

await run("worker success never builds the in-page corpus", async () => {
  const realWorker = globalThis.Worker;
  const RealCollator = Intl.Collator;
  let collatorBuilds = 0;
  class CountingCollator extends RealCollator {
    constructor(...args) { super(...args); collatorBuilds++; }
  }
  globalThis.Worker = FakeWorker;
  Intl.Collator = CountingCollator;
  instances.length = 0;
  try {
    const corpus = connectCorpus({});
    await tick();
    const loaded = await corpus("load", loadPayload);
    assert.equal(loaded.total, 6);
    const result = await corpus("search", searchPayload);
    assert.equal(result.total, 25);
    // createCorpus() is the only Intl.Collator construction in corpus.js,
    // so zero builds means the fallback was never constructed.
    assert.equal(collatorBuilds, 0);
  } finally { globalThis.Worker = realWorker; Intl.Collator = RealCollator; }
});

await run("worker failure builds the fallback exactly once, on demand", async () => {
  const realWorker = globalThis.Worker;
  const RealCollator = Intl.Collator;
  let collatorBuilds = 0;
  class CountingCollator extends RealCollator {
    constructor(...args) { super(...args); collatorBuilds++; }
  }
  globalThis.Worker = class { constructor() { throw new Error("Worker unavailable"); } };
  Intl.Collator = CountingCollator;
  try {
    let fallbackCalls = 0;
    const corpus = connectCorpus({ onWorkerFallback: () => { fallbackCalls++; } });
    const result = await corpus("search", searchPayload);
    assert.equal(result.total, 0);
    assert.equal(fallbackCalls, 1);
    assert.equal(collatorBuilds, 1);
    const later = await corpus("search", searchPayload);
    assert.equal(later.total, 0);
    assert.equal(collatorBuilds, 1);
  } finally { globalThis.Worker = realWorker; Intl.Collator = RealCollator; }
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("7 passed");

// Behavioural tests for the unconfirmed-submission store
// (src/app/pending-submission.js): the persisted record is the paid
// task's identity across reloads and tabs, so the API key must never
// persist, a foreign claim must win, a failed write must be reported,
// and clearing must only remove our own record.
import { strict as assert } from "node:assert";
import { createLocalStore } from "../src/app/storage.js";
import { createPendingStore } from "../src/app/pending-submission.js";

function fakeStore() {
  const data = new Map();
  return {
    keys: { translationPending: "pending" },
    data,
    failWrites: false,
    get: (key) => data.get(key) ?? null,
    set(key, value) {
      if (this.failWrites) return false;
      data.set(key, value);
      return true;
    },
    forget() {},
    isTemporary: () => false,
    lock: async (_key, fn) => fn(),
  };
}

const submission = (overrides = {}) => ({
  idempotency_key: "key-1",
  sourceType: "upload",
  paper: null,
  serviceBase: "http://127.0.0.1:8000",
  serviceClientId: "client-1",
  uploadId: "",
  uploadRequestFingerprint: "sha256:abc",
  uploadIdempotencyKey: "up-1",
  file: { name: "paper.pdf" },
  outputs: ["bilingual", "monolingual"],
  startPage: null,
  endPage: null,
  provider: { base_url: "https://api.example", model: "m", api_key: "secret" },
  created_at: "2026-12-14T00:00:00Z",
  ...overrides,
});

let failed = 0;
async function check(name, fn) {
  try { await fn(); console.log(`ok   ${name}`); }
  catch (error) { failed++; console.log(`FAIL ${name}\n     ${error.message}`); }
}

await check("persist then read round-trips without the API key or File", async () => {
  const store = fakeStore();
  const pending = createPendingStore({ store });
  assert.deepEqual(await pending.persist(submission()), { persisted: true });
  const raw = store.data.get("pending");
  assert.ok(!raw.includes("secret"), "api key persisted");
  const record = pending.read();
  assert.equal(record.idempotency_key, "key-1");
  assert.equal(record.fileName, "paper.pdf");
  assert.equal(record.provider.api_key, undefined);
  assert.equal(pending.needsFile(record), true);
});

await check("a foreign claim wins and is not overwritten", async () => {
  const store = fakeStore();
  const pending = createPendingStore({ store });
  await pending.persist(submission());
  const claim = await pending.persist(submission({ idempotency_key: "key-2" }));
  assert.equal(claim.persisted, false);
  assert.equal(claim.conflict.idempotency_key, "key-1");
  assert.equal(pending.read().idempotency_key, "key-1");
});

await check("re-persisting our own identity updates the record", async () => {
  const store = fakeStore();
  const pending = createPendingStore({ store });
  await pending.persist(submission());
  const claim = await pending.persist(submission({ uploadId: "upload-9" }));
  assert.deepEqual(claim, { persisted: true });
  assert.equal(pending.read().uploadId, "upload-9");
  assert.equal(pending.needsFile(pending.read()), false);
});

await check("a failed write is reported, not proceeded past", async () => {
  const store = fakeStore();
  store.failWrites = true;
  const pending = createPendingStore({ store });
  assert.deepEqual(await pending.persist(submission()), { persisted: false });
  assert.equal(pending.read(), null);
});

await check("clear removes only our own record", async () => {
  const store = fakeStore();
  const pending = createPendingStore({ store });
  await pending.persist(submission());
  await pending.clear("key-other");
  assert.equal(pending.read().idempotency_key, "key-1");
  await pending.clear("key-1");
  assert.equal(pending.read(), null);
});

await check("malformed or foreign records read as absent", async () => {
  const store = fakeStore();
  const pending = createPendingStore({ store });
  for (const raw of ["not json", '{"version":2}', '{"version":1,"idempotency_key":"k"}']) {
    store.data.set("pending", raw);
    assert.equal(pending.read(), null, raw);
  }
});

await check("description names the source and page range", async () => {
  const pending = createPendingStore({ store: fakeStore() });
  assert.equal(
    pending.description(submission({ fileName: "paper.pdf", startPage: 2, endPage: 3 })),
    "上传文件「paper.pdf」（第 2–3 页）");
  assert.equal(
    pending.description(submission({
      sourceType: "paper", paper: { id: "p1", title: "Attention" },
    })),
    "论文「Attention」（全文）");
});

await check("a denied cross-tab lock cannot fall through to an unlocked paid submission", async () => {
  const original = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  let writes = 0;
  try {
    Object.defineProperty(globalThis, "navigator", { configurable: true, value: {
      locks: { request: async () => { throw new Error("denied"); } },
    } });
    globalThis.localStorage = { getItem: () => null, setItem: () => { writes++; } };
    const pending = createPendingStore({ store: createLocalStore(() => {}) });
    assert.deepEqual(await pending.persist(submission()), { persisted: false });
    assert.equal(writes, 0);
  } finally {
    if (original) Object.defineProperty(globalThis, "navigator", original);
    else delete globalThis.navigator;
    delete globalThis.localStorage;
  }
});

if (failed) process.exit(1);

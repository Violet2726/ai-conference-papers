// readArray partitions valid/invalid in one pass: the reading list
// validates whole paper snapshots, so accepting twice per record
// doubled that work on every list read. Invalid records are still
// preserved and re-appended on write.
import { strict as assert } from "node:assert";
import test from "node:test";

const backing = new Map();
globalThis.localStorage = {
  getItem: (key) => backing.get(key) ?? null,
  setItem: (key, value) => backing.set(key, String(value)),
};
const { createLocalStore } = await import("../src/app/storage.js");

test("readArray calls accept once per record and preserves invalid records", () => {
  const store = createLocalStore(() => {});
  backing.set(store.keys.list, JSON.stringify([{ id: "a" }, { bad: 1 }, { id: "b" }, 42]));
  let calls = 0;
  const valid = store.readArray(store.keys.list, (item) => { calls++; return !!item?.id; });
  assert.deepEqual(valid, [{ id: "a" }, { id: "b" }]);
  assert.equal(calls, 4);
  assert.equal(store.writeArray(store.keys.list, [{ id: "a" }]), true);
  assert.deepEqual(JSON.parse(backing.get(store.keys.list)), [{ id: "a" }, { bad: 1 }, 42]);
});

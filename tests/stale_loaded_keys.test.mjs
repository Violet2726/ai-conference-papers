// Regression tests for staleLoadedKeys() (corpus.js) and unload().
// Run: node tests/stale_loaded_keys.test.mjs  (from the repo root; no framework, no browser)
// These guard the cross-version mixing fix: when a manifest refresh applies
// a changed directory, every loaded edition whose entry vanished or moved
// hash must be evicted before any new load, or results would mix two index
// revisions under the new revision's freshness line and export stamp.
// Unchanged editions keep their in-memory papers.
import { strict as assert } from "node:assert";
import { createCorpus, staleLoadedKeys } from "../src/corpus.js";

const current = new Map([
  ["neurips/2026", { key: "neurips/2026", hash: "a".repeat(64) }],
  ["icml/2025", { key: "icml/2025", hash: "b".repeat(64) }],
  ["acl/2024", { key: "acl/2024", hash: "c".repeat(64) }],
]);
const fresh = [
  { key: "neurips/2026", hash: "a".repeat(64) },
  { key: "icml/2025", hash: "b".repeat(64) },
  { key: "acl/2024", hash: "c".repeat(64) },
];

const cases = [
  ["nothing loaded", [], fresh, []],
  ["unchanged editions stay", ["neurips/2026", "icml/2025"], fresh, []],
  ["hash moved", ["neurips/2026", "icml/2025"], fresh.map((entry) => entry.key === "icml/2025" ? { ...entry, hash: "d".repeat(64) } : entry), ["icml/2025"]],
  ["entry removed", ["neurips/2026", "acl/2024"], fresh.filter((entry) => entry.key !== "acl/2024"), ["acl/2024"]],
  ["entry added does not evict", ["neurips/2026"], [...fresh, { key: "cvpr/2026", hash: "e".repeat(64) }], []],
  ["unloaded edition not reported", ["neurips/2026"], fresh.map((entry) => entry.key === "acl/2024" ? { ...entry, hash: "d".repeat(64) } : entry), []],
  ["all loaded editions changed", ["neurips/2026", "icml/2025", "acl/2024"], fresh.map((entry) => ({ ...entry, hash: "f".repeat(64) })), ["neurips/2026", "icml/2025", "acl/2024"]],
];

let failed = 0;
for (const [name, loaded, entries, expected] of cases) {
  try {
    assert.deepEqual(staleLoadedKeys(loaded, entries, current), expected);
    console.log(`ok   ${name} -> [${expected.join(", ")}]`);
  } catch (error) {
    failed++;
    console.log(`FAIL ${name}\n     ${error.message}`);
  }
}

// unload() needs no fetch: an unloaded key is a no-op returning the current
// stats, so a spurious unload can never throw a batch off its rails.
try {
  const corpus = createCorpus();
  const stats = await corpus("unload", { key: "neurips/2026" });
  assert.equal(stats.total, 0);
  console.log("ok   unload of a never-loaded edition is a no-op");
} catch (error) {
  failed++;
  console.log(`FAIL unload of a never-loaded edition\n     ${error.message}`);
}

const total = cases.length + 1;
if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log(`${total} passed`);

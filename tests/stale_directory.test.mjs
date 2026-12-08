// Regression tests for failedEntriesChanged() (corpus.js).
// Run: node tests/stale_directory.test.mjs  (from the repo root; no framework, no browser)
// These guard the P1-2 fix: a 404 shard is only a stale-directory problem
// when the fresh directory no longer lists the failed edition, or lists it
// under a different content hash. When the fresh directory is identical for
// the failed editions, the retry must not re-run the same shard fetch — it
// marks the failure confirmed and offers removing the edition instead. The
// browser fixture check_same_revision_404_recovery covers that end-to-end
// behaviour; this file covers the comparison itself.
import { strict as assert } from "node:assert";
import { failedEntriesChanged } from "../src/corpus.js";

const current = new Map([
  ["neurips/2026", { key: "neurips/2026", hash: "a".repeat(64) }],
  ["icml/2025", { key: "icml/2025", hash: "b".repeat(64) }],
  ["acl/2024", { key: "acl/2024", hash: "c".repeat(64) }],
]);
const identical = [
  { key: "neurips/2026", hash: "a".repeat(64) },
  { key: "icml/2025", hash: "b".repeat(64) },
  { key: "acl/2024", hash: "c".repeat(64) },
];

const cases = [
  ["identical directory", identical, ["icml/2025"], false],
  ["identical directory, several failed", identical, ["neurips/2026", "icml/2025"], false],
  ["failed edition's hash changed", identical.map((entry) => entry.key === "icml/2025" ? { ...entry, hash: "d".repeat(64) } : entry), ["icml/2025"], true],
  ["other edition changed, failed one identical", identical.map((entry) => entry.key === "acl/2024" ? { ...entry, hash: "d".repeat(64) } : entry), ["icml/2025"], false],
  ["failed edition removed from directory", identical.filter((entry) => entry.key !== "icml/2025"), ["icml/2025"], true],
  ["no failed editions", identical, [], false],
  ["failed edition missing from current directory", identical, ["neurips/2099"], true],
];

let failed = 0;
for (const [name, fresh, keys, expected] of cases) {
  try {
    assert.equal(failedEntriesChanged(fresh, current, keys), expected);
    console.log(`ok   ${name} -> ${expected}`);
  } catch (error) {
    failed++;
    console.log(`FAIL ${name}\n     ${error.message}`);
  }
}
if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log(`${cases.length} passed`);

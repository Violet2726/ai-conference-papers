// Regression tests for manifestEntriesChanged() (corpus.js).
// Run: node tests/manifest_refresh.test.mjs  (from the repo root; no framework, no browser)
// These guard the P1-5 fix: before starting a new load batch, a directory
// older than the threshold is revalidated, and the fresh directory is only
// applied when it actually differs — an added or removed edition, or a
// moved content hash. An identical directory (same revision, same hashes)
// must not trigger an apply, so a load never pays for a needless swap.
import { strict as assert } from "node:assert";
import { manifestEntriesChanged } from "../src/corpus.js";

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
  ["identical directory", identical, false],
  ["one edition's hash changed", identical.map((entry) => entry.key === "icml/2025" ? { ...entry, hash: "d".repeat(64) } : entry), true],
  ["edition added", [...identical, { key: "cvpr/2026", hash: "e".repeat(64) }], true],
  ["edition removed", identical.filter((entry) => entry.key !== "acl/2024"), true],
  ["all hashes changed", identical.map((entry) => ({ ...entry, hash: "f".repeat(64) })), true],
  ["empty fresh directory", [], true],
  ["empty current directory", identical, true],
];

let failed = 0;
for (const [name, fresh, expected] of cases) {
  try {
    const against = name === "empty current directory" ? new Map() : current;
    assert.equal(manifestEntriesChanged(fresh, against), expected);
    console.log(`ok   ${name} -> ${expected}`);
  } catch (error) {
    failed++;
    console.log(`FAIL ${name}\n     ${error.message}`);
  }
}
if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log(`${cases.length} passed`);

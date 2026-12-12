// Regression tests for the reading-list cap (P1-16).
// Run: node tests/reading_list_limit.test.mjs  (from the repo root; no framework, no browser)
// The list stores full paper snapshots in localStorage with no cap, so a
// heavy user could silently outgrow the quota. The cap itself and the
// boundary predicate live here; the refuse-and-announce behaviour in the
// browser is covered by the fixture check_reading_list_limit.
// reading-list.js imports ui.js, whose top level calls matchMedia, so the
// import is dynamic and runs after this stub is installed.
import { strict as assert } from "node:assert";

globalThis.matchMedia = () => ({
  matches: false,
  addEventListener() {},
  removeEventListener() {},
});

const { READING_LIST_LIMIT, READING_LIST_PAGE, canAddToReadingList } = await import("../src/app/reading-list.js");

assert.equal(READING_LIST_LIMIT, 500);
// Measured on real shards (NeurIPS 2026, ICLR 2024, CVPR 2024): one stored
// snapshot averages ~1,980 bytes of JSON, so 500 papers are ~0.97 MB —
// leaving room for the 334 KB manifest cache and the other keys under the
// usual ~5 MB localStorage quota. The number is pinned here so a casual
// edit cannot silently move it.
assert.equal(canAddToReadingList(0), true);
assert.equal(canAddToReadingList(499), true);
assert.equal(canAddToReadingList(500), false);
assert.equal(canAddToReadingList(501), false);
// One revealed page matches the largest search page; rendering all 500
// cards at once measured ~29k DOM nodes on real data.
assert.equal(READING_LIST_PAGE, 50);
console.log("reading_list_limit: 6 assertions passed");

// Regression tests for formatBytes() (app/ui.js).
// Run: node tests/load_cost.test.mjs  (from the repo root; no framework, no browser)
// These guard the P0-5 load-cost disclosure: the sizes shown before a user
// loads a shard or the whole library are the gzip-compressed bytes the
// browser actually fetches. ui.js reads matchMedia at import time, so the
// test stubs it before the dynamic import.
import { strict as assert } from "node:assert";

globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
const { formatBytes } = await import("../src/app/ui.js");

const cases = [
  [0, "0 B"],
  [512, "512 B"],
  [1023, "1023 B"],
  [1024, "1 KB"],
  [1536, "1.5 KB"],
  [524288, "512 KB"],
  [880009, "859.4 KB"],
  [1048576, "1 MB"],
  [5242880, "5 MB"],
  [5660719, "5.4 MB"],
  [6815744, "6.5 MB"],
  [54802525, "52.3 MB"],
  [188255433, "179.5 MB"],
  [1073741824, "1 GB"],
  [-1, ""],
  [NaN, ""],
  [1.5, ""],
  [null, ""],
  [undefined, ""],
];

let failed = 0;
for (const [input, expected] of cases) {
  const actual = formatBytes(input);
  if (actual === expected) console.log(`ok   ${String(input)} -> ${JSON.stringify(actual)}`);
  else { failed++; console.log(`FAIL ${String(input)}\n     expected: ${JSON.stringify(expected)}\n     actual:   ${JSON.stringify(actual)}`); }
}
if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log(`${cases.length} passed`);
assert.equal(failed, 0);

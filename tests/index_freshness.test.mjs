// Regression tests for the results-header index freshness line (§3.4 stale
// state / §3.5 per-list freshness) and the failure request id.
// Run: node tests/index_freshness.test.mjs  (from the repo root; no framework, no browser)
// The freshness line names the index date, its age and the short revision;
// a directory older than 7 days says newer papers may be missing. A failed
// search shows a short correlation id in small muted text for support.
// ui.js calls matchMedia at the top level, so the import is dynamic and
// runs after this stub is installed (same pattern as reading_list_limit).
import { strict as assert } from "node:assert";

globalThis.matchMedia = () => ({
  matches: false,
  addEventListener() {},
  removeEventListener() {},
});

const { indexFreshnessText } = await import("../src/paper-format.js");
const { newRequestId } = await import("../src/app/ui.js");

// 2026-12-08 12:00 CST == 04:00 UTC. All "now" values below are explicit so
// the age wording cannot drift with the clock.
const NOW = Date.UTC(2026, 11, 8, 4, 0, 0);
const REV = "a54803bba32eff0c5230cb953b3340271b71ea9a";

assert.equal(indexFreshnessText("2026-12-06", REV, NOW), "索引更新于 2026-12-06（2 天前） · a54803b。");
assert.equal(indexFreshnessText("2026-12-08", REV, NOW), "索引更新于 2026-12-08（今天） · a54803b。");
assert.equal(indexFreshnessText("2026-12-07", REV, NOW), "索引更新于 2026-12-07（昨天） · a54803b。");
assert.equal(
  indexFreshnessText("2026-11-20", REV, NOW),
  "索引更新于 2026-11-20（18 天前） · a54803b，新论文可能缺失。",
);
// The 7-day boundary: exactly 7 days is not stale, 8 days is.
assert.equal(indexFreshnessText("2026-12-01", REV, NOW), "索引更新于 2026-12-01（7 天前） · a54803b。");
assert.equal(
  indexFreshnessText("2026-11-30", REV, NOW),
  "索引更新于 2026-11-30（8 天前） · a54803b，新论文可能缺失。",
);
// A directory timestamp with a time part shows the date only.
assert.equal(indexFreshnessText("2026-12-06T18:00:00Z", REV, NOW), "索引更新于 2026-12-06（2 天前） · a54803b。");
// No revision: no suffix, no dangling separator.
assert.equal(indexFreshnessText("2026-12-06", undefined, NOW), "索引更新于 2026-12-06（2 天前）。");
assert.equal(indexFreshnessText("2026-12-06", "", NOW), "索引更新于 2026-12-06（2 天前）。");
// No date, or a date that cannot be parsed (the fixture manifest uses the
// sentinel "fixture"): no line at all, never a garbage date in the header.
assert.equal(indexFreshnessText(undefined, REV, NOW), "");
assert.equal(indexFreshnessText("", REV, NOW), "");
assert.equal(indexFreshnessText("fixture", REV, NOW), "");
assert.equal(indexFreshnessText("not-a-date", REV, NOW), "");
// A future date (clock skew) reads as today, not a negative age.
assert.equal(indexFreshnessText("2026-12-09", REV, NOW), "索引更新于 2026-12-09（今天） · a54803b。");

// The request id is a short ACP- token; two failures must not share one.
assert.match(newRequestId(), /^ACP-[0-9A-Z]{6,}$/);
assert.notEqual(newRequestId(), newRequestId());

console.log("index_freshness: 16 assertions passed");

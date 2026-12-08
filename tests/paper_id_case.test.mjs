// Regression tests for paper-ID case handling (corpus.js).
// Run: node tests/paper_id_case.test.mjs  (from the repo root; no framework, no browser)
// These guard the P1-7 fix: the venue slug of a paper ID is lowercase by
// construction, so a pasted or typed ID with an uppercase slug
// ("NEURIPS-2026-...") must resolve to the same paper — in exact search, in
// the reader (detail/paper actions) and in cold-start range inference via
// parsePaperId. The trailing segment keeps its case: OpenReview-style
// suffixes are case-sensitive, so lowercasing the suffix must NOT match a
// different paper. The browser fixture check_paper_id_case covers the same
// behaviour end to end (start-panel inference, deep-link reader).
import { strict as assert } from "node:assert";
import { createCorpus, parsePaperId } from "../src/corpus.js";

let failed = 0;
function check(name, fn) {
  try { fn(); console.log(`ok   ${name}`); }
  catch (error) { failed++; console.log(`FAIL ${name}\n     ${error.message}`); }
}

check("lowercase ID is unchanged", () => {
  assert.deepEqual(parsePaperId("neurips-2026-FEc497vZlM"),
    { slug: "neurips", year: "2026", id: "neurips-2026-FEc497vZlM" });
});
check("uppercase slug folds to lowercase, suffix case kept", () => {
  assert.deepEqual(parsePaperId("NEURIPS-2026-FEc497vZlM"),
    { slug: "neurips", year: "2026", id: "neurips-2026-FEc497vZlM" });
});
check("mixed-case slug folds to lowercase", () => {
  assert.deepEqual(parsePaperId("NeurIPS-2026-FEc497vZlM"),
    { slug: "neurips", year: "2026", id: "neurips-2026-FEc497vZlM" });
});
check("non-ID queries still return null", () => {
  assert.equal(parsePaperId("diffusion"), null);
  assert.equal(parsePaperId("GPT-4"), null);
  assert.equal(parsePaperId(""), null);
});

const corpus = createCorpus();
const rows = [[
  "neurips-2026-FEc497vZlM", "NeurIPS", 2026, "A Study of Debate", ["Ada Lovelace"],
  "Abstract text.", "Main", "Topic", null,
  "https://example.com/paper", null, null, null,
]];
const realFetch = globalThis.fetch;
globalThis.fetch = async () => ({
  ok: true,
  arrayBuffer: async () => new TextEncoder().encode(JSON.stringify(rows)).buffer,
});
const filters = (q) => ({
  q, venue: "", year: "", track: "", topic: "", presentation: "", author: "", any: false, sort: "relevance",
});
try {
  await corpus("load", { key: "neurips/2026", hash: "a".repeat(64), count: 1, venue: "NeurIPS", year: 2026 });
} finally {
  globalThis.fetch = realFetch;
}

async function searchTotal(query) {
  const result = await corpus("search", { filters: filters(query), keys: ["neurips/2026"], page: 1, per: 20 });
  return { total: result.total, ids: result.papers.map((paper) => paper.id) };
}

for (const [name, fn] of [
  ["exact search with uppercase slug finds the paper", async () => {
    assert.deepEqual(await searchTotal("NEURIPS-2026-FEc497vZlM"), { total: 1, ids: ["neurips-2026-FEc497vZlM"] });
  }],
  ["exact search with mixed-case slug finds the paper", async () => {
    assert.deepEqual(await searchTotal("NeurIPS-2026-FEc497vZlM"), { total: 1, ids: ["neurips-2026-FEc497vZlM"] });
  }],
  ["exact search with lowercase slug still finds the paper", async () => {
    assert.deepEqual(await searchTotal("neurips-2026-FEc497vZlM"), { total: 1, ids: ["neurips-2026-FEc497vZlM"] });
  }],
  ["lowercased suffix does not match (suffix is case-sensitive)", async () => {
    assert.deepEqual(await searchTotal("neurips-2026-fec497vzlm"), { total: 0, ids: [] });
  }],
  ["detail with uppercase slug returns the paper", async () => {
    const result = await corpus("detail", {
      id: "NEURIPS-2026-FEc497vZlM", filters: filters(""), keys: ["neurips/2026"], adjacent: null, savedPaper: null,
    });
    assert.equal(result.paper?.id, "neurips-2026-FEc497vZlM");
  }],
  ["paper lookup with uppercase slug returns the paper", async () => {
    const paper = await corpus("paper", { id: "NEURIPS-2026-FEc497vZlM" });
    assert.equal(paper?.id, "neurips-2026-FEc497vZlM");
  }],
]) {
  try { await fn(); console.log(`ok   ${name}`); }
  catch (error) { failed++; console.log(`FAIL ${name}\n     ${error.message}`); }
}
if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("10 passed");

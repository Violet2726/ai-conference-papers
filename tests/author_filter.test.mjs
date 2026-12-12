// Regression tests for the author filter (corpus.js collect()).
// Run: node tests/author_filter.test.mjs  (from the repo root; no framework)
// The filter used to substring-match author names, merging distinct people:
// over the full corpus "Wei Li" matched 1,586 papers (Ziwei Liu, Jiawei Li,
// Wei Liang…) against 208 actually by a Wei Li. It now requires every
// filter token to be a whole name token of one single author, any order.
import { strict as assert } from "node:assert";
import { createCorpus } from "../src/corpus.js";

let failed = 0;
async function check(name, fn) {
  try { await fn(); console.log(`ok   ${name}`); }
  catch (error) { failed++; console.log(`FAIL ${name}\n     ${error.message}`); }
}

const row = (id, authors) => [
  id, "NeurIPS", 2026, `Paper ${id}`, authors, "Abstract text.", "Main", "Agents", "Poster",
  "https://example.com/paper", null, null, null,
];
const ROWS = [
  row("neurips-2026-p1", ["Wei Li"]),
  row("neurips-2026-p2", ["Ziwei Liu"]),
  row("neurips-2026-p3", ["Jiawei Li", "Wei Liang"]),
  row("neurips-2026-p4", ["Ting Wei Li"]),
  row("neurips-2026-p5", ["LI WEI"]),
  row("neurips-2026-p6", ["Wei", "Li Na"]),
  row("neurips-2026-p7", ["Xiao-Yang Liu"]),
  row("neurips-2026-p8", ["Michael Matthews"]),
];
const corpus = createCorpus();
const realFetch = globalThis.fetch;
globalThis.fetch = async () => ({
  ok: true,
  arrayBuffer: async () => new TextEncoder().encode(JSON.stringify(ROWS)).buffer,
});
try {
  await corpus("load", {
    key: "neurips/2026", hash: "a".repeat(64), count: ROWS.length,
    venue: "NeurIPS", year: 2026,
  });
} finally {
  globalThis.fetch = realFetch;
}
const base = { q: "", venue: "", year: "", track: "", topic: "", presentation: "", author: "", sort: "relevance" };
async function ids(author) {
  const result = await corpus("search", {
    filters: { ...base, author }, keys: ["neurips/2026"], page: 1, per: 20,
  });
  return result.papers.map((paper) => paper.id).sort();
}

await check("full name matches that author, not substring namesakes", async () => {
  assert.deepEqual(await ids("Wei Li"),
    ["neurips-2026-p1", "neurips-2026-p4", "neurips-2026-p5"]);
});
await check("surname-first order matches the same author", async () => {
  assert.deepEqual(await ids("Matthews Michael"), ["neurips-2026-p8"]);
  assert.deepEqual(await ids("Li Wei"), await ids("Wei Li"));
});
await check("tokens must belong to one author, not span co-authors", async () => {
  assert.ok(!(await ids("Wei Li")).includes("neurips-2026-p6"));
});
await check("typed surname alone still matches", async () => {
  assert.deepEqual(await ids("Matthews"), ["neurips-2026-p8"]);
});
await check("hyphenated given names tokenize on both sides", async () => {
  assert.deepEqual(await ids("Xiao-Yang Liu"), ["neurips-2026-p7"]);
  assert.deepEqual(await ids("Yang Liu"), ["neurips-2026-p7"]);
});
await check("partial token does not match", async () => {
  assert.deepEqual(await ids("Matt"), []);
  assert.deepEqual(await ids("Wei L"), []);
});
await check("tokenless filter matches nothing, empty matches all", async () => {
  assert.deepEqual(await ids("!!!"), []);
  assert.equal((await ids("")).length, ROWS.length);
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all passed");

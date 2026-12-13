// Regression tests for title A–Z sorting (corpus.js findResults()).
// Run: node tests/title_sort.test.mjs  (from the repo root; no framework)
// Sorting used the raw title, so markup sorted instead of words: 540 of
// 97,155 titles start with a non-letter and 156 with LaTeX
// ("\texttt{FEROM}: …", "$k$-Means …"), and those papers clustered ahead
// of "A" under a sort labelled A–Z. The sort key is now the title's own
// search tokens, and numbers order by value ("3D" before "10x").
import { strict as assert } from "node:assert";
import { createCorpus, titleSortKey } from "../src/corpus.js";

let failed = 0;
async function check(name, fn) {
  try { await fn(); console.log(`ok   ${name}`); }
  catch (error) { failed++; console.log(`FAIL ${name}\n     ${error.message}`); }
}

await check("sort key is the title's words, markup stripped", () => {
  assert.equal(titleSortKey("\\texttt{FEROM}: Frontier Diffusion"), "ferom frontier diffusion");
  assert.equal(titleSortKey("$k$-Means Clustering"), "k means clustering");
  assert.equal(titleSortKey("“Quoted Title” Revisited"), "quoted title revisited");
  assert.equal(titleSortKey("(Mis)generalization of Models"), "mis generalization of models");
  assert.equal(titleSortKey("$\\varepsilon$-fractional Stability"), "epsilon fractional stability");
});

const row = (id, title, year = 2026) => [
  id, "NeurIPS", year, title, ["A Author"], "Abstract text.", "Main", "Agents", "Poster",
  "https://example.com/paper", null, null, null,
];
const ROWS = [
  row("neurips-2026-p1", "\\texttt{FEROM}: Frontier Diffusion"),
  row("neurips-2026-p2", "A Favorable Regime for Diffusion"),
  row("neurips-2026-p3", "$k$-Means Clustering with Privacy"),
  row("neurips-2026-p4", "10x Faster Sampling"),
  row("neurips-2026-p5", "3D Scene Understanding"),
  row("neurips-2026-p6", "“Attention” Is All You Need"),
  row("neurips-2026-p7", "Zebra Stripes in Diffusion"),
  row("neurips-2026-p8", "\\textbf{Alpha} Models"),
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
const base = { q: "", venue: "", year: "", track: "", topic: "", presentation: "", author: "" };
async function ids(sort) {
  const result = await corpus("search", {
    filters: { ...base, sort }, keys: ["neurips/2026"], page: 1, per: 20,
  });
  return result.papers.map((paper) => paper.id);
}

await check("title sort orders by words, not markup", async () => {
  assert.deepEqual(await ids("title"), [
    "neurips-2026-p5", // 3D
    "neurips-2026-p4", // 10x — numeric order, not first digit
    "neurips-2026-p2", // A Favorable
    "neurips-2026-p8", // Alpha (was \textbf{Alpha})
    "neurips-2026-p6", // Attention (was “Attention”)
    "neurips-2026-p1", // FEROM (was \texttt{FEROM})
    "neurips-2026-p3", // k-Means (was $k$-Means)
    "neurips-2026-p7", // Zebra
  ]);
});

await check("year sorts tie-break by the same word key", async () => {
  // One edition, one year: year order falls through to the title key.
  assert.deepEqual(await ids("year-asc"), await ids("title"));
  assert.deepEqual(await ids("year-desc"), await ids("title"));
});

if (failed) { console.log(`${failed} failing`); process.exit(1); }
console.log("all title sort tests passed");

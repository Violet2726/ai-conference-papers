// Regression tests for query-aware facet counts (corpus.js collect()).
// Run: node tests/facet_counts.test.mjs  (from the repo root; no framework, no browser)
// Facet counts used to be scope-wide totals: beside a narrowed result list
// ("diffusion" -> 1,016 papers) the Poster count still read 8,535, a promise
// the click could not keep. Counts now describe the current query: a paper
// counts toward group G when it matches the query, the author filter, and
// every other group's filter, so each number is what selecting that value
// (or switching to it within its group) would actually yield.
import { strict as assert } from "node:assert";
import { createCorpus } from "../src/corpus.js";

let failed = 0;
async function check(name, fn) {
  try { await fn(); console.log(`ok   ${name}`); }
  catch (error) { failed++; console.log(`FAIL ${name}\n     ${error.message}`); }
}

const row = (id, venue, year, title, authors, track, topic, presentation) => [
  id, venue, year, title, authors, "Abstract text.", track, topic, presentation,
  "https://example.com/paper", null, null, null,
];
const SHARDS = {
  "neurips/2026": [
    row("neurips-2026-p1", "NeurIPS", 2026, "Diffusion Models", ["Ada Lovelace"], "Main", "Generative", "Poster"),
    row("neurips-2026-p2", "NeurIPS", 2026, "Diffusion Sampling", ["Bob Smith"], "Main", "Generative", "Oral"),
    row("neurips-2026-p3", "NeurIPS", 2026, "Agent Debate", ["Ada Lovelace"], "Main", "Agents", "Poster"),
    row("neurips-2026-p4", "NeurIPS", 2026, "Diffusion Agents", ["Cy Young"], "Workshop", "Agents", "Poster"),
  ],
  "icml/2025": [
    row("icml-2025-p5", "ICML", 2025, "Diffusion Theory", ["Ada Lovelace"], "Main", "Theory", "Poster"),
    row("icml-2025-p6", "ICML", 2025, "Cooking Recipes", ["Dee Ray"], "Main", null, null),
  ],
};
const corpus = createCorpus();
const realFetch = globalThis.fetch;
let pendingRows = [];
globalThis.fetch = async () => ({
  ok: true,
  arrayBuffer: async () => new TextEncoder().encode(JSON.stringify(pendingRows)).buffer,
});
try {
  for (const [key, rows] of Object.entries(SHARDS)) {
    pendingRows = rows;
    const [slug, year] = key.split("/");
    await corpus("load", {
      key, hash: "a".repeat(64), count: rows.length,
      venue: rows[0][1], year: Number(year),
    });
    void slug;
  }
} finally {
  globalThis.fetch = realFetch;
}

const base = { q: "", venue: "", year: "", track: [], topic: [], presentation: [], author: "", sort: "relevance" };
const BOTH = ["neurips/2026", "icml/2025"];
async function search(overrides = {}, keys = BOTH) {
  const result = await corpus("search", { filters: { ...base, ...overrides }, keys, page: 1, per: 20 });
  const facets = Object.fromEntries(Object.entries(result.facets).map(([key, entries]) => [key, Object.fromEntries(entries)]));
  return { total: result.total, facets };
}

await check("empty query counts are the scope totals", async () => {
  const { total, facets } = await search();
  assert.equal(total, 6);
  assert.deepEqual(facets.venue, { NeurIPS: 4, ICML: 2 });
  assert.deepEqual(facets.year, { 2026: 4, 2025: 2 });
  assert.deepEqual(facets.presentation, { Poster: 4, Oral: 1 });
  assert.deepEqual(facets.topic, { Generative: 2, Agents: 2, Theory: 1 });
  assert.deepEqual(facets.track, { Main: 5, Workshop: 1 });
});

await check("query narrows every group's counts", async () => {
  const { total, facets } = await search({ q: "diffusion" });
  assert.equal(total, 4);
  assert.deepEqual(facets.venue, { NeurIPS: 3, ICML: 1 });
  assert.deepEqual(facets.presentation, { Poster: 3, Oral: 1 });
  assert.deepEqual(facets.topic, { Generative: 2, Agents: 1, Theory: 1 });
  assert.deepEqual(facets.track, { Main: 3, Workshop: 1 });
});

await check("selected group keeps switch-to counts, other groups narrow", async () => {
  const { total, facets } = await search({ q: "diffusion", presentation: ["Poster"] });
  assert.equal(total, 3);
  // Oral still shows what switching to it would yield, not zero.
  assert.deepEqual(facets.presentation, { Poster: 3, Oral: 1 });
  assert.deepEqual(facets.topic, { Generative: 1, Agents: 1, Theory: 1 });
  assert.deepEqual(facets.venue, { NeurIPS: 2, ICML: 1 });
});

await check("a paper failing two groups contributes to no count", async () => {
  const { total, facets } = await search({ q: "diffusion", presentation: ["Poster"], topic: ["Agents"] });
  assert.equal(total, 1);
  // p2 (Oral + Generative) fails both selected groups: Oral must not appear.
  assert.deepEqual(facets.presentation, { Poster: 1 });
  // p1/p5 fail only the topic filter, so they still count toward topic.
  assert.deepEqual(facets.topic, { Agents: 1, Generative: 1, Theory: 1 });
  assert.deepEqual(facets.venue, { NeurIPS: 1 });
});

await check("multi-select values OR within a group and AND across groups", async () => {
  // Diffusion papers: Generative p1/p2, Agents p4, Theory p5. Selecting
  // two topics unions them; the count beside the unselected Theory is
  // exactly what adding it would contribute, and Poster then ANDs.
  const union = await search({ q: "diffusion", topic: ["Generative", "Agents"] });
  assert.equal(union.total, 3);
  assert.deepEqual(union.facets.topic, { Generative: 2, Agents: 1, Theory: 1 });
  assert.deepEqual(union.facets.presentation, { Poster: 2, Oral: 1 });
  const narrowed = await search({ q: "diffusion", topic: ["Generative", "Agents"], presentation: ["Poster", "Oral"] });
  assert.equal(narrowed.total, 3);
  const posterOnly = await search({ q: "diffusion", topic: ["Generative", "Agents"], presentation: ["Poster"] });
  assert.equal(posterOnly.total, 2);
  // Oral's count is what adding it back would contribute.
  assert.deepEqual(posterOnly.facets.presentation, { Poster: 2, Oral: 1 });
});

await check("author filter applies to counts", async () => {
  const { total, facets } = await search({ q: "diffusion", author: "Ada" });
  assert.equal(total, 2);
  assert.deepEqual(facets.venue, { NeurIPS: 1, ICML: 1 });
  assert.deepEqual(facets.presentation, { Poster: 2 });
});

await check("counts stay inside the searched scope", async () => {
  const { total, facets } = await search({ q: "diffusion" }, ["neurips/2026"]);
  assert.equal(total, 3);
  assert.deepEqual(facets.venue, { NeurIPS: 3 });
  assert.deepEqual(facets.year, { 2026: 3 });
});

await check("count action returns the same facets as search", async () => {
  const filters = { ...base, q: "diffusion", presentation: ["Poster"] };
  const counted = await corpus("count", { filters, keys: BOTH });
  const searched = await search({ q: "diffusion", presentation: ["Poster"] });
  assert.equal(counted.count, searched.total);
  assert.deepEqual(
    Object.fromEntries(Object.entries(counted.facets).map(([key, entries]) => [key, Object.fromEntries(entries)])),
    searched.facets);
});

await check("no-terms query yields zero total and empty counts", async () => {
  const { total, facets } = await search({ q: "!!!" });
  assert.equal(total, 0);
  for (const entries of Object.values(facets)) assert.deepEqual(entries, {});
});

await check("exact-ID query counts only the identified paper", async () => {
  const { total, facets } = await search({ q: "neurips-2026-p2" });
  assert.equal(total, 1);
  assert.deepEqual(facets.venue, { NeurIPS: 1 });
  assert.deepEqual(facets.presentation, { Oral: 1 });
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("10 passed");

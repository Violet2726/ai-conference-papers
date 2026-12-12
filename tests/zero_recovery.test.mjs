// Regression tests for zero-result recovery (corpus.js).
// Run: node tests/zero_recovery.test.mjs  (from the repo root; no framework)
// A misspelled term used to be a dead end: "diffussion" returned nothing
// and the empty state offered only scope and filter actions. The corpus
// now names the dead term and offers verified alternatives — a spelling
// correction from its own vocabulary, the query without the dead term,
// an unquoted phrase, or the query without its exclusions — each checked
// to return papers under the current filters before it is offered.
import { strict as assert } from "node:assert";
import {
  createCorpus, editDistance, parseSearchQuery, serializeQueryParts, suggestCorrection,
} from "../src/corpus.js";

let failed = 0;
async function check(name, fn) {
  try { await fn(); console.log(`ok   ${name}`); }
  catch (error) { failed++; console.log(`FAIL ${name}\n     ${error.message}`); }
}

await check("edit distance counts transposition once and respects the bound", () => {
  assert.equal(editDistance("langauge", "language", 2), 1);
  assert.equal(editDistance("diffussion", "diffusion", 2), 1);
  assert.equal(editDistance("quantum", "diffusion", 2), 3);
});

await check("correction needs a long enough term and a used neighbour", () => {
  const vocab = new Map([["diffusion", 1016], ["diffuse", 40], ["model", 5000]]);
  assert.equal(suggestCorrection("diffussion", vocab), "diffusion");
  assert.equal(suggestCorrection("mod", vocab), null);
  assert.equal(suggestCorrection("quantumxyz", vocab), null);
  // Two edits only for long words whose neighbour the corpus really uses.
  assert.equal(suggestCorrection("diffusoinn", new Map([["diffusion", 2]])), null);
  assert.equal(suggestCorrection("diffusoinn", vocab), "diffusion");
});

await check("serialization preserves typed words, fields, exclusions, OR", () => {
  assert.equal(
    serializeQueryParts(parseSearchQuery('title:diffusion -survey "flow matching" OR author:vaswani')),
    'title:diffusion -survey "flow matching" OR author:vaswani');
  assert.equal(
    serializeQueryParts(parseSearchQuery("large language model diffusion")),
    "large language model diffusion");
});

const row = (id, title, abstract, authors = ["Jane Doe"]) => [
  id, "NeurIPS", 2026, title, authors, abstract, "Main", "Agents", "Poster",
  "https://example.com/paper", null, null, null,
];
const ROWS = [
  row("neurips-2026-p1", "Masked Diffusion Language Models", "Diffusion sampling for generation."),
  row("neurips-2026-p2", "Diffusion Models: A Survey", "A survey of diffusion architecture."),
  row("neurips-2026-p3", "Transformer Architecture", "Attention is all you need."),
  row("neurips-2026-p4", "Reinforcement Learning", "Policy gradient methods."),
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
async function search(q, extra = {}) {
  return corpus("search", {
    filters: { ...base, q, ...extra }, keys: ["neurips/2026"], page: 1, per: 20,
  });
}

await check("misspelling offers the corrected query with its count", async () => {
  const result = await search("diffussion");
  assert.equal(result.total, 0);
  assert.deepEqual(result.recovery.offers[0],
    { kind: "corrected", query: "diffusion", count: 2, corrections: [["diffussion", "diffusion"]] });
});

await check("one dead term among live ones corrects in place", async () => {
  const result = await search("transformer architecure");
  assert.equal(result.recovery.offers[0].kind, "corrected");
  assert.equal(result.recovery.offers[0].query, "transformer architecture");
  assert.equal(result.recovery.offers[0].count, 1);
});

await check("uncorrectable dead term offers dropping it, and names it", async () => {
  const result = await search("diffusion quantumxyz");
  assert.deepEqual(result.recovery.offers,
    [{ kind: "drop", query: "diffusion", count: 2, dead: ["quantumxyz"] }]);
});

await check("dead phrase with live words offers the unquoted query", async () => {
  const result = await search('"diffusion masked"');
  assert.equal(result.total, 0);
  const unquoted = result.recovery.offers.find((offer) => offer.kind === "unquoted");
  assert.equal(unquoted.query, "diffusion masked");
  assert.equal(unquoted.count, 1);
});

await check("misspelled phrase word is corrected inside the quotes", async () => {
  const result = await search('"masked diffusionn"');
  assert.equal(result.recovery.offers[0].kind, "corrected");
  assert.equal(result.recovery.offers[0].query, '"masked diffusion"');
  assert.equal(result.recovery.offers[0].count, 1);
});

await check("exclusion veto offers the query without exclusions", async () => {
  const result = await search("diffusion -diffusion");
  assert.deepEqual(result.recovery.offers,
    [{ kind: "no-exclusions", query: "diffusion", count: 2 }]);
});

await check("field-qualified typo corrects within that field", async () => {
  const result = await search("title:diffussion");
  assert.equal(result.recovery.offers[0].query, "title:diffusion");
  assert.equal(result.recovery.offers[0].count, 2);
});

await check("filters hiding everything are named with their count", async () => {
  const result = await search("diffusion", { venue: "ICML" });
  assert.equal(result.total, 0);
  assert.deepEqual(result.recovery, { offers: [], filtered: 2 });
});

await check("a correction the filters would still empty is not offered", async () => {
  const result = await search("diffussion", { venue: "ICML" });
  assert.equal(result.total, 0);
  assert.deepEqual(result.recovery.offers, []);
  assert.deepEqual(result.recovery.dead, ["diffussion"]);
});

await check("non-zero searches carry no recovery", async () => {
  const result = await search("diffusion");
  assert.equal(result.total, 2);
  assert.equal(result.recovery, undefined);
});

await check("exact identifier misses get no spelling recovery", async () => {
  const result = await search("neurips-2026-nope");
  assert.equal(result.total, 0);
  assert.equal(result.recovery, null);
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all passed");

// Regression tests for acronym synonym expansion (corpus.js).
// Run: node tests/acronym_expansion.test.mjs
// "LLM" and "large language model" used to retrieve largely disjoint sets;
// expansion is symmetric, same-field, disclosed, and quoted queries stay
// exact. Ambiguous acronyms (SAM…) never expand.
import { strict as assert } from "node:assert";
import {
  ACRONYM_EXPANSIONS, SEARCH_FIELDS, parseSearchQuery, queryExpansions,
  scorePaper, searchTokens, stemSearchWord,
} from "../src/corpus.js";
import { highlight } from "../src/paper-format.js";

function recordFor({ title = "", abstract = "", topic = "", authors = [] }) {
  const values = { title, abstract, topic };
  const fields = SEARCH_FIELDS.map((field) => searchTokens(values[field]).map((token) => token.text));
  const authorTokens = authors.map((author) => searchTokens(author).map((token) => token.text));
  return {
    fields,
    stems: fields.map((field) => new Set(field.map(stemSearchWord))),
    authorTokens,
    authorStems: new Set(authorTokens.flat().map(stemSearchWord)),
  };
}
const score = (record, query, any = false) => scorePaper(record, parseSearchQuery(query), any);

let failed = 0;
function check(name, actual, expected) {
  try {
    assert.deepEqual(actual, expected);
    console.log(`ok   ${name}`);
  } catch {
    failed++;
    console.log(`FAIL ${name}\n     expected: ${JSON.stringify(expected)}\n     actual:   ${JSON.stringify(actual)}`);
  }
}

check("acronym matches expansion in title",
  score(recordFor({ title: "Large Language Model Agents" }), "LLM"), 6);
check("acronym matches expansion in abstract",
  score(recordFor({ title: "Agents", abstract: "a large language model study" }), "LLM"), 1);
check("expansion words scattered across fields do not match",
  score(recordFor({ title: "Large Agents", abstract: "language model study" }), "LLM"), -1);
check("acronym and expansion in one field count once",
  score(recordFor({ title: "LLM: A Large Language Model" }), "LLM"), 6);
check("typed expansion matches acronym-only paper",
  score(recordFor({ title: "LLM Agents" }), "large language model"), 6);
check("typed plural expansion groups the same",
  score(recordFor({ title: "LLM Agents" }), "large language models"), 6);
check("expansion plus another term still requires both",
  score(recordFor({ title: "LLM Agents" }), "large language model diffusion"), -1);
check("longest expansion wins (RLHF over RL)",
  parseSearchQuery("reinforcement learning from human feedback").map((part) => part.text), ["rlhf"]);
check("stopwords inside a typed expansion are consumed",
  parseSearchQuery("chain of thought prompting").map((part) => part.text), ["cot", "prompt"]);
check("quoted acronym stays exact",
  score(recordFor({ title: "Large Language Model Agents" }), '"LLM"'), -1);
check("quoted expansion stays exact",
  score(recordFor({ title: "LLM Agents" }), '"large language model"'), -1);
check("prefix term never expands",
  parseSearchQuery("llm*")[0].expansion, undefined);
check("ambiguous acronym does not expand",
  parseSearchQuery("SAM")[0].expansion, undefined);
check("plural acronym expands",
  score(recordFor({ title: "Vision Transformer Scaling" }), "ViTs"), 6);
check("any mode counts an expansion match",
  score(recordFor({ title: "Graph Neural Network" }), "GNN diffusion", true), 1006);
check("disclosure lists what expanded, with display forms",
  queryExpansions("ViT and LLM diffusion"),
  [{ acronym: "ViT", phrase: "vision transformer" },
   { acronym: "LLM", phrase: "large language model" }]);
check("disclosure is empty for exact queries",
  queryExpansions('"LLM" diffusion'), []);
check("every expansion is at least two words",
  Object.values(ACRONYM_EXPANSIONS).every((phrase) => phrase.split(" ").length >= 2), true);
check("highlight marks the expansion that matched",
  highlight("Large Language Model Agents", "LLM"),
  "<mark>Large Language Model</mark> Agents");
check("highlight marks the acronym for a typed expansion",
  highlight("LLM Agents", "large language model"), "<mark>LLM</mark> Agents");

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("20 passed");

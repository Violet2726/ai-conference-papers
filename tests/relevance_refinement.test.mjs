// Regression tests for within-tier relevance refinement (corpus.js).
// Run: node tests/relevance_refinement.test.mjs
// Field weights alone left every title match tied, so relevance order
// fell through to year then title A–Z: "vision transformer" led with a
// title containing both words far apart, and an author search buried
// the paper that author led. The refinement orders inside a tier by
// title coverage/adjacency/position, abstract centrality, and byline
// position, and stays under 1 so it never overturns a field weight.
import { strict as assert } from "node:assert";
import {
  SEARCH_FIELDS, parseSearchQuery, relevanceRefinement, scorePaper,
  searchTokens, stemSearchWord,
} from "../src/corpus.js";

function recordFor({ title = "", abstract = "", topic = "", authors = [] }) {
  const values = { title, abstract, topic };
  const fields = SEARCH_FIELDS.map((field) =>
    searchTokens(values[field]).map((token) => token.text));
  const authorTokens = authors.map((author) =>
    searchTokens(author).map((token) => token.text));
  return {
    fields,
    stems: fields.map((field) => new Set(field.map(stemSearchWord))),
    authorTokens,
    authorStems: new Set(authorTokens.flat().map(stemSearchWord)),
  };
}
const refine = (record, query) =>
  relevanceRefinement(record, parseSearchQuery(query));

let failed = 0;
function check(name, condition) {
  if (condition) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}`); }
}

// The observed failure: both words in the title, scattered vs adjacent.
const scattered = recordFor({
  title: "A Spark of Vision-Language Intelligence: Autoregressive Transformer for Image Generation",
});
const adjacent = recordFor({ title: "Vision Transformer Scaling Laws" });
check("adjacent title phrase outranks scattered title words",
  refine(adjacent, "vision transformer") > refine(scattered, "vision transformer"));
check("acronym query ranks the same titles as its expansion",
  refine(adjacent, "ViT") > refine(scattered, "ViT"));

// Focused short title vs incidental mention in a long title.
check("short focused title outranks long incidental title",
  refine(recordFor({ title: "Diffusion Models" }), "diffusion")
    > refine(recordFor({
      title: "On the Theory and Practice of Sampling from Diffusion Processes in High Dimensions",
    }), "diffusion"));

// Method named first vs named late.
check("title naming the query first outranks naming it late",
  refine(recordFor({ title: "LoRA for Federated Fine-Tuning" }), "LoRA")
    > refine(recordFor({ title: "Federated Fine-Tuning with LoRA" }), "LoRA"));

// Author search: the paper the author led before one they co-authored.
check("first author outranks later co-author",
  refine(recordFor({ title: "Preference Optimization", authors: ["Rafael Rafailov", "Chelsea Finn"] }), "Rafailov")
    > refine(recordFor({ title: "Reward Models", authors: ["A One", "B Two", "Rafael Rafailov"] }), "Rafailov"));

// Abstract centrality inside the abstract-only tier.
check("abstract returning to the term outranks one mention",
  refine(recordFor({ title: "Sampling", abstract: "diffusion diffusion diffusion models" }), "diffusion")
    > refine(recordFor({ title: "Sampling", abstract: "we use diffusion once" }), "diffusion"));

// Bounded: never overturns a field-weight difference, zero without
// positive terms (exclusion-only browsing keeps its order).
const everything = recordFor({
  title: "Diffusion", abstract: "diffusion ".repeat(20),
  authors: ["Diffusion Author"],
});
check("refinement stays under one field-weight step",
  refine(everything, "diffusion") < 1
    && scorePaper(everything, parseSearchQuery("diffusion")) === 9);
check("exclusion-only query has no refinement",
  refine(everything, "-survey") === 0);
check("field-qualified abstract query ignores the title",
  refine(recordFor({ title: "Diffusion", abstract: "plain" }), "abstract:diffusion")
    < refine(recordFor({ title: "Plain", abstract: "diffusion diffusion" }), "abstract:diffusion"));

assert.equal(failed, 0);
console.log("8 passed");

// Regression tests for the search relevance weights (corpus.js).
// Run: node tests/search_weights.test.mjs  (from the repo root; no framework, no browser)
// These guard P1-14: the weights used to be a bare [6, 1, 2] array indexed
// by field position, with a bare `2` for author matches and another bare `2`
// as the fallback. They are now named (FIELD_WEIGHTS / AUTHOR_WEIGHT) and
// keyed by field name, and scorePaper() is a module-level pure function so
// the ranking contract is pinned here: a title match outweighs a topic
// match, which outweighs an abstract match; an author match counts as much
// as a topic match; one occurrence per field is enough, repeats do not stack.
import { strict as assert } from "node:assert";
import {
  AUTHOR_WEIGHT, FIELD_WEIGHTS, SEARCH_FIELDS,
  parseSearchQuery, scorePaper, searchTokens, stemSearchWord,
} from "../src/corpus.js";

// Builds a record the way load() does, from plain field values.
function recordFor({ title = "", abstract = "", topic = "", authors = [] }) {
  const values = { title, abstract: abstract || "", topic: topic || "" };
  const fields = SEARCH_FIELDS.map((field) => searchTokens(values[field]).map((token) => token.text));
  const authorTokens = authors.map((author) => searchTokens(author).map((token) => token.text));
  return {
    fields,
    stems: fields.map((field) => new Set(field.map(stemSearchWord))),
    authorTokens,
    authorStems: new Set(authorTokens.flat().map(stemSearchWord)),
  };
}

const cases = [
  ["title match is worth 6",
    recordFor({ title: "Quokka Methods" }), "quokka", false, 6],
  ["abstract match is worth 1",
    recordFor({ title: "Plain Methods", abstract: "A quokka study" }), "quokka", false, 1],
  ["topic match is worth 2",
    recordFor({ title: "Plain Methods", topic: "quokka" }), "quokka", false, 2],
  ["author match is worth 2",
    recordFor({ title: "Plain Methods", authors: ["Quokka Researcher"] }), "quokka", false, 2],
  ["title + abstract add up",
    recordFor({ title: "Quokka Methods", abstract: "A quokka study" }), "quokka", false, 7],
  ["topic + abstract add up",
    recordFor({ title: "Plain Methods", abstract: "A quokka study", topic: "quokka" }), "quokka", false, 3],
  ["title + author add up",
    recordFor({ title: "Quokka Methods", authors: ["Quokka Researcher"] }), "quokka", false, 8],
  ["repeated term in one field still counts once",
    recordFor({ title: "Quokka Quokka Quokka" }), "quokka", false, 6],
  ["no match scores -1",
    recordFor({ title: "Plain Methods" }), "quokka", false, -1],
  ["two terms, both in title",
    recordFor({ title: "Quokka Diffusion Methods" }), "quokka diffusion", false, 12],
  ["two terms, split across title and abstract",
    recordFor({ title: "Quokka Methods", abstract: "A diffusion study" }), "quokka diffusion", false, 7],
  ["two terms, one missing, scores -1",
    recordFor({ title: "Quokka Methods" }), "quokka diffusion", false, -1],
  ["any mode: one of two terms matched",
    recordFor({ title: "Quokka Methods" }), "quokka diffusion", true, 1006],
  ["any mode: none matched scores -1",
    recordFor({ title: "Plain Methods" }), "quokka diffusion", true, -1],
  ["phrase match in title is worth 6",
    recordFor({ title: "Multi Agent Debate" }), '"multi agent"', false, 6],
  ["phrase words out of order do not match",
    recordFor({ title: "Agent Multi Debate" }), '"multi agent"', false, -1],
  ["phrase words present but not adjacent do not match",
    recordFor({ title: "Multi Debate Agent" }), '"multi agent"', false, -1],
  ["phrase singular does not satisfy a plural phrase",
    recordFor({ title: "High Dimensional Sphere" }), '"high-dimensional spheres"', false, -1],
  ["phrase match in abstract is worth 1",
    recordFor({ title: "Plain Methods", abstract: "On high-dimensional spheres" }), '"high-dimensional spheres"', false, 1],
  ["phrase match by author is worth 2",
    recordFor({ title: "Plain Methods", authors: ["High Dimensional Spheres"] }), '"high-dimensional spheres"', false, 2],
  ["prefix match in title is worth 6",
    recordFor({ title: "Diffusion Methods" }), "diffus*", false, 6],
];

let failed = 0;
for (const [name, record, query, any, expected] of cases) {
  const actual = scorePaper(record, parseSearchQuery(query), any);
  if (actual === expected) console.log(`ok   ${name} -> ${actual}`);
  else {
    failed++;
    console.log(`FAIL ${name}\n     expected: ${expected}\n     actual:   ${actual}`);
  }
}

function valueCase(name, actual, expected) {
  try {
    assert.deepEqual(actual, expected);
    console.log(`ok   ${name} -> ${JSON.stringify(actual)}`);
  } catch {
    failed++;
    console.log(`FAIL ${name}\n     expected: ${JSON.stringify(expected)}\n     actual:   ${JSON.stringify(actual)}`);
  }
}
valueCase("field weights are title 6, abstract 1, topic 2",
  FIELD_WEIGHTS, { title: 6, abstract: 1, topic: 2 });
valueCase("author weight equals the topic weight",
  AUTHOR_WEIGHT, FIELD_WEIGHTS.topic);
valueCase("searchable fields are title, abstract, topic",
  SEARCH_FIELDS, ["title", "abstract", "topic"]);
valueCase("every searchable field has a weight",
  [...SEARCH_FIELDS].sort(), Object.keys(FIELD_WEIGHTS).sort());
valueCase("title outweighs topic outweighs abstract",
  [FIELD_WEIGHTS.title > FIELD_WEIGHTS.topic, FIELD_WEIGHTS.topic > FIELD_WEIGHTS.abstract],
  [true, true]);

const total = cases.length + 5;
if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log(`${total} passed`);
assert.equal(failed, 0);

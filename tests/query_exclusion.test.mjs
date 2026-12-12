// Regression tests for query exclusion (corpus.js).
// Run: node tests/query_exclusion.test.mjs
// "-survey" used to lose its minus and require the term instead of
// vetoing it — the query meant the opposite of what was typed.
import { strict as assert } from "node:assert";
import {
  SEARCH_FIELDS, parseSearchQuery, queryExclusions, queryExpansions,
  scorePaper, scoreTranslatedPaper, searchTokens, stemSearchWord, translateCjkQuery,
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
const diffusion = recordFor({ title: "Diffusion Models", abstract: "image generation" });
const survey = recordFor({ title: "Diffusion Models: A Survey", abstract: "image generation" });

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

check("excluded term vetoes a matching paper", score(survey, "diffusion -survey"), -1);
check("excluded term leaves other papers", score(diffusion, "diffusion -survey"), 6);
check("fullwidth minus also excludes", score(survey, "diffusion －survey"), -1);
check("excluded phrase vetoes", score(diffusion, 'diffusion -"image generation"'), -1);
check("excluded phrase leaves non-matching papers",
  score(recordFor({ title: "Diffusion Models", abstract: "video synthesis" }),
    'diffusion -"image generation"'), 6);
check("only-exclusion query browses the rest", score(diffusion, "-survey"), 0);
check("only-exclusion query still vetoes", score(survey, "-survey"), -1);
check("exclusion vetoes in any mode too", score(survey, "diffusion quokka -survey", true), -1);
check("excluded prefix vetoes", score(survey, "diffusion -surv*"), -1);
check("excluded acronym vetoes its expansion",
  score(recordFor({ title: "Diffusion with a Large Language Model" }), "diffusion -LLM"), -1);
check("excluded author vetoes",
  score(recordFor({ title: "Diffusion Models", authors: ["Jane Survey"] }), "diffusion -survey"), -1);
check("hyphen inside a word is not an operator",
  parseSearchQuery("state-of-the-art").every((part) => !part.exclude), true);
check("excluded hyphenated term is one phrase, not common words",
  score(recordFor({ title: "Diffusion of the People" }), "diffusion -state-of-the-art"), 6);
check("excluded CJK term vetoes through the translation",
  scoreTranslatedPaper(diffusion, parseSearchQuery("diffusion -综述"), false,
    { title: "扩散模型综述", abstract: "" }), -1);
check("excluded term vetoes through the note",
  scoreTranslatedPaper(diffusion, parseSearchQuery("diffusion -weak"), false, null, "weak eval"), -1);
check("disclosure lists exclusions", queryExclusions('diffusion -survey -"image generation"'),
  ["survey", '"image generation"']);
check("excluded acronym is not disclosed as expansion", queryExpansions("diffusion -LLM"), []);
check("CJK one-click translation keeps the exclusion minus",
  translateCjkQuery("扩散模型 -survey", new Map([["扩散模型", "diffusion"]])),
  "diffusion -survey");
check("CJK one-click translation keeps an excluded label",
  translateCjkQuery("扩散模型 -扩散模型", new Map([["扩散模型", "diffusion"]])),
  "diffusion -diffusion");
check("highlight never marks an excluded term",
  highlight("Diffusion Survey", "diffusion -survey"), "<mark>Diffusion</mark> Survey");

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("20 passed");

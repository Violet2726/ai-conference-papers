// Regression tests for OR groups and field qualifiers (corpus.js).
// Run: node tests/query_syntax.test.mjs
// "diffusion OR flow" used to require the word "or" (91 papers instead of
// the union) and "title:diffusion" searched for the word "title" too
// (0 papers) — syntax researchers bring from every scholarly search box
// silently meant something else here.
import { strict as assert } from "node:assert";
import {
  SEARCH_FIELDS, parseSearchQuery, queryExclusions, queryHasNoSearchTerms,
  scorePaper, scoreTranslatedPaper, searchTokens, stemSearchWord,
  translateCjkQuery,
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
const diffusion = recordFor({ title: "Diffusion Models", abstract: "image generation survey", authors: ["Jane Doe"] });
const flow = recordFor({ title: "Flow Matching", abstract: "image generation", authors: ["John Roe"] });
const both = recordFor({ title: "Diffusion and Flow", abstract: "survey of both" });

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

// OR groups: union, AND binds tighter, both sides score higher.
check("OR matches either side", [score(diffusion, "diffusion OR flow") > 0, score(flow, "diffusion OR flow") > 0], [true, true]);
check("OR rejects neither side", score(recordFor({ title: "Transformers" }), "diffusion OR flow"), -1);
check("AND binds tighter than OR",
  score(flow, "diffusion models OR flow matching"), 12);
check("AND group half-matched does not qualify",
  score(recordFor({ title: "Diffusion" }), "diffusion models OR flow matching"), -1);
check("matching both OR sides scores above one side",
  score(both, "diffusion OR flow") > score(diffusion, "diffusion OR flow"), true);
check("lowercase or stays an ordinary word",
  score(recordFor({ title: "This or That" }), "this or that") > 0, true);
check("exclusion vetoes across OR groups", score(both, "diffusion OR flow -survey"), -1);
check("exclusion leaves the other group", score(flow, "diffusion OR flow -survey") > 0, true);
check("leading/trailing OR is ignored",
  [score(diffusion, "OR diffusion") > 0, score(diffusion, "diffusion OR") > 0], [true, true]);
check("bare OR has no search terms", queryHasNoSearchTerms("OR"), true);
check("any mode still flattens groups",
  score(diffusion, "diffusion models OR quokka", true) > 0, true);
check("expansion does not merge across OR",
  parseSearchQuery("large OR language model").some((part) => part.expansion), false);

// Field qualifiers.
check("title: matches the title", score(diffusion, "title:diffusion"), 6);
check("title: ignores the abstract", score(diffusion, "title:survey"), -1);
check("abstract: matches the abstract", score(diffusion, "abstract:survey"), 1);
check("author: matches authors only",
  [score(diffusion, "author:doe"), score(diffusion, "author:diffusion")], [2, -1]);
check("author: phrase stays within one author",
  score(recordFor({ authors: ["Yann LeCun", "Jane Doe"] }), 'author:"yann lecun"') > 0, true);
check("topic: matches the topic field",
  score(recordFor({ topic: "Computer Vision" }), "topic:vision"), 2);
check("field phrase", score(flow, 'title:"flow matching"'), 6);
check("field qualifier apart from its phrase", score(flow, 'title: "flow matching"'), 6);
check("field prefix", score(diffusion, "title:diff*"), 6);
check("field exclusion vetoes only that field",
  [score(diffusion, "diffusion -title:survey"), score(diffusion, "diffusion -abstract:survey")],
  [6, -1]);
check("field acronym expands within the field",
  score(recordFor({ title: "A Large Language Model Study" }), "title:llm"), 6);
check("field acronym does not leak to other fields",
  score(recordFor({ abstract: "a large language model study" }), "title:llm"), -1);
check("unknown qualifier stays plain terms",
  parseSearchQuery("venue:neurips").map((part) => part.text), ["venue", "neurip"]);
check("exclusion disclosure names the field",
  queryExclusions("diffusion -title:survey"), ["title:survey"]);
check("OR with field qualifiers",
  score(flow, "title:diffusion OR title:flow"), 6);

// Notes and translations respect fields.
check("note: searches only the note",
  scoreTranslatedPaper(diffusion, parseSearchQuery("note:weak"), false, null, "weak eval"), 4);
check("title: is not satisfied by the note",
  scoreTranslatedPaper(diffusion, parseSearchQuery("title:weak"), false, null, "weak eval"), -1);
check("title: CJK searches the translated title only",
  scoreTranslatedPaper(diffusion, parseSearchQuery("title:频率感知"), false,
    { title: "频率感知扩散", abstract: "" }), 6);
check("abstract: CJK does not match the translated title",
  scoreTranslatedPaper(diffusion, parseSearchQuery("abstract:频率感知"), false,
    { title: "频率感知扩散", abstract: "" }), -1);

// Highlighting respects fields.
check("author: does not highlight in the abstract",
  highlight("Doe et al. show diffusion", "author:doe", "abstract").includes("<mark>"), false);
check("title: highlights in the title",
  highlight("Diffusion Models", "title:diffusion", "title").includes("<mark>Diffusion</mark>"), true);
check("title: does not highlight in the abstract",
  highlight("diffusion in the abstract", "title:diffusion", "abstract").includes("<mark>"), false);

// Chinese one-click composition keeps qualifiers and OR.
const labels = new Map([["扩散模型", "diffusion"], ["流匹配", "flow matching"]]);
check("CJK composition keeps the field qualifier",
  translateCjkQuery("title:扩散模型", labels), "title:diffusion");
check("CJK composition keeps OR",
  translateCjkQuery("扩散模型 OR 流匹配", labels), "diffusion OR flow matching");

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all query syntax checks passed");

// Regression tests for finding translated papers again (corpus.js,
// src/app/search.js, src/app/reading-list.js, index.html).
// Run: node tests/translated_search.test.mjs (from the repo root; no browser)
// Contract: a cached title/abstract translation is searchable content. A
// CJK query matches the Chinese title/abstract by substring at the English
// field weights, a mixed query needs both sides, and the translated-only
// filter exists in search and in the reading list, travels in URLs and
// snapshots like unread-only, and re-reads the cache after a translation
// completes or translations are cleared. Before this, translating a paper
// and then searching its Chinese title returned zero results with guidance
// claiming Chinese could not match anything.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import {
  SEARCH_FIELDS, parseSearchQuery, scoreTranslatedPaper, searchTokens, stemSearchWord,
} from "../src/corpus.js";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (...parts) => readFileSync(join(root, ...parts), "utf8");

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

const record = recordFor({
  title: "Frequency-Aware Error Correction for Diffusion Models",
  abstract: "We study error accumulation in diffusion sampling.",
});
const translation = {
  id: "neurips-2026-x",
  title: "扩散模型中的频率感知误差修正",
  abstract: "本文研究扩散采样中的误差累积，提出频率感知的修正方法。",
};

const cases = [
  ["CJK in translated title and abstract adds up", "频率感知", false, translation, 7],
  ["CJK only in translated abstract is worth 1", "误差累积", false, translation, 1],
  ["CJK absent from translation scores -1", "注意力机制", false, translation, -1],
  ["CJK without a translation scores -1", "频率感知", false, null, -1],
  ["mixed query needs both sides", "频率感知 diffusion", false, translation, 7 + 7],
  ["mixed query with missing English side scores -1", "频率感知 quokka", false, translation, -1],
  ["English query ignores the translation", "diffusion", false, translation, 7],
  ["any mode counts a CJK match", "频率感知 quokka", true, translation, 1007],
  ["quoted CJK phrase matches by substring", '"频率感知误差"', false, translation, 6],
];

let failed = 0;
for (const [name, query, any, entry, expected] of cases) {
  const actual = scoreTranslatedPaper(record, parseSearchQuery(query), any, entry);
  if (actual === expected) console.log(`ok   ${name} -> ${actual}`);
  else {
    failed++;
    console.log(`FAIL ${name}\n     expected: ${expected}\n     actual:   ${actual}`);
  }
}

function check(name, ok) {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}`); }
}

const search = read("src", "app", "search.js");
const filters = read("src", "app", "filters.js");
const readingList = read("src", "app", "reading-list.js");
const navigation = read("src", "app", "navigation.js");
const indexHtml = read("index.html");
const corpus = read("src", "corpus.js");

check("search and list both offer 只看已译",
  indexHtml.includes('id="f-translated"') && indexHtml.includes('id="list-translated"'));
check("translated filter is wired like unread",
  filters.includes('$("#f-translated").onchange') &&
  filters.includes('"any", "unread", "translated"'));
check("translated travels in the URL",
  navigation.includes('params.set("translated", "1")'));
check("translated travels in snapshots and descriptions",
  search.includes("clean.translated = source?.translated === true") &&
  search.includes('item.translated ? "只看已译"'));
check("translations attach only when they can change the answer",
  search.includes("if (filters.translated || queryHasCjk(filters.q))"));
check("cache changes invalidate the frozen translation set",
  search.includes("translationsStale") &&
  search.includes('"acp:summary-translation-ready"') &&
  search.includes('"acp:summary-translations-cleared"'));
check("corpus filters by translated ids, exact ID bypasses",
  corpus.includes("filters.translated && !identity && !translations?.has(paper.id)"));
check("empty state explains CJK matches local translations",
  search.includes("中文关键词只能匹配本机已译论文的中文标题与摘要"));
check("history labels translated papers in Chinese first",
  search.includes("getSummaryTranslations?.() || []).find((entry) => entry.id === item.id)?.title"));
check("reading list translated-only reads the cache live",
  readingList.includes("listTranslatedOnly") &&
  readingList.includes('addEventListener(event, () => { if (listTranslatedOnly) renderReadingList(); })'));

assert.equal(failed, 0, `${failed} translated-search checks failed`);
console.log("all translated-search checks passed");

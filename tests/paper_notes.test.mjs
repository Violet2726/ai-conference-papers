// Regression tests for personal paper notes (src/app/notes.js and wiring).
// Run: node tests/paper_notes.test.mjs (from the repo root; no browser)
// Contract: a note is authored content kept per paper on this device —
// bounded, never silently dropped, malformed storage preserved — and it
// surfaces in the reader editor, on cards, and in the reading list.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { NOTE_LIMIT, NOTE_TEXT_LIMIT, parseNotes, updateNotes } from "../src/app/notes.js";
import { NOTE_WEIGHT, SEARCH_FIELDS, parseSearchQuery, scoreTranslatedPaper, searchTokens, stemSearchWord } from "../src/corpus.js";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (...parts) => readFileSync(join(root, ...parts), "utf8");

let failed = 0;
function check(name, ok) {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}`); }
}

// parse: empty and malformed are distinct — malformed must be preserved.
assert.deepEqual(parseNotes(""), {});
assert.deepEqual(parseNotes(null), {});
assert.equal(parseNotes("{broken"), null);
assert.equal(parseNotes("[1,2]"), null);
assert.deepEqual(
  parseNotes(JSON.stringify({ a: { text: "判断", updated: 5 }, b: { text: "  " }, c: "x" })),
  { a: { text: "判断", updated: 5 } },
);
check("parse distinguishes empty, malformed, and blank entries", true);

// update: set, replace, delete by blanking, cap text.
let result = updateNotes("", "p1", "与 κ 框架相关", 100);
assert.deepEqual(parseNotes(result.text), { p1: { text: "与 κ 框架相关", updated: 100 } });
result = updateNotes(result.text, "p1", "改判", 200);
assert.deepEqual(parseNotes(result.text), { p1: { text: "改判", updated: 200 } });
result = updateNotes(result.text, "p1", "   ", 300);
assert.deepEqual(parseNotes(result.text), {});
result = updateNotes("", "p1", "x".repeat(NOTE_TEXT_LIMIT + 50), 1);
assert.equal(parseNotes(result.text).p1.text.length, NOTE_TEXT_LIMIT);
check("update sets, replaces, deletes on blank, caps length", true);

// malformed storage is never overwritten.
assert.equal(updateNotes("{broken", "p1", "note").text, null);
check("malformed storage preserved", true);

// eviction: least recently edited first, and reported to the caller.
const many = {};
for (let i = 0; i < NOTE_LIMIT; i++) many[`p${i}`] = { text: `n${i}`, updated: i };
result = updateNotes(JSON.stringify(many), "new", "fresh", NOTE_LIMIT + 1);
assert.deepEqual(result.evicted, ["p0"]);
assert.equal(Object.keys(parseNotes(result.text)).length, NOTE_LIMIT);
assert.ok(parseNotes(result.text).new);
check("eviction drops least recently edited and reports it", true);

// Wiring: reader editor, card mark, list filter, settings clear.
const paperView = read("src", "app", "paper-view.js");
const readingList = read("src", "app", "reading-list.js");
const indexHtml = read("index.html");
const app = read("src", "app.js");
check("reader has a note editor with autosave flush on switch/close",
  paperView.includes('id="reader-note-text"') && paperView.includes("flushNote()") &&
  paperView.includes('maxlength="4000"'));
check("cards paint the note mark and excerpt",
  paperView.includes("paintNote(card") && paperView.includes('"笔记"'));
check("reading list offers 只看有笔记 and matches note text",
  indexHtml.includes('id="list-noted"') && readingList.includes("noteTexts.get(paper.id)"));
check("settings can clear all notes",
  indexHtml.includes('id="settings-clear-notes"') && app.includes("notes.clear()"));

// Search: note text matches in both languages at NOTE_WEIGHT; a query
// word only in the note finds the paper, mixed queries need both sides.
function recordFor({ title = "", abstract = "", topic = "", authors = [] }) {
  const values = { title, abstract, topic };
  const fields = SEARCH_FIELDS.map((field) => searchTokens(values[field]).map((token) => token.text));
  const authorTokens = authors.map((author) => searchTokens(author).map((token) => token.text));
  return { fields, stems: fields.map((field) => new Set(field.map(stemSearchWord))),
    authorTokens, authorStems: new Set(authorTokens.flat().map(stemSearchWord)) };
}
const record = recordFor({ title: "Frequency-Aware Error Correction", abstract: "We study diffusion sampling." });
const note = "与错误一致性 κ 相关，weak eval 待查";
assert.equal(scoreTranslatedPaper(record, parseSearchQuery("错误一致性"), false, null, note), NOTE_WEIGHT);
assert.equal(scoreTranslatedPaper(record, parseSearchQuery("weak"), false, null, note), NOTE_WEIGHT);
assert.equal(scoreTranslatedPaper(record, parseSearchQuery("错误一致性 diffusion"), false, null, note), NOTE_WEIGHT + 1);
assert.equal(scoreTranslatedPaper(record, parseSearchQuery("错误一致性 quokka"), false, null, note), -1);
assert.equal(scoreTranslatedPaper(record, parseSearchQuery("错误一致性"), false, null, ""), -1);
check("note text is searchable in Chinese and English", true);

const search = read("src", "app", "search.js");
const corpus = read("src", "corpus.js");
const exporter = read("src", "app", "export.js");
const comparison = read("src", "app", "comparison.js");
check("noted-only filter travels like translated-only",
  indexHtml.includes('id="f-noted"') && search.includes("clean.noted") &&
  corpus.includes("filters.noted") && read("src", "app", "navigation.js").includes('"noted"'));
check("exports carry notes outside citations",
  exporter.includes("**我的笔记**") && exporter.includes("abstract_zh,note,") &&
  comparison.includes('"我的笔记"'));

if (failed) { console.log(`${failed} failing`); process.exit(1); }
console.log("all paper-notes checks passed");

// Regression tests for personal paper notes (src/app/notes.js and wiring).
// Run: node tests/paper_notes.test.mjs (from the repo root; no browser)
// Contract: a note is authored content kept per paper on this device —
// never auto-evicted, malformed storage preserved — and it surfaces in
// the reader editor, on cards, and in the reading list. It never enters
// ordinary search matching or ranking.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { NOTE_TEXT_LIMIT, parseNotes, updateNotes } from "../src/app/notes.js";
import { SEARCH_FIELDS, parseSearchQuery, scorePaper, searchTokens, stemSearchWord } from "../src/corpus.js";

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
assert.deepEqual(parseNotes(result), { p1: { text: "与 κ 框架相关", updated: 100 } });
result = updateNotes(result, "p1", "改判", 200);
assert.deepEqual(parseNotes(result), { p1: { text: "改判", updated: 200 } });
result = updateNotes(result, "p1", "   ", 300);
assert.deepEqual(parseNotes(result), {});
result = updateNotes("", "p1", "x".repeat(NOTE_TEXT_LIMIT + 50), 1);
assert.equal(parseNotes(result).p1.text.length, NOTE_TEXT_LIMIT);
check("update sets, replaces, deletes on blank, caps length", true);

// malformed storage is never overwritten.
assert.equal(updateNotes("{broken", "p1", "note"), null);
check("malformed storage preserved", true);

// no auto-eviction: authored content is never dropped to make room,
// however many notes accumulate.
const many = {};
for (let i = 0; i < 1500; i++) many[`p${i}`] = { text: `n${i}`, updated: i };
result = updateNotes(JSON.stringify(many), "new", "fresh", 2000);
assert.equal(Object.keys(parseNotes(result)).length, 1501);
assert.equal(parseNotes(result).p0.text, "n0");
assert.ok(parseNotes(result).new);
check("notes are never auto-evicted", true);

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

// Search decoupling: a word that exists only in a note must not find
// or rank the paper, and "note:" is not a search field.
function recordFor({ title = "", abstract = "", topic = "", authors = [] }) {
  const values = { title, abstract, topic };
  const fields = SEARCH_FIELDS.map((field) => searchTokens(values[field]).map((token) => token.text));
  const authorTokens = authors.map((author) => searchTokens(author).map((token) => token.text));
  return { fields, stems: fields.map((field) => new Set(field.map(stemSearchWord))),
    authorTokens, authorStems: new Set(authorTokens.flat().map(stemSearchWord)) };
}
const record = recordFor({ title: "Frequency-Aware Error Correction", abstract: "We study diffusion sampling." });
assert.equal(scorePaper(record, parseSearchQuery("错误一致性")), -1);
assert.equal(scorePaper(record, parseSearchQuery("weak")), -1);
assert.equal(scorePaper(record, parseSearchQuery("diffusion -weak")), 1);
assert.deepEqual(parseSearchQuery("note:weak").map((part) => part.text), ["note", "weak"]);
check("note text never enters ordinary search", true);

const search = read("src", "app", "search.js");
const corpus = read("src", "corpus.js");
const exporter = read("src", "app", "export.js");
const comparison = read("src", "app", "comparison.js");
check("search receives noted ids only, never note text",
  search.includes("getNotedIds") && !search.includes("attached.notes") &&
  corpus.includes("filters.notedIds") && !corpus.includes("NOTE_WEIGHT"));
check("noted-only filter travels in state and URL",
  indexHtml.includes('id="f-noted"') && search.includes("clean.noted") &&
  corpus.includes("filters.noted") && read("src", "app", "navigation.js").includes('"noted"'));
check("exports carry notes outside citations",
  exporter.includes("**我的笔记**") && exporter.includes("abstract_zh,note,") &&
  comparison.includes('"我的笔记"'));

// A saved note keeps its paper: the editor status promises the paper
// can be found in the reading list by its note, so a successful save
// ensures list membership (cap permitting, honestly reported), and
// every status line states the paper's actual list home — an empty
// note promises nothing.
check("note save ensures reading-list membership",
  paperView.includes("getLibrary().ensure(paper)") &&
  readingList.includes("ensure: ensureInList") &&
  readingList.includes("canAddToReadingList(readingList.size)"));
check("note status states actual list membership, empty note promises nothing",
  paperView.includes("function noteHomeText(id)") &&
  paperView.includes("尚未加入阅读清单") &&
  paperView.includes("阅读清单已满，未能加入清单") &&
  !paperView.includes('"笔记只保存在当前浏览器，可在阅读清单中按笔记找到这篇论文"'));

if (failed) { console.log(`${failed} failing`); process.exit(1); }
console.log("all paper-notes checks passed");

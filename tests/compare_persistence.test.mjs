// The comparison tray and the reading list persist paper snapshots and
// must accept exactly the same records on restore: one shared validator
// in storage.js, so a snapshot one surface wrote is never dropped by
// the other, and corrupt entries never restore as papers.
import { strict as assert } from "node:assert";
import test from "node:test";
import { validStoredPaper } from "../src/app/storage.js";

const paper = {
  id: "neurips-2026-abc", title: "A Paper", venue: "NeurIPS", year: 2026,
  authors: ["Ada Lovelace"], abstract: "Text.", pdf_url: "https://example.org/p.pdf",
};

test("a full snapshot restores", () => {
  assert.equal(validStoredPaper(paper), true);
  assert.equal(validStoredPaper({ ...paper, abstract: undefined, doi: null }), true);
});

test("corrupt entries do not restore as papers", () => {
  for (const bad of [null, "junk", 42, {}, { ...paper, id: 42 },
    { ...paper, title: null }, { ...paper, authors: "Ada" },
    { ...paper, authors: [42] }, { ...paper, year: "unknown" },
    { ...paper, abstract: 42 }]) {
    assert.ok(!validStoredPaper(bad), JSON.stringify(bad));
  }
});

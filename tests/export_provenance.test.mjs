// Tests for provenanceHeader() (paper-format.js): export files must carry
// the facts that make a citation list reproducible — export time, source
// query URL, index revision + updated date, paper count — in each format's
// own comment syntax, without ever printing "undefined" for missing facts.
// Run: node tests/export_provenance.test.mjs (from the repo root)
import { strict as assert } from "node:assert";
import { test } from "node:test";
import { provenanceHeader } from "../src/paper-format.js";

const META = {
  exportedAt: "2026-12-08T03:59:12.345Z",
  queryUrl: "http://127.0.0.1:8765/?q=diffusion&venue=NeurIPS&year=2026",
  indexRevision: "a54803bba32eff0c5230cb953b3340271b71ea9a",
  indexUpdated: "2026-12-06",
  count: 1016,
};

test("bib header uses % comment lines with all five facts", () => {
  const header = provenanceHeader("bib", META);
  assert.equal(header, [
    "% Exported from AI Conference Papers",
    "% Exported at: 2026-12-08T03:59:12.345Z",
    "% Source: http://127.0.0.1:8765/?q=diffusion&venue=NeurIPS&year=2026",
    "% Index: a54803bba32eff0c5230cb953b3340271b71ea9a (updated 2026-12-06)",
    "% Papers: 1016",
    "",
  ].join("\n"));
});

test("ris header carries all five facts in three lines (Zotero detection budget)", () => {
  const header = provenanceHeader("ris", META);
  assert.equal(header, [
    "# Exported from AI Conference Papers",
    "# Exported at: 2026-12-08T03:59:12.345Z · Source: http://127.0.0.1:8765/?q=diffusion&venue=NeurIPS&year=2026",
    "# Index: a54803bba32eff0c5230cb953b3340271b71ea9a (updated 2026-12-06) · Papers: 1016",
    "",
  ].join("\n"));
});

test("md header is a single HTML comment block", () => {
  const header = provenanceHeader("md", META);
  assert.equal(header, [
    "<!--",
    "Exported from AI Conference Papers",
    "Exported at: 2026-12-08T03:59:12.345Z",
    "Source: http://127.0.0.1:8765/?q=diffusion&venue=NeurIPS&year=2026",
    "Index: a54803bba32eff0c5230cb953b3340271b71ea9a (updated 2026-12-06)",
    "Papers: 1016",
    "-->",
    "",
  ].join("\n"));
  assert.ok(!header.includes("## "), "header must not contain a markdown heading");
});

test("csv and json have no comment syntax, so no header", () => {
  assert.equal(provenanceHeader("csv", META), "");
  assert.equal(provenanceHeader("json", META), "");
  assert.equal(provenanceHeader("txt", META), "");
});

test("missing revision and updated date omit the Index line", () => {
  const header = provenanceHeader("bib", { ...META, indexRevision: null, indexUpdated: null });
  assert.ok(!header.includes("Index:"), header);
  assert.ok(header.includes("% Papers: 1016\n"), header);
  assert.ok(!header.includes("undefined"), header);
});

test("missing updated date keeps the bare revision", () => {
  const header = provenanceHeader("bib", { ...META, indexUpdated: null });
  assert.ok(header.includes("% Index: a54803bba32eff0c5230cb953b3340271b71ea9a\n"), header);
});

test("missing query URL and count omit those lines, never undefined", () => {
  const header = provenanceHeader("ris", { exportedAt: META.exportedAt });
  assert.equal(header, [
    "# Exported from AI Conference Papers",
    "# Exported at: 2026-12-08T03:59:12.345Z",
    "",
  ].join("\n"));
  assert.ok(!header.includes("undefined"));
});

test("empty meta returns no header at all", () => {
  assert.equal(provenanceHeader("bib", {}), "");
  assert.equal(provenanceHeader("bib"), "");
});

test("count zero is still printed (an empty export is a fact, not a gap)", () => {
  assert.ok(provenanceHeader("bib", { ...META, count: 0 }).includes("% Papers: 0\n"));
});

test("non-integer count is omitted, never printed raw", () => {
  const header = provenanceHeader("bib", { ...META, count: "1016" });
  assert.ok(!header.includes("Papers:"), header);
});

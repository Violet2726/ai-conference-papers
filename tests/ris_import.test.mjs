// Tests for RIS actual import capability (paper-format.js): the exported
// .ris file must be importable into a reference manager, not just
// well-formed by our own lights. Two checks are ports of Zotero's public
// RIS translator (github.com/zotero/translators RIS.js, lastUpdated
// 2026-01-05):
// - detectImport (lines 83-113): returns true only if a TY line appears
//   before the 5th non-empty non-TY line (i++ > 3). A file it rejects is
//   never offered as RIS on import, however valid its records are.
// - the RISReader tag grammar (line 1364): /^([A-Z][A-Z0-9]) {1,2}-(?: (.*))?$/;
//   non-matching lines outside a tag-value pair are dropped, ER ends an
//   entry, a TY with a non-empty entry starts a new one.
// Run: node tests/ris_import.test.mjs (from the repo root)
import { strict as assert } from "node:assert";
import { test } from "node:test";
import { provenanceHeader, ris } from "../src/paper-format.js";

const META = {
  exportedAt: "2026-12-08T03:59:12.345Z",
  queryUrl: "http://127.0.0.1:8765/?q=diffusion&venue=NeurIPS&year=2026",
  indexRevision: "a54803bba32eff0c5230cb953b3340271b71ea9a",
  indexUpdated: "2026-12-06",
  count: 1016,
};

const PAPER = {
  id: "neurips-2026-EmsqCfKK01",
  venue: "NeurIPS",
  year: 2026,
  title: "$\\alpha$Depth: Learning with $\\ell_2$ Loss",
  authors: ["Alice Zhang", "Bob Li"],
  abstract: "We study $\\alpha$-divergence and \\texttt{FEROM} baselines.",
  url: "https://openreview.net/forum?id=EmsqCfKK01",
  pdf_url: "https://openreview.net/pdf?id=EmsqCfKK01",
  doi: "10.1234/example",
};

function zoteroDetectImport(text) {
  let i = 0;
  for (const raw of text.split("\n")) {
    const line = raw.replace(/^\s+/, "");
    if (line !== "") {
      if (/^TY {1,2}- /.test(line)) return true;
      else if (i++ > 3) return false;
    }
  }
  return false;
}

const TAG = /^([A-Z][A-Z0-9]) {1,2}-(?: (.*))?$/;

function zoteroReadEntries(text) {
  const entries = [];
  let entry = [];
  let pending = null;
  const lines = text.split("\n");
  let pos = 0;
  const nextTagValue = () => {
    while (pos < lines.length) {
      const m = TAG.exec(lines[pos++]);
      if (m) return [m[1], m[2] ?? ""];
    }
    return null;
  };
  for (;;) {
    const tagValue = pending ?? nextTagValue();
    pending = null;
    if (!tagValue) break;
    const [tag, value] = tagValue;
    if (tag === "TY" && entry.length) {
      pending = tagValue;
      entries.push(entry);
      entry = [];
      continue;
    }
    if (tag === "ER") {
      if (!entry.length) continue;
      entries.push(entry);
      entry = [];
      continue;
    }
    entry.push([tag, value]);
  }
  if (entry.length) entries.push(entry);
  return entries;
}

test("Zotero detects the exported file as RIS", () => {
  const file = provenanceHeader("ris", META) + ris(PAPER);
  assert.ok(zoteroDetectImport(file), file.split("\n").slice(0, 6).join("\n"));
});

test("the old five-line header fails Zotero detection (negative control)", () => {
  const oldHeader = [
    "# Exported from AI Conference Papers",
    "# Exported at: 2026-12-08T03:59:12.345Z",
    "# Source: http://127.0.0.1:8765/?q=diffusion",
    "# Index: a54803bba32eff0c5230cb953b3340271b71ea9a (updated 2026-12-06)",
    "# Papers: 1016",
    "",
  ].join("\n");
  assert.equal(zoteroDetectImport(oldHeader + ris(PAPER)), false);
});

test("RIS header still carries all five facts in at most three lines", () => {
  const header = provenanceHeader("ris", META);
  assert.equal(header, [
    "# Exported from AI Conference Papers",
    "# Exported at: 2026-12-08T03:59:12.345Z · Source: http://127.0.0.1:8765/?q=diffusion&venue=NeurIPS&year=2026",
    "# Index: a54803bba32eff0c5230cb953b3340271b71ea9a (updated 2026-12-06) · Papers: 1016",
    "",
  ].join("\n"));
  assert.ok(header.split("\n").filter(Boolean).length <= 3);
});

test("partial meta keeps the header within the detection budget", () => {
  assert.ok(zoteroDetectImport(provenanceHeader("ris", { exportedAt: META.exportedAt }) + ris(PAPER)));
  assert.ok(zoteroDetectImport(provenanceHeader("ris", { ...META, count: 0 }) + ris(PAPER)));
});

test("ris() cleans LaTeX from titles and abstracts", () => {
  const out = ris(PAPER);
  const ti = out.split("\n").find((line) => line.startsWith("TI  - "));
  assert.equal(ti, "TI  - αDepth: Learning with ℓ₂ Loss");
  assert.ok(!out.includes("$") && !out.includes("\\"), out);
  const ab = out.split("\n").find((line) => line.startsWith("AB  - "));
  assert.equal(ab, "AB  - We study α-divergence and FEROM baselines.");
});

test("ris() keeps plain titles byte-identical", () => {
  const out = ris({ ...PAPER, title: "FEROM: Frontier Endogenous Reveal-Order Policy", abstract: "" });
  assert.ok(out.includes("TI  - FEROM: Frontier Endogenous Reveal-Order Policy\n"));
  assert.ok(!out.split("\n").some((line) => line.startsWith("AB  - ")));
});

test("ris() carries DOI, URL, PDF link and stable ID", () => {
  const out = ris(PAPER);
  assert.ok(out.includes("PY  - 2026\n"));
  assert.ok(out.includes("T2  - Advances in Neural Information Processing Systems (NeurIPS)\n"));
  assert.ok(out.includes("DO  - 10.1234/example\n"));
  assert.ok(out.includes("UR  - https://openreview.net/forum?id=EmsqCfKK01\n"));
  assert.ok(out.includes("L1  - https://openreview.net/pdf?id=EmsqCfKK01\n"));
  assert.ok(out.includes("ID  - neurips-2026-EmsqCfKK01\n"));
  assert.ok(out.endsWith("ER  - "));
  assert.ok(!out.includes("undefined"));
});

test("ris() omits L1 without a PDF URL and AB without an abstract", () => {
  const out = ris({ ...PAPER, pdf_url: null, abstract: null });
  assert.ok(!out.split("\n").some((line) => line.startsWith("L1  - ")));
  assert.ok(!out.split("\n").some((line) => line.startsWith("AB  - ")));
});

test("a full file round-trips through the Zotero reader grammar", () => {
  const file = provenanceHeader("ris", META) + [PAPER, { ...PAPER, id: "neurips-2026-second" }].map(ris).join("\n");
  const entries = zoteroReadEntries(file);
  assert.equal(entries.length, 2);
  const tags = (entry) => Object.fromEntries(
    entry.map(([tag, value]) => [tag, value]),
  );
  assert.equal(tags(entries[0]).TI, "αDepth: Learning with ℓ₂ Loss");
  assert.equal(tags(entries[0]).AB, "We study α-divergence and FEROM baselines.");
  assert.equal(tags(entries[0]).L1, "https://openreview.net/pdf?id=EmsqCfKK01");
  assert.equal(tags(entries[1]).ID, "neurips-2026-second");
  assert.equal(entries.flat().filter(([tag]) => tag === "AU").length, 4);
});

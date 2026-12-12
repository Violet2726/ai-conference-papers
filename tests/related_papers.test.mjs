// Regression tests for reader related papers (corpus.js relatedPapers).
// Run: node tests/related_papers.test.mjs
// The old lists were the first five papers in corpus order sharing a
// venue/track or topic — labelled related, actually arbitrary, and
// duplicated across groups. Related is now one list ranked by rarity-
// weighted shared title stems plus shared authorship, with abstract
// overlap re-ordering the shortlist. Same venue/topic alone, or one
// common shared word, never qualifies.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import {
  SEARCH_FIELDS, relatedPapers, searchTokens, stemSearchWord,
} from "../src/corpus.js";

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

function record(paper) {
  const values = { title: paper.title, abstract: paper.abstract || "", topic: paper.topic || "" };
  const fields = SEARCH_FIELDS.map((field) => searchTokens(values[field]).map((t) => t.text));
  return { paper, fields, stems: fields.map((f) => new Set(f.map(stemSearchWord))) };
}
const base = { venue: "NeurIPS", year: 2026, track: "Main", topic: "Deep Learning", authors: [], abstract: "" };
const paper = {
  ...base, id: "self", authors: ["Zian Su"],
  title: "FEROM: Marginal Policy Optimization for Masked Diffusion Learning",
  abstract: "masked diffusion language models unmasking reveal order endogenous rollout",
};
const candidates = [
  { ...base, id: "masked", title: "Masked Diffusion Language Models" },
  { ...base, id: "policy", title: "Diffusion Policy Optimization at Scale" },
  { ...base, id: "author", title: "Quantum Error Correction", authors: ["Zian Su"] },
  { ...base, id: "venue-topic", title: "Stereo Depth Estimation" },
  { ...base, id: "common", title: "Learning Representations" },
  { ...base, id: "acronym", title: "FEROM Revisited" },
  { ...base, id: "abstract-far", title: "Masked Diffusion Models Alpha", abstract: "quantum circuits noise" },
  { ...base, id: "abstract-near", title: "Masked Diffusion Models Beta", abstract: "masked diffusion language models unmasking reveal order" },
  { ...paper }, // self, must be excluded
];
// Filler makes "learning" common and the acronym rare, as in the real corpus.
for (let i = 0; i < 600; i++) {
  candidates.push({ ...base, id: `filler-${i}`, title: `Learning Filler Paper ${i}`, topic: "Other" });
}
const related = relatedPapers(paper, candidates.map(record));
const ids = related.map((item) => item.id);
check("self excluded", !ids.includes("self"), ids.join(","));
check("same venue/topic alone does not qualify", !ids.includes("venue-topic"), ids.join(","));
check("one common shared word does not qualify", !ids.includes("common"), ids.join(","));
check("no filler qualifies", !ids.some((id) => id.startsWith("filler-")), ids.join(","));
check("shared rare acronym qualifies", ids.includes("acronym"), ids.join(","));
check("same-author paper qualifies and is flagged",
  related.find((item) => item.id === "author")?.sameAuthor === true, ids.join(","));
check("title-similar papers rank above same-author-only",
  ids.indexOf("masked") < ids.indexOf("author"), ids.join(","));
check("abstract overlap re-orders the shortlist",
  ids.indexOf("abstract-near") < ids.indexOf("abstract-far"), ids.join(","));
check("limit respected", relatedPapers(paper, candidates.map(record), 3).length === 3);
check("empty corpus yields no related", relatedPapers(paper, []).length === 0);

// Wiring: one ranked list in the reader, no corpus-order groups left.
const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const view = readFileSync(join(root, "src", "app", "paper-view.js"), "utf8");
const corpus = readFileSync(join(root, "src", "corpus.js"), "utf8");
check("reader renders one related list", view.includes("related-list"));
check("corpus-order groups are gone",
  !view.includes("同会议与轨道") && !corpus.includes("venueTrack"));
check("detail uses the ranked helper", corpus.includes("relatedPapers(paper, papers.values())"));

if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
console.log("all related-papers checks passed");

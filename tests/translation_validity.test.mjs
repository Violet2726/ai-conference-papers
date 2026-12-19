// Regression tests for summary-translation validity (src/app/summary-cache.js,
// src/app/paper-view.js, src/app/search.js, src/app/reading-list.js).
// Contract: title and abstract translations verify independently against
// the paper as loaded now. A one-field upstream correction keeps the
// other field's translation; a fully stale entry is pruned so it stops
// counting as 已译, labelling continuity surfaces, and occupying the
// 500-paper bound; the reader names the stale field instead of silently
// reverting; pre-split cache entries verify whole and upgrade in place.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const translation = readFileSync(join(root, "src", "app", "summary-cache.js"), "utf8");
const paperView = readFileSync(join(root, "src", "app", "paper-view.js"), "utf8");
const search = readFileSync(join(root, "src", "app", "search.js"), "utf8");
const readingList = readFileSync(join(root, "src", "app", "reading-list.js"), "utf8");

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

check("title and abstract carry separate fingerprints",
  translation.includes('digest(JSON.stringify([paper.id, "title", paper.title || ""]))') &&
  translation.includes('digest(JSON.stringify([paper.id, "abstract", paper.abstract || ""]))'));
check("saved entries record both digests and the source title",
  translation.includes("title_digest: fingerprints.title") &&
  translation.includes("abstract_digest: fingerprints.abstract") &&
  translation.includes("source_title: paper.title"));
check("validity is judged per field, legacy entries whole",
  translation.includes("entry.title_digest === fingerprints.title") &&
  translation.includes("entry.abstract_digest === fingerprints.abstract") &&
  translation.includes("entry.source_digest === fingerprints.legacy"));
check("partial validity blanks only the stale field",
  translation.includes('title: valid.title ? entry.title : ""') &&
  translation.includes('abstract: valid.abstract ? entry.abstract : ""'));
check("fully stale entries prune under the cache lock",
  translation.includes("mutateSummaryCache") &&
  translation.includes('stale: "both"'));
check("verified legacy entries upgrade in place",
  translation.includes("delete upgraded.source_digest"));
check("sync snapshot carries the source title for label checks",
  translation.includes("sourceTitle:"));
check("continue and history labels refuse a corrected source title",
  (search.match(/entry\.sourceTitle === title/g) || []).length === 1 &&
  search.includes("entry.sourceTitle === item.title") &&
  !search.includes("entry.sourceTitle === null"));
check("reading-list 已译 count uses the same source-title validity",
  readingList.includes("entry.sourceTitle === paper.title") &&
  !readingList.includes("entry.sourceTitle === null"));
check("unverified legacy translations are withheld from display snapshots",
  translation.includes('typeof item.source_title === "string"') &&
  translation.includes('typeof entry.source_title === "string"'));
check("reader names the stale field instead of silently reverting",
  paperView.includes("旧译文已失效") &&
  paperView.includes("原文摘要已更新") &&
  paperView.includes("原文标题已更新"));
check("reader shows a valid Chinese title without a valid abstract",
  paperView.indexOf("title.hidden = !translation?.title") <
  paperView.indexOf('if (!translation?.abstract)'));

assert.equal(failed, 0, `${failed} checks failed`);
console.log("translation validity ok");

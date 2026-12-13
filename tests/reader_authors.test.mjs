// Regression tests for reader/comparison author collapse
// (src/app/paper-view.js, src/app/comparison.js). Run:
// node tests/reader_authors.test.mjs (from the repo root; no browser)
// Contract: a consortium paper (337 authors in the corpus) must not
// bury the reader abstract under screens of names. The reader collapses
// past 12 authors behind an aria-expanded toggle that reveals every
// author as a find-author button; cards keep the plain tail; the
// comparison author cell truncates for display while exports and
// same-field detection keep the complete list.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const paperView = readFileSync(join(root, "src", "app", "paper-view.js"), "utf8");
const comparison = readFileSync(join(root, "src", "app", "comparison.js"), "utf8");

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

check("reader author limit is 12 and expandable",
  paperView.includes("const READER_AUTHOR_LIMIT = 12") &&
  paperView.includes("authorLine(paper, READER_AUTHOR_LIMIT, true)"));
check("no unbounded reader author line remains",
  !paperView.includes("authorLine(paper, Infinity)"));
check("toggle carries aria-expanded and both labels",
  paperView.includes('toggle.setAttribute("aria-expanded", String(expanded))') &&
  paperView.includes("等 ${total} 位作者 · 显示全部") &&
  paperView.includes('"收起作者"'));
check("expanded state survives re-render via readerUiState",
  paperView.includes("authorsExpanded: expanded") &&
  paperView.includes("readerUiState.get(paper.id)?.authorsExpanded"));
check("card author line keeps the plain tail",
  paperView.includes("authorLine(paper, 5)") &&
  paperView.includes("if (!expandable) { line.append(` 等 ${total} 位作者`); return; }"));
check("comparison display truncates authors past 12",
  comparison.includes("values(paper, field, 12)") &&
  comparison.includes("paper.authors.slice(0, limit)"));
check("comparison exports keep complete values",
  /rows\.push\(\[label, \.\.\.papers\.map\(\(paper\) => displayCategoryValue\(values\(paper, field\)\)\)\]\)/.test(comparison) &&
  comparison.includes("rows.push([label, ...papers.map((paper) => values(paper, field))])"));
check("same-field detection compares complete values",
  comparison.includes("new Set(papers.map((paper) => values(paper, field)))"));

if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
console.log("all reader author checks passed");

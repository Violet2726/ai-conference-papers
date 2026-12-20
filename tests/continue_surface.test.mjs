// Regression tests for the continue surface wiring.
// Run: node tests/continue_surface.test.mjs (from the repo root; no browser)
// Contract: a bare return visit leads with local continuity (recently
// viewed, unread reading-list papers, saved and recent searches); any
// query or filter hides it; first visit without continuity is unchanged.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (...parts) => readFileSync(join(root, ...parts), "utf8");
const html = read("index.html");
const search = read("src/app/search.js");
const app = read("src/app.js");
const readingList = read("src/app/reading-list.js");
const css = read("src/style.css");

let failed = 0;
function check(name, ok) {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}`); }
}

check("section exists hidden before the start panel",
  html.indexOf('id="continue"') > -1 &&
  html.indexOf('id="continue"') < html.indexOf('id="start-panel"') &&
  /id="continue"[^>]*hidden/.test(html));
check("pristine gate covers query, filters and page",
  search.includes("!state.q && state.page === 1") &&
  search.includes("filterKeys.every((key) => ![state[key]].flat().filter(Boolean).length)"));
for (const heading of ["最近查看", "阅读清单未读", "已保存的搜索", "最近搜索"]) {
  check(`group renders: ${heading}`, search.includes(`group("${heading}"`));
}
check("unread group reads the library and read state",
  search.includes("getLibrary?.()?.papers()") && search.includes("!isRead(paper.id)"));
check("recent searches dedupe against saved",
  search.includes("savedKeys.has(JSON.stringify(entry))"));
check("render hooks: applied search, viewed, list change, storage",
  // The surface follows the applied state in requestSearch, so it does
  // not sit above a filtered stream while shards load; renderResults
  // no longer re-renders it when results land.
  /renderFilterTokens\(\);\n(?:.*\n)*?  renderContinue\(\);/.test(search) &&
  !search.includes("function renderResults(per) {\n  renderContinue();") &&
  search.includes('document.addEventListener("acp:reading-list-changed", renderContinue)') &&
  readingList.includes('new CustomEvent("acp:reading-list-changed")'));
check("app passes the library lazily", app.includes("getLibrary: () => library"));
check("wide layout spans both columns", css.includes("#continue, #query-workspace { grid-column: 1 / -1; }"));

assert.equal(failed, 0, `${failed} continue-surface checks failed`);
console.log("continue surface wiring ok");

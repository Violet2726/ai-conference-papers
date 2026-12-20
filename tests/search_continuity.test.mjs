// Regression tests for saved-search / search-history continuity.
// Run: node tests/search_continuity.test.mjs (from the repo root; no browser)
// Contract, from a real-data walkthrough (save -> refine -> restore ->
// refresh -> cross-view -> delete -> 390px -> 320px/200%):
//  - a typed-preview search and post-submit refinements enter recent
//    searches when the researcher leaves or uses the shown search,
//    not only on Enter;
//  - a search already saved is not duplicated into recent;
//  - programmatic refocus (restore, clear, Esc out of the dropdown)
//    does not reopen the history dropdown over the results;
//  - the continue surface follows the applied state, not landed results;
//  - undoing a saved-search deletion focuses the visible surface.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const search = readFileSync(join(root, "src/app/search.js"), "utf8");

let failed = 0;
function check(name, ok) {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}`); }
}

check("shown search snapshot tracked when results apply",
  search.includes("shownSearch = capture.filters.q.trim()") &&
  search.includes("? snapshot() : null;"));
check("recent recording skips searches already saved",
  search.includes("function recordShownSearch(sync = false)") &&
  search.includes("savedSearches().some((item) => JSON.stringify(item.state) === JSON.stringify(entry))"));
check("leaving the search view records the shown search",
  search.includes('document.addEventListener("acp:view-changed"') &&
  search.includes('if (event.detail?.view !== "search") recordShownSearch();'));
check("hiding or unloading records the shown search synchronously",
  // A locked write queued at unload is lost; pagehide/visibility use
  // the store's sync read-modify-write instead.
  search.includes('if (document.visibilityState === "hidden") recordShownSearch(true);') &&
  search.includes('window.addEventListener("pagehide", () => recordShownSearch(true));') &&
  search.includes("const write = sync ? updateArraySync : updateArray;"));
check("opening a paper records the shown search",
  /function recordViewed\(paper\) \{\n  if \(!paper\?\.id[^}]*\n  recordShownSearch\(\);/.test(search));
check("restoring another search records the shown search first",
  /function applySnapshot\(item\) \{\n  recordShownSearch\(\);/.test(search));
check("submitting a different query records the shown search first",
  search.includes("if (shownSearch && shownSearch.q !== value) recordShownSearch();"));
check("typing an unrelated query records the shown search, editing it does not",
  search.includes("!next.startsWith(shownSearch.q) && !shownSearch.q.startsWith(next)"));
check("addRecent records a given snapshot, defaulting to current",
  search.includes("function addRecent(entry = snapshot(), sync = false)"));
check("programmatic refocus suppresses one history auto-open",
  search.includes("let suppressHistoryFocus = false;") &&
  search.includes("if (suppressHistoryFocus) { suppressHistoryFocus = false; return; }") &&
  search.includes("suppressHistoryFocus = false; });"));
check("restore, clear and Esc refocus go through the suppressing focus",
  search.includes('if (!$("#scope-dialog").open) focusQueryField();') &&
  search.includes('submitQuery(""); focusQueryField();') &&
  search.includes("if (restoreFocus && historyOrigin === queryField) focusQueryField();"));
check("continue surface updates when a search is applied",
  /renderFilterTokens\(\);\n(?:.*\n)*?  renderContinue\(\);\n  \/\/ The rail's current mark/.test(search) &&
  !/function renderResults\(per\) \{\n  renderContinue\(\);/.test(search));
check("undo focuses the open dropdown or a visible rail row",
  search.includes('$$(".history-item", dropdown)[index] || $("#search-history")') &&
  search.includes("railItem?.checkVisibility() ? railItem : queryField"));

assert.equal(failed, 0, `${failed} search-continuity checks failed`);
console.log("search continuity ok");

// Regression tests for saved-search management at scale.
// Run: node tests/saved_searches.test.mjs (from the repo root; no browser)
// Contract: the rail list is bounded and scrolls internally, rows that
// would collide get scope/sort in their visible label, and deleting a
// saved search (rail or history) offers undo restoring its position.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (...parts) => readFileSync(join(root, ...parts), "utf8");
const search = read("src/app/search.js");
const ui = read("src/app/ui.js");
const css = read("src/style.css");
const catalogView = read("src/app/catalog-view.js");

let failed = 0;
function check(name, ok) {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}`); }
}

check("rail list bounded with internal scroll",
  /#rail-saved-list \{[^}]*max-height:[^}]*overflow-y: auto/.test(css));
check("description splits short and extra parts",
  search.includes("function describeSearchParts(item)") &&
  search.includes("return [...short, ...extra].join"));
check("colliding short labels extend with scope and sort",
  search.includes("visibleCounts.get(visible) > 1 && extended ? extended : visible"));
check("collision extension uses the stored full description",
  search.includes("extended: item.name || [...short, ...extra].join"));
check("both delete paths share the undoable delete by identity",
  search.includes("async function deleteSavedSearch(removed, index, after)") &&
  search.includes("deleteSavedSearch(item, index,") &&
  search.includes("(item, index, after) => deleteSavedSearch(item, index, after)"));
check("undo restores at the original position",
  search.includes("current.splice(Math.min(index, current.length), 0, removed)"));
check("toast action is interactive and longer-lived",
  ui.includes('" has-action"') && ui.includes("action ? 10000 : 3800") &&
  css.includes(".toast.has-action { pointer-events: auto;"));
check("current collection row brought into the bounded list",
  search.includes("lastCurrentSavedIndex") && search.includes("list.scrollTop = bottom - list.clientHeight"));
check("matrix loaded class matches the CSS hook",
  catalogView.includes('classList.toggle("is-loaded", isLoaded)') &&
  !catalogView.includes("is-catalog.loaded") &&
  css.includes(".matrix-cell.is-loaded .icon"));

assert.equal(failed, 0, `${failed} saved-search checks failed`);
console.log("saved search management ok");

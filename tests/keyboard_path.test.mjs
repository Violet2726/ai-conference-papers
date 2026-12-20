// Regression tests for the search-to-results keyboard path.
// Run: node tests/keyboard_path.test.mjs  (from the repo root; no framework, no browser)
// Contract: measured on real data, Tab from the search field to the first
// result card cost 35 stops (rail + filter column), ArrowDown in the field
// only reopened search history, Esc in the field used the type=search
// native clear (query discarded, whole range re-searched), and the compare
// tray's open button sat 37+ Tab stops from the card being judged.
// Now: Down in the field enters the results when the suggestion dropdown
// is closed (the dropdown keeps Down while open), Esc leaves the field
// without clearing (clearing is the explicit clear button), and C on a
// card opens the comparison with focus returning to that card.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const appJs = readFileSync(join(root, "src", "app.js"), "utf8");
const searchJs = readFileSync(join(root, "src", "app", "search.js"), "utf8");
const comparisonJs = readFileSync(join(root, "src", "app", "comparison.js"), "utf8");
const html = readFileSync(join(root, "index.html"), "utf8");

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

// The help text states the contract.
check("help promises Down enters results from the search field",
  html.includes("焦点位于搜索框且有结果时进入结果列表"));
check("help promises Esc in the search field does not clear",
  html.includes("搜索框中先退出输入框，不清空关键词"));
check("help promises C opens the comparison from a card",
  html.includes("已选至少两篇时打开比较，关闭后回到该卡片"));

// Isolate historyKeys, the top-search-wrap key handler.
const start = searchJs.indexOf("function historyKeys(event)");
const end = searchJs.indexOf('$(".top-search-wrap").addEventListener("keydown", historyKeys);', start);
check("historyKeys exists", start !== -1 && end > start);
const block = start === -1 ? "" : searchJs.slice(start, end);

check("Esc with the dropdown open closes only the dropdown",
  block.includes("if (!dropdown.hidden)") && block.includes("closeHistory(event.target !== queryField)"), block);
check("Esc in the field blurs instead of clearing, and stops there",
  block.includes("event.target === queryField") &&
  block.includes("queryField.blur()") &&
  block.includes("event.stopPropagation()") &&
  !block.includes('queryField.value = ""'), block);
check("modified arrows keep native behaviour (Shift+Down selects)",
  block.includes("const unmodified = !event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey;"), block);
check("Down with results focuses a result card, resuming the keyboard index",
  block.includes('$$("#results .paper-title a")') &&
  block.includes("Math.max(0, Math.min(links.length - 1, keyboardIndex))") &&
  block.includes("links[at].focus({ preventScroll: true })"), block);
check("Down only enters results from the search field in the search view",
  block.includes('event.key !== "ArrowDown" || event.target !== queryField') &&
  block.includes('getView() === "search"'), block);
check("with no results Down still opens the history dropdown",
  block.indexOf("renderHistory(queryField)") > block.indexOf("links.length"), block);

// C on a card opens the comparison through the same path as the tray
// button, with the card as the focus-return origin.
const cStart = appJs.indexOf('} else if (key === "c") {');
const cEnd = appJs.indexOf('} else if (key === "e") {', cStart);
check("card C key exists in the triage cluster", cStart !== -1 && cEnd > cStart);
const cBlock = cStart === -1 ? "" : appJs.slice(cStart, cEnd);
check("C opens via comparison.open with the card control as origin",
  cBlock.includes("comparison.open(target)"), cBlock);
check("C with too few picked explains instead of staying dead",
  cBlock.includes("announce(") && cBlock.includes("comparison.size() === 1"), cBlock);
check("comparison exposes one open path shared by tray button and C key",
  comparisonJs.includes("function open(origin)") &&
  comparisonJs.includes('$("#compare-open-btn").onclick = (event) => { open(event.currentTarget); };') &&
  /return Object\.freeze\(\{[\s\S]*?\n    open,/.test(comparisonJs), comparisonJs.slice(comparisonJs.indexOf("function open(origin)")));
check("comparison open refuses fewer than two papers",
  comparisonJs.includes("if (selected.size < 2) return false;"));

if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
console.log("keyboard_path: all checks passed");

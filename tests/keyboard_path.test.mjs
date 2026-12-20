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
// Cold-search addendum (2026-12-20 walk): Down pressed while the first
// shard was still loading opened history instead, and the dropdown then
// covered the arriving results with focus trapped in it. Down during an
// in-flight search/load now records the intent to enter the results and
// renderResults honours it if focus is still in the field.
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
  html.includes("焦点位于搜索框时进入结果列表") &&
  html.includes("结果还在加载时，加载完成后自动进入第一篇"));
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
check("Down during an in-flight search/load records intent instead of opening history",
  block.includes("catalog.batch || requestingPage || pendingPage") &&
  block.includes("enterResultsWhenReady = true") &&
  block.indexOf("enterResultsWhenReady = true") < block.indexOf("renderHistory(queryField)"), block);
check("renderResults honours the intent only while focus stays in the field",
  searchJs.includes("enterResultsWhenReady && getView() === \"search\"") &&
  searchJs.includes("document.activeElement === queryField") &&
  searchJs.includes("if (total || !catalog.batch) enterResultsWhenReady = false;"));
check("typing or leaving the field drops the pending intent",
  searchJs.includes("queryField.addEventListener(\"blur\", () => { enterResultsWhenReady = false; suppressHistoryFocus = false; });") &&
  /addEventListener\("input", \(event\) => \{\s*enterResultsWhenReady = false;/.test(searchJs));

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

// Shift keeps its native meanings on a card (selection extension,
// Shift+Space page-up) instead of firing the lowercased triage keys;
// Ctrl/Cmd+Shift+K likewise stays the browser's, not search focus.
const shiftGuard = appJs.indexOf("if (event.shiftKey) return;");
const cardCluster = appJs.indexOf('const row = target.closest("#results .card, #reading-list .card");');
check("card keys yield to Shift before the card cluster",
  shiftGuard !== -1 && cardCluster !== -1 && shiftGuard < cardCluster);
check("search shortcut requires unshifted Ctrl/Cmd+K",
  appJs.includes('const searchShortcut = key === "k" && (event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey;'));

// Compare add/remove announces like save does (2026-12-21 keyboard/AT
// audit: X on a card changed state silently — focus stays on the title
// link, so aria-pressed on the unfocused button and the visual tray
// count never reached a screen reader; a stale save toast masked it).
const tStart = comparisonJs.indexOf("function toggle(paper)");
const tEnd = comparisonJs.indexOf("renderTray();", tStart);
check("compare toggle exists", tStart !== -1 && tEnd > tStart);
const tBlock = tStart === -1 ? "" : comparisonJs.slice(tStart, tEnd + 200);
check("compare toggle announces add/remove with the selected count",
  tBlock.includes('announce(`${added ? "已加入比较" : "已移出比较"}（已选 ${selected.size}/${COMPARE_LIMIT} 篇）`)'),
  tBlock);

// Repeated card/compare controls carry the paper in their accessible
// name, like 收藏/加入比较/移出比较 already did; a button list otherwise
// shows twenty identical 展开摘要/复制 BibTeX entries.
const paperViewJs = readFileSync(join(root, "src", "app", "paper-view.js"), "utf8");
for (const [label, source, needle] of [
  ["card abstract toggle", paperViewJs, 'aria-label="${opened ? "收起摘要" : "展开摘要"}：${esc(cleanLatex(paper.title))}"'],
  ["card more-actions summary", paperViewJs, 'aria-label="更多论文操作：${esc(cleanLatex(paper.title))}"'],
  ["card copy BibTeX", paperViewJs, 'aria-label="复制 BibTeX：${esc(cleanLatex(paper.title))}"'],
  ["card copy RIS", paperViewJs, 'aria-label="复制 RIS：${esc(cleanLatex(paper.title))}"'],
  ["compare abstract toggles", comparisonJs, 'aria-label="${opened ? "收起摘要全文" : "展开摘要全文"}：${esc(cleanLatex(paper.title))}"'],
]) check(`${label} name carries the paper title`, source.includes(needle));
check("both compare layouts name their abstract toggle",
  comparisonJs.split('展开摘要全文"}：${esc(cleanLatex(paper.title))}').length === 3);
check("abstract toggle repaints keep the label state word in sync",
  paperViewJs.includes('button.setAttribute("aria-label", (nowOpen ? "收起摘要：" : "展开摘要：") + cleanLatex(paper.title))') &&
  comparisonJs.includes('toggle.setAttribute("aria-label", (nowOpen ? "收起摘要全文：" : "展开摘要全文：") + cleanLatex(paper.title))'));

if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
console.log("keyboard_path: all checks passed");

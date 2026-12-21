// Regression tests for the results-header layout reserve (§3.4 CLS).
// Run: node tests/result_header_layout.test.mjs  (from the repo root; no framework, no browser)
// First-visit searches used to shift the first result card down 108px when
// results replaced the skeleton: the freshness line appeared and wrapped
// .result-controls onto a second row (+48px), and #pager-top appeared for
// multi-page results (+60px). Two reserves pin the header geometry before
// the skeleton shows, so the skeleton rows and the first card start at the
// same offset:
//   (1) showSearchPending renders the freshness line when the search starts
//       (it is index metadata, known once the manifest loads), and
//   (2) .result-navigation reserves exactly one pager row via --pager-row.
//   (3) #search-all-loaded lives in .result-navigation, not in the
//       summary, so clearing the scope cannot change the summary's
//       height: in the summary it made the scoped state two rows and the
//       all-loaded state one row, moving the first card up 37px when the
//       scope was cleared. The navigation row already reserves one pager
//       row (60px), so the 37px button fits inside the reserved height
//       whether it is shown or hidden. The .scope-action class keeps the
//       button the scope button's height (visual consistency only now);
//       a class selector (not the id) keeps the coarse-pointer 44px rule
//       winning on touch, exactly like .result-scope; #retry-search keeps
//       its plain .text-btn height so the failure toolbar is untouched.
//       The count's 14.5rem floor keeps the summary exactly as wide in
//       the pending phase as in the result phase: the count text grows
//       from \"正在检索…\" (72.5px) to the longest stable result count
//       (\"已检索 1/42 届 · 97,155 篇结果\", 207.5px), which tipped the
//       flex wrap in the result phase only (Firefox 1280px: +37.1px).
//       Narrow widths override the floor (7.5rem from 24rem to 58rem, 0 below 24rem),
//       where the grid places every item explicitly.
// The failure and guard paths still hide the freshness line exactly as
// before — that behaviour is unchanged and is covered by the fixture, not
// asserted here. File paths come from ACP_CSS / ACP_SEARCH_JS / ACP_HTML
// when set, so sensitivity can be checked against mutated copies in /tmp
// without touching the real files.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const css = readFileSync(process.env.ACP_CSS || join(root, "src", "style.css"), "utf8");
const js = readFileSync(process.env.ACP_SEARCH_JS || join(root, "src", "app", "search.js"), "utf8");
const filtersJs = readFileSync(process.env.ACP_FILTERS_JS || join(root, "src", "app", "filters.js"), "utf8");
const html = readFileSync(process.env.ACP_HTML || join(root, "index.html"), "utf8");

let failed = 0;
let passed = 0;
function check(name, ok, detail = "") {
  if (ok) { passed++; console.log(`ok   ${name}`); }
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

// --- block extraction (brace matching, same shape as design_tokens) -------
function extractBlock(text, start) {
  const open = text.indexOf("{", start);
  let depth = 0;
  for (let i = open; i < text.length; i++) {
    if (text[i] === "{") depth++;
    else if (text[i] === "}") { depth--; if (!depth) return { body: text.slice(open + 1, i), end: i + 1 }; }
  }
  throw new Error("unbalanced braces");
}
const rootBlock = extractBlock(css, css.indexOf(":root {"));

// --- (2) the pager-row reserve --------------------------------------------
const pagerRow = /--pager-row\s*:\s*([^;]+);/.exec(rootBlock.body)?.[1].trim();
check("--pager-row token exists in :root", pagerRow !== undefined, `got ${pagerRow}`);
for (const part of ["max(var(--control-height)", "var(--sm) * var(--leading-body)", ".84rem", "2px", "var(--s2)", "var(--s3)"]) {
  check(`--pager-row formula contains ${part}`, pagerRow?.includes(part) ?? false, `got ${pagerRow}`);
}
const navRule = /\.result-navigation\s*{[^}]*}/.exec(css)?.[0];
check(".result-navigation reserves one pager row",
  navRule?.includes("min-height: var(--pager-row)") ?? false, `got ${navRule}`);
const coarseStart = css.indexOf("@media (pointer: coarse)");
const coarseBlock = coarseStart === -1 ? null : extractBlock(css, coarseStart);
check("coarse pointers reserve the touch-height row",
  coarseBlock?.body.includes("--pager-row") && coarseBlock.body.includes("var(--control-height-touch)") || false,
  "no --pager-row override with --control-height-touch in the coarse block");
const smallStart = css.indexOf("@container viewport (max-width: 36rem)");
const smallBlock = smallStart === -1 ? null : extractBlock(css, smallStart);
check("small screens reserve nothing (top pager never shows there)",
  /\.result-navigation\s*{\s*min-height:\s*0;?\s*}/.test(smallBlock?.body ?? ""),
  "no .result-navigation { min-height: 0 } in the 36rem block");

// --- (1) freshness renders when the search starts -------------------------
const pendingStart = js.indexOf("function showSearchPending");
const pendingBlock = pendingStart === -1 ? null : extractBlock(js, pendingStart);
check("showSearchPending renders the freshness line",
  pendingBlock?.body.includes("renderFreshness()") ?? false);
check("freshness renders before the 220ms skeleton timer",
  (pendingBlock?.body.indexOf("renderFreshness()") ?? -1) !== -1
  && pendingBlock.body.indexOf("renderFreshness()") < pendingBlock.body.indexOf("setTimeout"),
  "renderFreshness() must run synchronously, ahead of the skeleton timer");

// --- (3) the scoped state keeps the summary height: the scope action ----
// --- lives in the navigation row, sharing the scope button's height ------
const allLoadedBtn = /<button[^>]*id="search-all-loaded"[^>]*>/.exec(html)?.[0];
check("#search-all-loaded carries the shared-height class",
  allLoadedBtn?.includes("scope-action") ?? false, `got ${allLoadedBtn}`);
const scopeActionRule = /\.scope-action\s*{[^}]*}/.exec(css)?.[0];
check(".scope-action shares the scope button's height",
  scopeActionRule?.includes("min-height: 2rem") ?? false, `got ${scopeActionRule}`);
check("no id selector sets #search-all-loaded height (coarse 44px must win on touch)",
  !/#search-all-loaded\s*{[^}]*min-height/.test(css),
  "an id rule would beat the coarse-pointer override and leave the button at 37px on touch");
const retryBtn = /<button[^>]*id="retry-search"[^>]*>/.exec(html)?.[0];
check("#retry-search keeps its plain .text-btn height (failure toolbar untouched)",
  !(retryBtn?.includes("scope-action") ?? true), `got ${retryBtn}`);

// --- (4) narrow widths: explicit summary grid, no duplicate pending span --
// #result-pending duplicated #result-count ("正在检索…" twice, two live
// regions) and tipped the flex wrap at 768px; the span is removed, not
// hidden. The summary uses two columns from 24rem to 58rem, with count and
// compact scope on row 1 and freshness on row 2. Below 24rem it uses one
// column. The shorter visible scope label fits beside the count, while the
// explicit rows keep pending and result geometry stable.
check("no #result-pending element in the markup",
  !html.includes("result-pending"), "the duplicate status span is still in index.html");
check("no #result-pending reference in search.js",
  !js.includes("result-pending"), "search.js still touches the removed span");
check("the 220ms timer still reveals the skeleton (its remaining job)",
  (pendingBlock?.body.includes("#search-skeleton") ?? false)
  && !(pendingBlock?.body.includes("result-pending") ?? true),
  "the timer must only unhide #search-skeleton");
function mediaBlock(query) {
  const start = css.indexOf(query);
  return start === -1 ? null : extractBlock(css, start);
}
const wideBlock = mediaBlock("@container viewport (max-width: 58rem)");
const narrowSummary = /\.result-summary\s*{[^}]*}/.exec(wideBlock?.body ?? "")?.[0];
check("58rem: the summary is a two-column grid that does not shrink",
  (narrowSummary?.includes("grid-template-columns: minmax(0, 1fr) auto") ?? false)
  && (narrowSummary?.includes("flex-shrink: 0") ?? false), `got ${narrowSummary}`);
const wideCount = /#result-count\s*{[^}]*}/.exec(wideBlock?.body ?? "")?.[0];
check("58rem: the count has a text-scale-aware minimum width",
  wideCount?.includes("min-width: calc(7.5rem * var(--text-scale))") ?? false, `got ${wideCount}`);
check("58rem: the count sits in column 1, row 1",
  (wideCount?.includes("grid-column: 1") ?? false) && (wideCount?.includes("grid-row: 1") ?? false),
  `got ${wideCount}`);
const wideFresh = /#result-freshness\s*{[^}]*}/.exec(wideBlock?.body ?? "")?.[0];
check("58rem: freshness owns row 2 across both columns",
  (wideFresh?.includes("grid-column: 1 / -1") ?? false) && (wideFresh?.includes("grid-row: 2") ?? false),
  `got ${wideFresh}`);
const wideScope = /\.result-scope\s*{[^}]*}/.exec(wideBlock?.body ?? "")?.[0];
check("58rem: the scope button sits in column 2, row 1",
  (wideScope?.includes("grid-column: 2") ?? false) && (wideScope?.includes("grid-row: 1") ?? false),
  `got ${wideScope}`);
const wideExpansion = /#result-expansion\s*{[^}]*}/.exec(wideBlock?.body ?? "")?.[0];
check("58rem: query expansion owns full-width row 3",
  (wideExpansion?.includes("grid-column: 1 / -1") ?? false)
  && (wideExpansion?.includes("grid-row: 3") ?? false), `got ${wideExpansion}`);
const wideStale = /#result-stale\s*{[^}]*}/.exec(wideBlock?.body ?? "")?.[0];
const wideRetry = /#retry-search\s*{[^}]*}/.exec(wideBlock?.body ?? "")?.[0];
check("58rem: progress and retry follow the expansion row",
  (wideStale?.includes("grid-row: 4") ?? false)
  && (wideRetry?.includes("grid-row: 5") ?? false), `got ${wideStale}; ${wideRetry}`);
const smallSummary = /\.result-summary\s*{[^}]*}/.exec(smallBlock?.body ?? "")?.[0];
check("36rem: the summary is a single column (two columns would starve the count track below its text)",
  (smallSummary?.includes("grid-template-columns: minmax(0, 1fr)") ?? false)
  && !(smallSummary?.includes("auto") ?? true), `got ${smallSummary}`);
check("36rem: shrinking is restored for the single-column summary",
  smallSummary?.includes("flex-shrink: 1") ?? false, `got ${smallSummary}`);
const smallScope = /\.result-scope\s*{[^}]*}/.exec(smallBlock?.body ?? "")?.[0];
check("36rem: the scope button moves to row 3, first column, left-aligned",
  (smallScope?.includes("grid-column: 1") ?? false) && (smallScope?.includes("grid-row: 3") ?? false)
  && (smallScope?.includes("justify-self: start") ?? false), `got ${smallScope}`);
const smallExpansion = /#result-expansion\s*{[^}]*}/.exec(smallBlock?.body ?? "")?.[0];
check("36rem: expansion spans row 4 after scope",
  (smallExpansion?.includes("grid-column: 1") ?? false)
  && (smallExpansion?.includes("grid-row: 4") ?? false), `got ${smallExpansion}`);
const smallStale = /#result-stale\s*{[^}]*}/.exec(smallBlock?.body ?? "")?.[0];
const smallRetry = /#retry-search\s*{[^}]*}/.exec(smallBlock?.body ?? "")?.[0];
check("36rem: progress and retry follow the expansion row",
  (smallStale?.includes("grid-row: 5") ?? false)
  && (smallRetry?.includes("grid-row: 6") ?? false), `got ${smallStale}; ${smallRetry}`);
const compactBlock = mediaBlock("@container viewport (min-width: 24rem) and (max-width: 36rem)");
const compactSummary = /\.result-summary\s*{[^}]*}/.exec(compactBlock?.body ?? "")?.[0];
check("24–36rem: compact summary keeps a text-aware two-column grid",
  compactSummary?.includes("grid-template-columns: minmax(calc(7.5rem * var(--text-scale)), .7fr) minmax(0, 1fr)") ?? false,
  `got ${compactSummary}`);
const compactCount = /#result-count\s*{[^}]*}/.exec(compactBlock?.body ?? "")?.[0];
check("24–36rem: the count retains its scaled floor in column 1, row 1",
  (compactCount?.includes("min-width: calc(7.5rem * var(--text-scale))") ?? false)
  && (compactCount?.includes("grid-column: 1") ?? false)
  && (compactCount?.includes("grid-row: 1") ?? false), `got ${compactCount}`);
check("24–36rem: the count reserves two body lines for long results",
  compactCount?.includes("min-height: calc(2 * var(--base) * var(--leading-body))") ?? false,
  `got ${compactCount}`);
const compactFresh = /#result-freshness\s*{[^}]*}/.exec(compactBlock?.body ?? "")?.[0];
check("24–36rem: freshness owns row 2 across both columns",
  (compactFresh?.includes("grid-column: 1 / -1") ?? false)
  && (compactFresh?.includes("grid-row: 2") ?? false), `got ${compactFresh}`);
const compactScope = /\.result-scope\s*{[^}]*}/.exec(compactBlock?.body ?? "")?.[0];
check("24–36rem: the compact scope keeps icon and label inline in row 1, column 2",
  (compactScope?.includes("grid-column: 2") ?? false)
  && (compactScope?.includes("grid-row: 1") ?? false)
  && (compactScope?.includes("justify-self: end") ?? false)
  && (compactScope?.includes("flex-wrap: nowrap") ?? false), `got ${compactScope}`);
const compactExpansion = /#result-expansion\s*{[^}]*}/.exec(compactBlock?.body ?? "")?.[0];
check("24–36rem: expansion owns full-width row 3",
  (compactExpansion?.includes("grid-column: 1 / -1") ?? false)
  && (compactExpansion?.includes("grid-row: 3") ?? false), `got ${compactExpansion}`);
const compactStale = /#result-stale\s*{[^}]*}/.exec(compactBlock?.body ?? "")?.[0];
const compactRetry = /#retry-search\s*{[^}]*}/.exec(compactBlock?.body ?? "")?.[0];
check("24–36rem: progress and retry follow the expansion row",
  (compactStale?.includes("grid-row: 4") ?? false)
  && (compactRetry?.includes("grid-row: 5") ?? false), `got ${compactStale}; ${compactRetry}`);
const tinyStart = css.indexOf("@container viewport (max-width: 24rem)");
const tinyBlock = tinyStart === -1 ? null : extractBlock(css, tinyStart);
check("below 24rem: no redundant summary/scope overrides in the narrowest block",
  !(tinyBlock?.body.includes(".result-summary") ?? true)
  && !(tinyBlock?.body.includes(".result-scope") ?? true),
  "remove the redundant 24rem .result-summary / .result-scope rules");

// --- (5) desktop: count floor + the scope action in the navigation row ----
// The count floor is on the base rule (the first #result-count in the
// file); the 58rem/36rem blocks override it for the explicit grid.
const baseCount = /#result-count\s*{[^}]*}/.exec(css)?.[0];
check("desktop: the count reserves its result-phase width (14.5rem, text-scale-aware)",
  baseCount?.includes("min-width: calc(14.5rem * var(--text-scale))") ?? false, `got ${baseCount}`);
const summaryStart = html.indexOf('<div class="result-summary">');
const summaryHtml = html.slice(summaryStart, html.indexOf("</div>", summaryStart));
check("#search-all-loaded is not a child of .result-summary",
  !summaryHtml.includes("search-all-loaded"),
  "the button in the summary makes the scoped state two rows and the all-loaded state one");
check("#search-all-loaded sits in .result-navigation, before the top pager",
  html.indexOf('id="search-all-loaded"') > html.indexOf('class="result-navigation"')
  && html.indexOf('id="search-all-loaded"') < html.indexOf('id="pager-top"'),
  "the button must share the reserved pager row, not the summary");
check("the range action is never relocated into the overflow menu",
  !filtersJs.includes("placeRangeAction"),
  "burying the expand-to-library action in the phone menu let a partial scope pass for the whole library");
check("58rem: no #search-all-loaded grid row left (it no longer lives in the summary)",
  !(wideBlock?.body.includes("#search-all-loaded") ?? true),
  "remove the dead grid-row rule from the 58rem block");
check("36rem: no #search-all-loaded grid row left",
  !(smallBlock?.body.includes("#search-all-loaded") ?? true),
  "remove the dead grid-row rule from the 36rem block");

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log(`${passed} passed`);
assert.equal(failed, 0);

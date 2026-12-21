// Mobile first-screen chrome contract.
// Measured before (390x844, real data, "diffusion"): sticky top bar
// 125px + workspace nav row 61px + result toolbar 147px put the first
// card at y=345 (41% of the viewport) with one card fully visible; at
// 320px the controls wrapped to two rows and no card was fully visible.
// The narrow layout now leads with content:
//   (1) workspace wayfinding is a bottom tab bar (the rail's only
//       narrow-width content), reserving its height for main/toast and
//       returning to the flow at extreme effective widths;
//   (2) first-visit welcome/stats converge so the scope panel rises;
//   (3) freshness is meta-sized, cards use phone padding and the same
//       two-line abstract preview as wider screens and the skeleton;
//   (4) the sort label yields below 24rem so the controls stay one row,
//       with the select's accessible name preserved.
// File paths come from ACP_CSS / ACP_HTML when set, so sensitivity can be
// checked against mutated copies without touching the real files.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const css = readFileSync(process.env.ACP_CSS || join(root, "src", "style.css"), "utf8");
const html = readFileSync(process.env.ACP_HTML || join(root, "index.html"), "utf8");

let failed = 0;
let passed = 0;
function check(name, ok, detail = "") {
  if (ok) { passed++; console.log(`ok   ${name}`); }
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

function extractBlock(text, start) {
  const open = text.indexOf("{", start);
  let depth = 0;
  for (let i = open; i < text.length; i++) {
    if (text[i] === "{") depth++;
    else if (text[i] === "}") { depth--; if (!depth) return { body: text.slice(open + 1, i), end: i + 1 }; }
  }
  throw new Error("unbalanced braces");
}
function mediaBlock(query) {
  const start = css.indexOf(query);
  return start === -1 ? null : extractBlock(css, start).body;
}
function ruleIn(block, selector) {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp(`${escaped}\\s*{[^}]*}`).exec(block ?? "")?.[0];
}

// --- (1) bottom tab bar at narrow widths, in-flow at extreme widths ---
check("--tab-bar token reserves one touch row plus padding and border",
  /--tab-bar:\s*calc\(var\(--control-height-touch\) \+ var\(--s2\) \+ 1px\)/.test(css));
const narrow = mediaBlock("@media (max-width: 58rem)");
const rail = ruleIn(narrow, ".rail");
check("58rem: the rail is a fixed bottom tab bar",
  rail?.includes("position: fixed") && rail?.includes("bottom: 0") && rail?.includes("top: auto")
  && rail?.includes("border-top: 1px solid var(--line)"), `got ${rail}`);
check("58rem: main reserves the tab bar height above the safe area",
  ruleIn(narrow, "main")?.includes("padding-bottom: calc(var(--tab-bar) + env(safe-area-inset-bottom)"),
  `got ${ruleIn(narrow, "main")}`);
check("58rem: the toast clears the tab bar",
  ruleIn(narrow, ".toast")?.includes("bottom: calc(var(--tab-bar)"), `got ${ruleIn(narrow, ".toast")}`);
check("58rem: focused content scrolls clear of the tab bar",
  ruleIn(narrow, "html")?.includes("scroll-padding-bottom: calc(var(--tab-bar)"),
  `got ${ruleIn(narrow, "html")}`);
const extreme = mediaBlock("@media (max-width: 17rem)");
// The top-bar half of the extreme-width rules is a container query:
// media rem is the initial font size, so a media rule cannot see a
// doubled root font at 320px (measured: brand wrapped over the tools);
// container rem is the root size, so the bar keys on effective width.
const extremeBar = mediaBlock("@container (max-width: 17rem)");
check("17rem container: the top bar is the container it queries",
  /\.topbar \{[^}]*container-type: inline-size/.test(css));
check("17rem container: brand name yields instead of wrapping over tools",
  ruleIn(extremeBar, ".brand-name")?.includes("display: none") ?? false,
  `got ${ruleIn(extremeBar, ".brand-name")}`);
check("17rem: wayfinding returns to the flow (no fixed bar at 200% text)",
  ruleIn(extreme, ".rail")?.includes("position: static") ?? false, `got ${ruleIn(extreme, ".rail")}`);
check("17rem: the tab-bar reserves are released",
  (ruleIn(extreme, "main")?.includes("padding-bottom: 0") ?? false)
  && (ruleIn(extreme, "html")?.includes("scroll-padding-bottom: 0") ?? false));
// Measured at 320px/200% font before this rule: the search row's
// rem-sized chrome (icon + 2.75rem clear + wrapped submit) left the
// input 10px wide, so the query was invisible. The icon yields and
// clear/submit tighten to the 2rem extreme-width control size.
check("17rem: search chrome tightens so the input keeps usable width",
  (ruleIn(extremeBar, ".top-search")?.includes("gap: var(--s1)") ?? false)
  && (ruleIn(extremeBar, ".search-icon")?.includes("display: none") ?? false)
  && (ruleIn(extremeBar, "#top-search")?.includes("min-width: 0") ?? false),
  `got ${ruleIn(extremeBar, ".top-search")} / ${ruleIn(extremeBar, ".search-icon")}`);
check("17rem: clear and submit use the 2rem extreme-width control size",
  (ruleIn(extremeBar, ".top-search #search-clear")?.includes("width: 2rem; min-width: 2rem; min-height: 2rem") ?? false)
  && (ruleIn(extremeBar, ".top-search .search-btn")?.includes("white-space: nowrap") ?? false),
  `got ${ruleIn(extremeBar, ".top-search #search-clear")} / ${ruleIn(extremeBar, ".top-search .search-btn")}`);

// --- (2) first visit converges ---
const phone = mediaBlock("@media (max-width: 36rem)");
check("36rem: the loaded-editions stat yields (scope state is named by the panel)",
  ruleIn(phone, "#stat-loaded")?.includes("display: none") ?? false,
  `got ${ruleIn(phone, "#stat-loaded")}`);

// --- (3) status hierarchy and card density ---
check("36rem: freshness is meta-sized, keeping its reserved row",
  ruleIn(phone, "#result-freshness")?.includes("font-size: var(--xs)") ?? false,
  `got ${ruleIn(phone, "#result-freshness")}`);
check("36rem: cards use phone padding",
  ruleIn(phone, ".card")?.includes("padding: var(--s4)") ?? false, `got ${ruleIn(phone, ".card")}`);
check("no phone-only third abstract preview line (two lines everywhere)",
  !/\.paper-abstract:not\(\.expanded\)\s*{\s*-webkit-line-clamp: 3/.test(css));

// --- (4) one control row at 320px, accessible name intact ---
const tiny = mediaBlock("@media (max-width: 24rem)");
check("24rem: the sort label yields so controls stay one row",
  ruleIn(tiny, ".result-controls .inline-field > span")?.includes("display: none") ?? false,
  `got ${ruleIn(tiny, ".result-controls .inline-field > span")}`);
check("the sort select carries its own accessible name",
  /<select id="f-sort" aria-label="排序">/.test(html));

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log(`${passed} passed`);
assert.equal(failed, 0);

// Regression tests for the density switch (Settings > 界面密度).
// Run: node tests/density.test.mjs  (from the repo root; no framework, no browser)
// Guards: (1) the five dense row heights are :root tokens whose
// comfortable values equal the shipped layout, (2) the compact override
// tightens every one of them (and both control heights) and never touches
// the touch token, (3) no dense-height literal survives in a component
// rule outside :root and the compact block, except the two documented
// non-height uses, (4) the Settings wiring exists: storage key,
// applyAppearance sync, radios and the early script in index.html.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const css = readFileSync(join(root, "src", "style.css"), "utf8");
const appJs = readFileSync(join(root, "src", "app.js"), "utf8");
const storageJs = readFileSync(join(root, "src", "app", "storage.js"), "utf8");
const html = readFileSync(join(root, "index.html"), "utf8");

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

// --- block extraction (brace matching) -----------------------------------
function extractBlock(text, start) {
  const open = text.indexOf("{", start);
  let depth = 0;
  for (let i = open; i < text.length; i++) {
    if (text[i] === "{") depth++;
    else if (text[i] === "}") { depth--; if (!depth) return { body: text.slice(open + 1, i), end: i + 1 }; }
  }
  throw new Error("unbalanced braces");
}
const rootStart = css.indexOf(":root {");
const rootBlock = extractBlock(css, rootStart);
const compactStart = css.indexOf("@media (pointer: fine)");
const compactBlock = compactStart === -1 ? null : extractBlock(css, compactStart);

// --- (1) comfortable token values -----------------------------------------
const defs = new Map();
for (const m of rootBlock.body.matchAll(/--([a-z0-9-]+)\s*:\s*([^;]+);/g)) defs.set(m[1], m[2].trim());
const comfortable = {
  "nav-row": "2.55rem",
  "summary-row": "2.25rem",
  "search-control": "2.25rem",
  "facet-row": "1.95rem",
  "card-action": "2.15rem",
};
for (const [token, value] of Object.entries(comfortable)) {
  check(`:root --${token} is the shipped comfortable value ${value}`,
    defs.get(token) === value, `got ${defs.get(token)}`);
}

// --- (2) compact override ---------------------------------------------------
check("compact density block exists under pointer: fine", compactBlock !== null);
if (compactBlock) {
  const compactDefs = new Map();
  const densityStart = compactBlock.body.indexOf('[data-density="compact"]');
  const densityBlock = densityStart === -1 ? null : extractBlock(compactBlock.body, densityStart);
  check("compact density rule exists", densityBlock !== null);
  if (densityBlock) {
    for (const m of densityBlock.body.matchAll(/--([a-z0-9-]+)\s*:\s*([^;]+);/g)) compactDefs.set(m[1], m[2].trim());
  }
  const rem = (v) => parseFloat(v);
  for (const [token, value] of Object.entries(comfortable)) {
    check(`compact --${token} is tighter than comfortable`,
      compactDefs.has(token) && rem(compactDefs.get(token)) < rem(value),
      `got ${compactDefs.get(token)}`);
  }
  check("compact --control-height is tighter (2.5rem -> 2.25rem)",
    compactDefs.get("control-height") === "2.25rem", `got ${compactDefs.get("control-height")}`);
  check("compact --control-height-lg is tighter (2.75rem -> 2.5rem)",
    compactDefs.get("control-height-lg") === "2.5rem", `got ${compactDefs.get("control-height-lg")}`);
  check("compact never overrides --control-height-touch",
    !compactDefs.has("control-height-touch"));
  check("compact tightens card padding",
    /\[data-density="compact"\] \.card \{ padding: var\(--s4\) 0 var\(--s2\); \}/.test(compactBlock.body));
  check("compact tightens main gap",
    /\[data-density="compact"\] main \{ gap: var\(--s8\); \}/.test(compactBlock.body));
}

// --- (3) no dense-height literal in component rules -------------------------
const rootEnd = css.indexOf("}", rootStart) + 1;
const compactEnd = compactBlock ? compactStart + compactBlock.end : -1;
const stray = [];
for (const m of css.matchAll(/\b(1\.95rem|2\.15rem|2\.25rem|2\.55rem)\b/g)) {
  const i = m.index;
  if (i >= rootStart && i < rootEnd) continue;
  if (compactBlock && i >= compactStart && i < compactEnd) continue;
  const lineStart = css.lastIndexOf("\n", i) + 1;
  const line = css.slice(lineStart, css.indexOf("\n", i));
  // Documented non-height uses: topbar grid math and the page-heading padding cap.
  if (line.includes("grid-template-columns") || line.includes(".page-heading")) continue;
  stray.push(line.trim());
}
check("no dense-height literal outside :root / compact block", stray.length === 0,
  stray.slice(0, 3).join(" | "));

// --- components use the tokens ----------------------------------------------
const tokenUse = [
  ["--nav-row", /\.workspace-nav a, \.scope-button \{[^}]*min-height: var\(--nav-row\)/],
  ["--summary-row", /\.facet-group summary \{[^}]*min-height: var\(--summary-row\)/],
  ["--summary-row", /\.source-group > summary \{[^}]*min-height: var\(--summary-row\)/],
  ["--search-control", /#search-clear \{[^}]*min-height: var\(--search-control\)/],
  ["--search-control", /\.search-btn \{ min-height: var\(--search-control\)/],
  ["--facet-row", /\.facet-opt \{[^}]*min-height: var\(--facet-row\)/],
  ["--card-action", /\.card-actions :is\([^)]*\) \{ min-height: var\(--card-action\)/],
  ["--card-action", /\.card-actions \.icon-btn \{ min-height: var\(--card-action\); width: var\(--card-action\)/],
];
for (const [token, re] of tokenUse) {
  check(`component rule uses var(${token})`, re.test(css));
}

// --- (4) Settings wiring ------------------------------------------------------
check("storage key acp-density-v1 exists",
  /density:\s*"acp-density-v1"/.test(storageJs));
check("applyAppearance applies dataset.density",
  /document\.documentElement\.dataset\.density = "compact"/.test(appJs)
  && /delete document\.documentElement\.dataset\.density/.test(appJs));
check("applyAppearance syncs the density radios",
  /\$\$\("\[name=density\]"\)/.test(appJs));
check("density change persists the choice",
  /setLocal\(keys\.density, input\.value\)/.test(appJs));
check("settings dialog has comfortable/compact radios",
  /name="density" value="comfortable"/.test(html)
  && /name="density" value="compact"/.test(html));
check("early script applies stored compact density before paint",
  /localStorage\.getItem\("acp-density-v1"\) === "compact"/.test(html)
  && /document\.documentElement\.dataset\.density = "compact"/.test(html));

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all density checks passed");
assert.equal(failed, 0);

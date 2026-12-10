// Regression tests for the semantic token layer (src/style.css).
// Run: node tests/design_tokens.test.mjs  (from the repo root; no framework, no browser)
// The :root block is the single source of truth for design tokens. This
// guards the layer's seven rules: (1) no raw colour outside :root and the
// prefers-contrast override, (2) no dead token and no undefined var()
// reference, (3) every text pair passes WCAG contrast in light, dark and
// increased-contrast, and control/focus boundaries pass 3:1, (4) the three
// blues share one value per variant: --accent, --action and --focus are
// separate role names but a single blue in every variant. Control
// heights must go through --control-height* tokens, not literals.
// (5) the type ramp: every font-size in a component rule references a
// :root size token, and the twelve size tokens keep their shipped values
// in strictly increasing order, so a new size can only enter through the
// ramp, never as a one-off literal. (6) the leading ramp: every
// line-height in a component rule references a :root --leading-* token,
// and the seven leading tokens keep their shipped values, so a new
// leading can only enter through the ramp. (7) the text-size preference:
// every size token except the relative --code-size multiplies by
// --text-scale (1 by default), and the three data-text-size overrides
// carry the exact body-size ratios, so text grows without touching
// layout spacing, control heights or breakpoints.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const css = readFileSync(join(root, "src", "style.css"), "utf8");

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
const contrastStart = css.indexOf("@media (prefers-contrast: more)");
const contrastBlock = contrastStart === -1 ? null : extractBlock(css, contrastStart);
const contrastRoot = contrastBlock
  ? extractBlock(contrastBlock.body, contrastBlock.body.indexOf(":root {"))
  : null;

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

// --- token definitions ----------------------------------------------------
const defs = new Map();
for (const m of rootBlock.body.matchAll(/--([a-z0-9-]+)\s*:\s*([^;]+);/g)) defs.set(m[1], m[2].trim());

check("control height tokens exist", ["control-height", "control-height-lg", "control-height-touch"]
  .every((t) => defs.has(t)));
check("control height values", defs.get("control-height") === "2.5rem"
  && defs.get("control-height-lg") === "2.75rem"
  && defs.get("control-height-touch") === "2.75rem",
  `got ${defs.get("control-height")} / ${defs.get("control-height-lg")} / ${defs.get("control-height-touch")}`);
check("--slow is gone (dead token)", !defs.has("slow"));

// Component-scoped custom properties: defined in a component rule or set
// from JS, never in :root. Everything else referenced must be a :root token.
const scoped = new Set(["dialog-width", "attr", "paper-col", "columns", "value"]);
const refs = new Set([...css.matchAll(/var\(--([a-z0-9-]+)/g)].map((m) => m[1]));
const undefinedRefs = [...refs].filter((r) => !defs.has(r) && !scoped.has(r));
check("every var() resolves to a :root token or a scoped property",
  undefinedRefs.length === 0, `undefined: ${undefinedRefs.join(", ")}`);
const unused = [...defs.keys()].filter((d) => !refs.has(d));
check("no dead :root token", unused.length === 0, `unused: ${unused.join(", ")}`);

// --- raw colours only in :root or the prefers-contrast override -----------
const rootEnd = css.indexOf("}", rootStart) + 1;
const contrastEnd = contrastBlock ? css.indexOf("}", css.indexOf("}", contrastStart) + 1) + 1 : -1;
const rawOutside = [];
for (const m of css.matchAll(/#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)|hsla?\([^)]*\)/g)) {
  const i = m.index;
  const inRoot = i >= rootStart && i < rootEnd;
  const inContrast = contrastBlock && i >= contrastStart && i < contrastEnd;
  if (!inRoot && !inContrast) rawOutside.push(`${css.slice(Math.max(0, i - 40), i + 30).replace(/\n/g, " ")}`);
}
check("no raw colour literal outside :root / prefers-contrast", rawOutside.length === 0,
  rawOutside.slice(0, 3).join(" | "));

// --- control heights go through tokens ------------------------------------
const heightLiterals = [];
for (const m of css.matchAll(/(min-height|min-width|width|height)\s*:\s*[^;{]*\b(2\.5rem|2\.75rem)\b/g)) {
  const lineStart = css.lastIndexOf("\n", m.index) + 1;
  const line = css.slice(lineStart, css.indexOf("\n", m.index));
  if (line.includes("--control-height") || line.includes("--s10") || line.includes(".feature-icon")) continue;
  if (m.index >= rootStart && m.index < rootEnd) continue;
  heightLiterals.push(line.trim());
}
check("no 2.5rem/2.75rem control-height literal outside :root", heightLiterals.length === 0,
  heightLiterals.slice(0, 3).join(" | "));

// --- increased-contrast variant -------------------------------------------
check("prefers-contrast: more block exists", contrastBlock !== null);
if (contrastRoot) {
  const over = new Set([...contrastRoot.body.matchAll(/--([a-z0-9-]+)\s*:/g)].map((m) => m[1]));
  for (const t of ["text", "secondary", "muted", "line", "control", "focus", "glass"]) {
    check(`prefers-contrast overrides --${t}`, over.has(t));
  }
  check("prefers-contrast thickens the focus ring",
    /:focus-visible\s*{\s*outline-width:\s*3px/.test(contrastBlock.body));
}

// --- WCAG contrast on every text pair, all four variants ------------------
function parseHex(value) {
  const m = /^#([0-9a-f]{6})$/.exec(value.trim());
  if (!m) return null;
  const n = parseInt(m[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
function luminance([r, g, b]) {
  const f = (c) => { const s = c / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4; };
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
}
function contrast(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}
function lightDark(value) {
  const m = /light-dark\(\s*(#[0-9a-f]{6})\s*,\s*(#[0-9a-f]{6})\s*\)/.exec(value ?? "");
  return m ? [parseHex(m[1]), parseHex(m[2])] : [null, null];
}
function resolve(token, variant) {
  // variant: 0 = light, 1 = dark, 2 = light + contrast, 3 = dark + contrast
  const base = lightDark(defs.get(token));
  const over = contrastRoot ? lightDark([...contrastRoot.body.matchAll(
    new RegExp(`--${token}\\s*:\\s*([^;]+);`, "g"))].map((m) => m[1])[0]) : [null, null];
  const pick = variant < 2 ? base[variant] : (over[variant - 2] ?? base[variant - 2]);
  return pick;
}
const textPairs = [
  ["text", "page"], ["secondary", "page"], ["muted", "page"],
  ["secondary", "content"], ["muted", "content"],
  ["accent", "page"], ["accent", "content"], ["error", "page"],
  ["on-action", "action"],
];
const boundaryPairs = [["control", "field"], ["control", "page"], ["focus", "page"]];
const variants = ["light", "dark", "light+contrast", "dark+contrast"];
for (let v = 0; v < 4; v++) {
  for (const [fg, bg] of textPairs) {
    const a = resolve(fg, v), b = resolve(bg, v);
    const ratio = a && b ? contrast(a, b) : null;
    check(`contrast ${variants[v]} --${fg} on --${bg} >= 4.5:1`,
      ratio !== null && ratio >= 4.5, ratio === null ? "unparseable token value" : `got ${ratio.toFixed(2)}:1`);
  }
  for (const [fg, bg] of boundaryPairs) {
    const a = resolve(fg, v), b = resolve(bg, v);
    const ratio = a && b ? contrast(a, b) : null;
    check(`contrast ${variants[v]} --${fg} on --${bg} >= 3:1`,
      ratio !== null && ratio >= 3, ratio === null ? "unparseable token value" : `got ${ratio.toFixed(2)}:1`);
  }
}

// --- one blue: accent, action and focus share a value per variant ------
// Apple uses a single system blue for links, primary action and focus
// (deep-dive report §5.2). The three tokens keep separate role names so
// components never change, but their values must stay identical in every
// variant, or the roles drift apart again unnoticed. --action-hover is
// deliberately excluded: a hover shade is a different role, not a fourth
// blue.
for (let v = 0; v < 4; v++) {
  const vals = ["accent", "action", "focus"].map((t) => resolve(t, v));
  const hex = (rgb) => rgb ? `#${rgb.map((n) => n.toString(16).padStart(2, "0")).join("")}` : "null";
  check(`one blue ${variants[v]}: --accent == --action == --focus`,
    vals.every((x) => x && x.join() === vals[0].join()),
    `got ${vals.map(hex).join(" / ")}`);
}

// --- type ramp: one scale, no literal font-size outside :root ------------
// The ramp is the shipped scale, not a redesign: body stays 15px (between
// the macOS 13pt chrome scale and the iOS 17pt reading scale, above the
// 14px CJK minimum). --md absorbed the 1rem literals and the .97rem brand
// (15.52px -> 16px, imperceptible); --xxs is the 390px nav count only,
// kept small on purpose so the badge cannot re-overflow the rail. Every
// token except the relative --code-size is calc(<shipped> * --text-scale),
// so the text-size preference scales text only (rule 7 below).
const sizeTokens = {
  "xxs": "calc(.7rem * var(--text-scale))", "xs": "calc(.8125rem * var(--text-scale))",
  "sm": "calc(.875rem * var(--text-scale))", "base": "calc(.9375rem * var(--text-scale))",
  "md": "calc(1rem * var(--text-scale))", "reader-size": "calc(1.0625rem * var(--text-scale))",
  "title": "calc(1.1875rem * var(--text-scale))",
  "code-size": ".88em",
  "card-title": "clamp(calc(1.08rem * var(--text-scale)), calc(1.65vw * var(--text-scale)), calc(1.29rem * var(--text-scale)))",
  "page-h1": "clamp(calc(1.65rem * var(--text-scale)), calc(3.45vw * var(--text-scale)), calc(2.45rem * var(--text-scale)))",
  "reader-h1": "clamp(calc(1.65rem * var(--text-scale)), calc(4vw * var(--text-scale)), calc(2.65rem * var(--text-scale)))",
  "display": "clamp(calc(2.35rem * var(--text-scale)), calc(5vw * var(--text-scale)), calc(4rem * var(--text-scale)))",
};
for (const [token, value] of Object.entries(sizeTokens)) {
  check(`type ramp --${token} == ${value}`,
    defs.get(token) === value, `got ${defs.get(token)}`);
}
function remOf(value) {
  const m = /^calc\(([\d.]+)rem \* var\(--text-scale\)\)$/.exec(value.trim());
  return m ? parseFloat(m[1]) : null;
}
const fixedSteps = ["xxs", "xs", "sm", "base", "md", "reader-size", "title"];
const fixedVals = fixedSteps.map((t) => remOf(defs.get(t)));
check("type ramp fixed steps strictly increase",
  fixedVals.every((v) => v !== null)
    && fixedVals.every((v, i) => i === 0 || v > fixedVals[i - 1]),
  `got ${fixedSteps.map((t, i) => `${t}=${defs.get(t)}`).join(" ")}`);
function clampMin(value) {
  const m = /^clamp\(calc\(([\d.]+)rem/.exec(value.trim());
  return m ? parseFloat(m[1]) : null;
}
const clampOrder = ["card-title", "page-h1", "reader-h1", "display"]
  .map((t) => clampMin(defs.get(t)));
check("type ramp fluid minima increase card-title <= page-h1 <= reader-h1 < display",
  clampOrder.every((v) => v !== null)
    && clampOrder[0] < clampOrder[1] && clampOrder[1] <= clampOrder[2]
    && clampOrder[2] < clampOrder[3],
  `got ${clampOrder.join(" / ")}`);
// Strip every :root block (main, theme overrides, prefers-contrast, and
// the small-screen --display override) and require each remaining
// font-size declaration to be var(--...) or inherit.
const rootRanges = [];
for (const m of css.matchAll(/:root[^{]*\{/g)) {
  const block = extractBlock(css, m.index);
  rootRanges.push([m.index, block.end]);
}
let stripped = "";
for (let i = 0, next = 0; i < rootRanges.length; i++) {
  stripped += css.slice(next, rootRanges[i][0]);
  next = rootRanges[i][1];
  if (i === rootRanges.length - 1) stripped += css.slice(next);
}
const literalSizes = [];
for (const m of stripped.matchAll(/font-size\s*:\s*([^;]+);/g)) {
  const value = m[1].trim();
  if (value.startsWith("var(--") || value === "inherit") continue;
  const lineStart = stripped.lastIndexOf("\n", m.index) + 1;
  literalSizes.push(stripped.slice(lineStart, stripped.indexOf("\n", m.index)).trim());
}
check("no literal font-size outside :root (var(--...) or inherit only)",
  literalSizes.length === 0, literalSizes.slice(0, 3).join(" | "));

// --- leading ramp: one token per role, no literal line-height outside :root
// Values are the shipped ones, except --leading-display: the welcome
// heading is Chinese and 1.08 is tighter than the ~1.4 CJK heading
// guidance; 1.3 gives wrapped lines room when they occur (below 320px,
// or under zoom / larger text).
const leadingTokens = {
  "display": "1.3", "heading": "1.24", "title": "1.32", "reader": "1.19",
  "body": "1.55", "abstract": "1.75", "label": "1.45",
};
for (const [token, value] of Object.entries(leadingTokens)) {
  check(`leading ramp --leading-${token} == ${value}`,
    defs.get(`leading-${token}`) === value, `got ${defs.get(`leading-${token}`)}`);
}
const literalLeading = [];
for (const m of stripped.matchAll(/line-height\s*:\s*([^;]+);/g)) {
  const value = m[1].trim();
  if (value.startsWith("var(--leading-")) continue;
  const lineStart = stripped.lastIndexOf("\n", m.index) + 1;
  literalLeading.push(stripped.slice(lineStart, stripped.indexOf("\n", m.index)).trim());
}
// The body leading rides in the font shorthand: only var(--leading-body)
// may follow the slash.
for (const m of stripped.matchAll(/font\s*:[^;]*?\/\s*([^;\s]+)/g)) {
  if (m[1].startsWith("var(--leading-")) continue;
  literalLeading.push(`font shorthand leading ${m[1]}`);
}
check("no literal line-height outside :root (var(--leading-...) only)",
  literalLeading.length === 0, literalLeading.slice(0, 3).join(" | "));

// --- rule 7: text-size preference scales text, not layout ----------------
// --text-scale is 1 by default; the three overrides are the exact body
// ratios 13/15, 16/15, 18/15, so the computed body is 13px / 16px / 18px.
check("text scale defaults to 1", defs.get("text-scale") === "1", `got ${defs.get("text-scale")}`);
const scaledTokens = Object.keys(sizeTokens).filter((t) => t !== "code-size");
check("every size token except --code-size multiplies by --text-scale",
  scaledTokens.every((t) => defs.get(t).includes("var(--text-scale)")),
  scaledTokens.filter((t) => !defs.get(t).includes("var(--text-scale)")).join(", "));
check("--code-size stays relative (.88em, scales with its parent)",
  defs.get("code-size") === ".88em", `got ${defs.get("code-size")}`);
for (const [size, ratio] of [["small", "13 / 15"], ["large", "16 / 15"], ["xlarge", "18 / 15"]]) {
  check(`data-text-size="${size}" sets --text-scale to calc(${ratio})`,
    css.includes(`[data-text-size="${size}"] { --text-scale: calc(${ratio}); }`));
}
check("no data-text-size rule for the default size (bare :root value)",
  !css.includes('[data-text-size="default"]'));
check("reader-size large still stacks on the text scale",
  css.includes('[data-reader-size="large"] { --reader-size: calc(1.25rem * var(--text-scale)); }'));
const smallScreen = css.indexOf("@media (max-width: 36rem)");
const smallBlock = smallScreen === -1 ? null : extractBlock(css, smallScreen);
check("small-screen --display override also scales with --text-scale",
  smallBlock !== null
    && smallBlock.body.includes("--display: clamp(calc(2rem * var(--text-scale)), calc(8vw * var(--text-scale)), calc(2.7rem * var(--text-scale)))"));

// --- rule 8: reader line-spacing preference scales the abstract only ------
// Compact 1.5 / Standard 1.75 (the shipped :root value, no override rule)
// / Relaxed 2.0. The override reassigns the --leading-abstract token,
// which reader and translated abstracts read, so card abstracts and their two-line
// clamp keep --leading-body. Relaxed is above the 1.5-1.8 CJK body range
// on purpose: an explicit user choice for long-form reading, the same
// loosest spacing Apple Books offers, not a new default.
check("reader leading standard stays 1.75 in :root",
  defs.get("leading-abstract") === "1.75", `got ${defs.get("leading-abstract")}`);
check("data-reader-leading=\"compact\" sets --leading-abstract to 1.5",
  css.includes('[data-reader-leading="compact"] { --leading-abstract: 1.5; }'));
check("data-reader-leading=\"relaxed\" sets --leading-abstract to 2",
  css.includes('[data-reader-leading="relaxed"] { --leading-abstract: 2; }'));
check("no data-reader-leading rule for the standard size (bare :root value)",
  !css.includes('[data-reader-leading="standard"]'));

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all design token checks passed");
assert.equal(failed, 0);

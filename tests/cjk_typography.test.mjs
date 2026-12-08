// Regression tests for CJK typography (src/style.css).
// Run: node tests/cjk_typography.test.mjs  (from the repo root; no framework, no browser)
// Guards the deep-dive report §3.7 fixes: the font stack names the CJK
// sans explicitly per platform (so Chinese never falls back to a serif or
// a Japanese variant); the Chinese headings carry no negative tracking and
// the display heading keeps room for wrapped lines; body leading stays
// inside the 1.5–1.8 CJK range; no positive letter-spacing anywhere.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const css = readFileSync(join(root, "src", "style.css"), "utf8");

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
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
const rootBlock = extractBlock(css, css.indexOf(":root {"));
const defs = new Map();
for (const m of rootBlock.body.matchAll(/--([a-z0-9-]+)\s*:\s*([^;]+);/g)) defs.set(m[1], m[2].trim());

function ruleBody(selector) {
  const start = css.indexOf(selector);
  if (start === -1) return null;
  return extractBlock(css, start).body;
}

// --- font stack: CJK sans named per platform, in order -------------------
// Report order: PingFang SC (macOS/iOS), Hiragino Sans GB (older macOS),
// Microsoft YaHei (Windows), Noto Sans SC / Noto Sans CJK SC (Linux,
// Android). "Noto Sans CJK SC" is the family name installed on Linux;
// "Noto Sans SC" is the webfont/distro name — both must be present.
const font = defs.get("font") ?? "";
const stackOrder = ["PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", "Noto Sans CJK SC"];
const positions = stackOrder.map((name) => font.indexOf(`"${name}"`));
check("font stack names every CJK sans", positions.every((p) => p !== -1),
  `got ${font}`);
check("font stack CJK order is PingFang, Hiragino, YaHei, Noto SC, Noto CJK SC",
  positions.every((p, i) => i === 0 || p > positions[i - 1]),
  `got ${font}`);
check("font stack has no serif CJK fallback",
  !/Songti|SimSun|STSong|Noto Serif CJK|Song/.test(font), `got ${font}`);

// --- leading values --------------------------------------------------------
check("--leading-display is 1.3 (CJK heading leading, was 1.08)",
  defs.get("leading-display") === "1.3", `got ${defs.get("leading-display")}`);
const bodyLeading = parseFloat(defs.get("leading-body") ?? "");
check("--leading-body is 1.55, inside the 1.5–1.8 CJK body range",
  defs.get("leading-body") === "1.55" && bodyLeading >= 1.5 && bodyLeading <= 1.8,
  `got ${defs.get("leading-body")}`);

// --- Chinese headings: no negative tracking --------------------------------
// The welcome and page headings are Chinese text; the English headings
// (.brand, .paper-title, .reader-heading h2) keep their tight Latin
// tracking and are asserted to still have it, so a blanket removal
// would fail here instead of silently changing the English design.
const welcome = ruleBody(".welcome h1 {");
check(".welcome h1 has no letter-spacing",
  welcome !== null && !/letter-spacing/.test(welcome), welcome ?? "rule not found");
const pageH1 = ruleBody(".page-heading h1 {");
check(".page-heading h1 has no letter-spacing",
  pageH1 !== null && !/letter-spacing/.test(pageH1), pageH1 ?? "rule not found");
for (const selector of [".brand {", ".paper-title {", ".reader-heading h2 {"]) {
  const body = ruleBody(selector);
  check(`${selector} keeps its Latin tracking`,
    body !== null && /letter-spacing:\s*-\.0\d+em/.test(body), body ?? "rule not found");
}

// --- no positive letter-spacing anywhere ------------------------------------
const spacings = [...css.matchAll(/letter-spacing\s*:\s*([+-]?[\d.]+)em/g)]
  .map((m) => parseFloat(m[1]));
check("no positive letter-spacing in the stylesheet",
  spacings.length > 0 && spacings.every((v) => v <= 0),
  `got ${spacings.join(", ")}`);

// --- body leading goes through the token -------------------------------------
check("body font shorthand uses var(--leading-body)",
  /body\s*{[^}]*font:\s*var\(--base\)\/var\(--leading-body\)\s+var\(--font\)/.test(css));

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all CJK typography checks passed");
assert.equal(failed, 0);

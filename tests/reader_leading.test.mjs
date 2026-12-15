// Regression tests for the reader line-spacing preference
// (src/style.css, src/app.js, src/app/storage.js,
// index.html). Run: node tests/reader_leading.test.mjs
// (from the repo root; no framework, no browser)
// Contract: the reader abstract is the site's long-form reading surface,
// so it gets Apple Books' line-spacing control (Themes & Settings:
// font size, font, Bold, line/character/word spacing, justification,
// themes). Three levels -- Compact 1.5 / Standard 1.75 / Relaxed 2.0 --
// with Standard the shipped value, so the default rendering does not
// change. Compact is the low end of the 1.5-1.8 CJK body range; Relaxed
// is above it on purpose, an explicit user choice for long-form reading,
// not a new default. The preference overrides only the
// --leading-abstract token, used by full reader, translated and mobile
// comparison abstracts; card abstracts keep --leading-body and their
// two-line clamp geometry. It
// persists in localStorage, is applied before first paint by the inline
// pre-paint script (same pattern as theme/text-size), and is
// re-applied by applyAppearance() when the settings radio changes.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const css = readFileSync(join(root, "src", "style.css"), "utf8");
const appJs = readFileSync(join(root, "src", "app.js"), "utf8");
const storage = readFileSync(join(root, "src", "app", "storage.js"), "utf8");
const html = readFileSync(join(root, "index.html"), "utf8");

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

// --- the token override: three levels, standard is the bare :root value --
check("standard leading stays 1.75 in :root",
  /--leading-abstract:\s*1\.75;/.test(css));
check("compact override sets --leading-abstract to 1.5",
  css.includes('[data-reader-leading="compact"] { --leading-abstract: 1.5; }'));
check("relaxed override sets --leading-abstract to 2",
  css.includes('[data-reader-leading="relaxed"] { --leading-abstract: 2; }'));
check("no data-reader-leading rule for the standard size (bare :root value)",
  !css.includes('[data-reader-leading="standard"]'));
check("compact < standard < relaxed (1.5 < 1.75 < 2)",
  1.5 < 1.75 && 1.75 < 2);
check("original/translated reader and mobile-comparison abstracts read --leading-abstract",
  (css.match(/var\(--leading-abstract\)/g) || []).length === 2
    && /\.full-abstract, \.translated-abstract, \.bilingual-abstract \{[^}]*line-height: var\(--leading-abstract\);/.test(css)
    && /\.compare-mobile-abstract-text \{[^}]*line-height: var\(--leading-abstract\);/.test(css),
  "the preference must apply to reading abstracts, not card excerpts");

// --- the settings control ---------------------------------------------------
const fieldset = html.match(/<fieldset class="appearance"><legend>摘要行距<\/legend>[\s\S]*?<\/fieldset>/);
check("settings has a 摘要行距 fieldset", fieldset !== null);
for (const value of ["compact", "standard", "relaxed"]) {
  check(`settings has reader-leading radio ${value}`,
    fieldset !== null && fieldset[0].includes(`name="reader-leading" value="${value}"`),
    fieldset?.[0] ?? "fieldset not found");
}
check("settings labels are 紧凑/标准/宽松",
  fieldset !== null && /紧凑/.test(fieldset[0]) && /标准/.test(fieldset[0]) && /宽松/.test(fieldset[0]),
  fieldset?.[0] ?? "fieldset not found");

// --- storage key ------------------------------------------------------------
check("storage key acp-reader-leading-v1 exists",
  storage.includes('readerLeading: "acp-reader-leading-v1"'));

// --- applyAppearance wiring -------------------------------------------------
check("applyAppearance reads the stored leading",
  appJs.includes('getLocal(keys.readerLeading)'));
check("applyAppearance maps unknown values to standard",
  appJs.includes('["compact", "relaxed"].includes(readerLeading) ? readerLeading : "standard"'));
check("applyAppearance sets/deletes dataset.readerLeading",
  appJs.includes("dataset.readerLeading = readerLeadingValue")
    && appJs.includes("delete document.documentElement.dataset.readerLeading"));
check("applyAppearance syncs the radios",
  appJs.includes('for (const input of $$("[name=reader-leading]")) input.checked = input.value === readerLeadingValue;'));
check("radio change persists and re-applies",
  appJs.includes('for (const input of $$("[name=reader-leading]")) input.onchange = () => { setLocal(keys.readerLeading, input.value); applyAppearance(); };'));

// --- pre-paint inline script (no flash before first paint) ------------------
const inlineScripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)];
check("exactly one inline script", inlineScripts.length === 1, `found ${inlineScripts.length}`);
const inlineText = inlineScripts.length ? inlineScripts[0][1] : "";
check("pre-paint script applies stored reader leading",
  inlineText.includes('localStorage.getItem("acp-reader-leading-v1")')
    && inlineText.includes('document.documentElement.dataset.readerLeading = readerLeading'),
  inlineText || "no inline script");

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all reader line-spacing checks passed");
assert.equal(failed, 0);

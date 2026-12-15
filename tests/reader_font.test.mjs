// Regression tests for the reader font preference
// (src/style.css, src/app.js, src/app/storage.js,
// index.html). Run: node tests/reader_font.test.mjs
// (from the repo root; no framework, no browser)
// Contract: the reader abstract is the site's long-form reading surface,
// so it gets Apple Books' font control (Themes & Settings: font size,
// font, Bold, line/character/word spacing, justification, themes --
// font (Original/Palatino/Georgia) is the named choice there). Two
// levels -- Sans (the shipped value) / Serif -- with Sans the default,
// so the default rendering does not change. One serif, not Apple Books'
// whole named list: there is no font-download infrastructure here, and
// the reading-relevant choice is serif versus sans, not which serif.
// The preference is shared by original/translated reader abstracts and
// mobile comparison excerpts; cards, titles and other UI text stay sans.
// It persists in localStorage, is applied before first paint by the
// inline pre-paint script (same pattern as theme/text-size/
// reader-leading), and is re-applied by applyAppearance() when the
// settings radio changes.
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

// --- the token override: sans is the bare :root value, serif overrides ---
check("reader font defaults to the sans stack in :root",
  /--reader-font: var\(--font\);/.test(css));
const serifToken = css.match(/--font-serif: ([^;]+);/);
check("serif stack is defined in :root", serifToken !== null, "--font-serif not found");
if (serifToken) {
  const stack = serifToken[1];
  check("serif stack starts with Georgia (Apple Books' named serif)",
    stack.trimStart().startsWith("Georgia"), stack);
  check("serif stack has a CJK serif fallback (not Latin-only)",
    /"Songti SC"/.test(stack) && /"Noto Serif CJK SC"/.test(stack), stack);
  check("serif stack ends with the generic serif",
    stack.trimEnd().endsWith("serif"), stack);
}
check("serif override sets --reader-font to var(--font-serif)",
  css.includes('[data-reader-font="serif"] { --reader-font: var(--font-serif); }'));
check("no data-reader-font rule for sans (bare :root value)",
  !css.includes('[data-reader-font="sans"]'));
check("only long-form reader and mobile-comparison abstracts read --reader-font",
  (css.match(/var\(--reader-font\)/g) || []).length === 2
    && /\.full-abstract, \.translated-abstract, \.bilingual-abstract \{[^}]*font-family: var\(--reader-font\);/.test(css)
    && /\.compare-mobile-abstract-text \{[^}]*font-family: var\(--reader-font\);/.test(css),
  "the preference must apply to reading abstracts, not cards, titles or UI text");

// --- the settings control ---------------------------------------------------
const fieldset = html.match(/<fieldset class="appearance"><legend>阅读字体<\/legend>[\s\S]*?<\/fieldset>/);
check("settings has a 阅读字体 fieldset", fieldset !== null);
for (const value of ["sans", "serif"]) {
  check(`settings has reader-font radio ${value}`,
    fieldset !== null && fieldset[0].includes(`name="reader-font" value="${value}"`),
    fieldset?.[0] ?? "fieldset not found");
}
check("settings labels are 无衬线/衬线",
  fieldset !== null && /无衬线/.test(fieldset[0]) && /衬线/.test(fieldset[0]),
  fieldset?.[0] ?? "fieldset not found");

// --- storage key ------------------------------------------------------------
check("storage key acp-reader-font-v1 exists",
  storage.includes('readerFont: "acp-reader-font-v1"'));

// --- applyAppearance wiring -------------------------------------------------
check("applyAppearance reads the stored reader font",
  appJs.includes('getLocal(keys.readerFont)'));
check("applyAppearance maps unknown values to sans",
  appJs.includes('readerFont === "serif" ? "serif" : "sans"'));
check("applyAppearance sets/deletes dataset.readerFont",
  appJs.includes("document.documentElement.dataset.readerFont = readerFontValue")
    && appJs.includes("delete document.documentElement.dataset.readerFont"));
check("applyAppearance syncs the radios",
  appJs.includes('for (const input of $$("[name=reader-font]")) input.checked = input.value === readerFontValue;'));
check("radio change persists and re-applies",
  appJs.includes('for (const input of $$("[name=reader-font]")) input.onchange = () => { setLocal(keys.readerFont, input.value); applyAppearance(); };'));

// --- pre-paint inline script (no flash before first paint) ------------------
const inlineScripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)];
check("exactly one inline script", inlineScripts.length === 1, `found ${inlineScripts.length}`);
const inlineText = inlineScripts.length ? inlineScripts[0][1] : "";
check("pre-paint script applies stored reader font",
  inlineText.includes('localStorage.getItem("acp-reader-font-v1")')
    && inlineText.includes('document.documentElement.dataset.readerFont = "serif"'),
  inlineText || "no inline script");

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log("all reader font checks passed");
assert.equal(failed, 0);

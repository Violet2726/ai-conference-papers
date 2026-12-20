// Regression tests for the reader focus mode (src/style.css,
// src/app/paper-view.js, src/app.js, src/app/storage.js,
// index.html, assets/icons.svg).
// Run: node tests/reader_focus.test.mjs  (from the repo root; no framework, no browser)
// Contract: focus mode is the reader's reading state, adapted from
// anthropic.com's article "Enter focus mode" (TOC and right metadata leave,
// only the text remains). Here the abstract is the reading text, so the
// mode hides the metadata line, translation and paper action rows, later
// sections, and the prev/next navigation; the dialog bar keeps Close and
// the focus toggle. Title, authors and abstract stay visible. The
// preference persists in localStorage and is re-applied on every open.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const css = readFileSync(join(root, "src", "style.css"), "utf8");
const paperView = readFileSync(join(root, "src", "app", "paper-view.js"), "utf8");
const appJs = readFileSync(join(root, "src", "app.js"), "utf8");
const storage = readFileSync(join(root, "src", "app", "storage.js"), "utf8");
const html = readFileSync(join(root, "index.html"), "utf8");
const icons = readFileSync(join(root, "assets", "icons.svg"), "utf8");

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

// --- the focus rule hides exactly the chrome ------------------------------
const focusStart = css.indexOf('#modal[data-focus="true"]');
check("focus rule exists", focusStart !== -1);
const focusBlock = focusStart === -1 ? "" : css.slice(focusStart, css.indexOf("}", css.indexOf("{", focusStart)) + 1);
for (const selector of [
  '#modal[data-focus="true"] #modal-prev',
  '#modal[data-focus="true"] #modal-next',
  '#modal[data-focus="true"] #reader-context',
  '#modal[data-focus="true"] .reader-heading .paper-meta',
  '#modal[data-focus="true"] .reader-translation-controls',
  '#modal[data-focus="true"] .reader-heading .reader-actions',
  '#modal[data-focus="true"] .reader-section ~ .reader-section',
]) {
  check(`focus rule hides ${selector}`, focusBlock.includes(selector), focusBlock || "rule not found");
}
check("focus rule hides with display: none", /display:\s*none/.test(focusBlock), focusBlock || "rule not found");
check("focus rule does not hide the title, authors or abstract",
  !/paper-title|full-abstract|\.authors/.test(focusBlock), focusBlock || "rule not found");

// --- the toggle button ------------------------------------------------------
const button = html.match(/<button id="modal-focus"[^>]*>(.*?)<\/button>/s);
check("focus toggle button exists in the reader bar", button !== null);
check("toggle is an icon button with the eye icon",
  button !== null && /class="icon-btn"/.test(button[0]) && /#eye/.test(button[0]),
  button?.[0] ?? "button not found");
check("toggle starts unpressed with the focus label",
  button !== null && /aria-pressed="false"/.test(button[0]) && /aria-label="专注阅读"/.test(button[0]),
  button?.[0] ?? "button not found");
check("eye icon exists in the sprite at the shared 1.65 stroke",
  /<symbol id="eye" viewBox="0 0 24 24"><g fill="none" stroke="currentColor" stroke-width="1\.65"/.test(icons),
  "eye symbol not found");

// --- persistence and wiring ---------------------------------------------------
check("storage key acp-reader-focus-v1 exists",
  /focus: "acp-reader-focus-v1"/.test(storage));
check("app.js passes getReaderFocus/setReaderFocus to createPaperViews",
  /getReaderFocus: \(\) => getLocal\(keys\.focus\) === "on"/.test(appJs) &&
  /setReaderFocus: \(on\) => setLocal\(keys\.focus, on \? "on" : "off"\)/.test(appJs));
check("paper-view accepts the focus accessors",
  /getReaderFocus, setReaderFocus,/.test(paperView));
check("applyReaderFocus sets dataset.focus from the stored preference",
  /dialog\.dataset\.focus = "true"/.test(paperView) && /delete dialog\.dataset\.focus/.test(paperView));
check("applyReaderFocus syncs aria-pressed and the label",
  /button\.setAttribute\("aria-pressed", String\(on\)\)/.test(paperView) &&
  /退出专注阅读/.test(paperView));
check("toggle flips the stored preference",
  /setReaderFocus\(!getReaderFocus\(\)\)/.test(paperView));
check("openReader re-applies the stored focus mode on every open",
  /openDialog\(dialog, readerOrigin, resolveOrigin, \{ pane: readerPane\(\) \}\);\n  paintCurrentCards\(\);\n  revealCurrentCard\(\{ revealPartial: switching \|\| readerPeek \}\);\n  applyReaderFocus\(\);/.test(paperView));
check("toggle button is wired once",
  /\$\("#modal-focus"\)\.onclick = toggleReaderFocus;/.test(paperView));

process.exitCode = failed ? 1 : 0;

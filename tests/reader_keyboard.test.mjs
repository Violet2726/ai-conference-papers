// Regression tests for reader prev/next arrow keys (src/app.js).
// Run: node tests/reader_keyboard.test.mjs  (from the repo root; no framework, no browser)
// Contract: with focus on reader text and no text selected, ArrowLeft /
// ArrowRight switch to the previous / next paper in BOTH reader forms —
// the docked pane on wide screens and the modal below — as the shortcut
// help promises. The handler was previously gated on some dialog being
// :modal, so in the pane (where Enter lands focus on the reader title)
// the arrows did nothing and continuous keyboard reading dead-ended.
// A modal above the reader (settings, translation) owns the keyboard;
// focus on a result card beside the pane keeps card Left/Right cycling.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const appJs = readFileSync(join(root, "src", "app.js"), "utf8");
const html = readFileSync(join(root, "index.html"), "utf8");

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

// The help text states the contract without a modal qualifier.
check("help promises reader-text arrows switch papers",
  html.includes("阅读器正文获得焦点且未选择文字时切换上一篇或下一篇"));

// Isolate the keydown handler's reader-arrow block.
const start = appJs.indexOf('const reader = $("#modal");');
const end = appJs.indexOf("const searchShortcut", start);
check("reader arrow block exists before page shortcuts", start !== -1 && end > start);
const block = start === -1 ? "" : appJs.slice(start, end);

check("arrows are not gated on a modal dialog existing",
  !/matches\(":modal"\)[\s\S]{0,200}readerText/.test(block) &&
  block.indexOf("readerText") < block.indexOf('matches(":modal")'),
  block);
check("a modal above the reader still owns the keyboard",
  block.includes("reader.open && !hasModalAbove(reader)"), block);
check("only reader text (not controls or editors) takes the arrows",
  block.includes('target.closest(".reader-content")') &&
  block.includes('"a, button, input, select, textarea, summary, pre, code, .katex, [contenteditable]"'),
  block);
check("modified arrows and text selection keep native behaviour",
  block.includes("readerText && unmodified && !hasSelectedText()"), block);
check("arrows click the same prev/next buttons the bar shows",
  block.includes('event.key === "ArrowLeft" ? $("#modal-prev") : event.key === "ArrowRight" ? $("#modal-next")') &&
  block.includes("!button.disabled"), block);
check("other modal dialogs still swallow page shortcuts",
  block.includes('[...dialogOrigins.keys()].some((d) => d.open && d.matches(":modal"))) return;'),
  block);

if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
console.log("reader_keyboard: all checks passed");

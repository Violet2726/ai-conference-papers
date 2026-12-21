// Regression tests for the reader pane/modal form following the
// current viewport (src/app/ui.js, src/app/paper-view.js, src/app.js,
// src/style.css).
// Run: node tests/reader_resize_mode.test.mjs  (from the repo root; no framework, no browser)
// Contract: the reader docks as a non-modal inspector pane at
// min-width 80rem and is a modal below it, decided by the viewport
// now — not only at open time. Crossing the breakpoint while reading
// converts the form (close + re-show, the only way to change dialog
// modality), preserving scroll and focus; a modal dialog above the
// reader defers conversion and owns Esc until it closes. The live
// timing is forced in tests/fixture_compare_accessibility.py
// (check_reader_resize_mode); this file guards the wiring.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const css = readFileSync(join(root, "src", "style.css"), "utf8");
const ui = readFileSync(join(root, "src", "app", "ui.js"), "utf8");
const paperView = readFileSync(join(root, "src", "app", "paper-view.js"), "utf8");
const appJs = readFileSync(join(root, "src", "app.js"), "utf8");

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

// --- one breakpoint, shared by JS modality and CSS pane geometry -----
// Effective width, not media rem: at 1400px/200% root font the reader
// must stay modal (43.8rem effective), where a min-width:80rem media
// query (87.5 initial rems) would dock a 960px inspector.
check("wide is effective-width 80rem in ui.js",
  /export const wide = effectiveWidthQuery\(\(rem\) => rem >= 80\)/.test(ui) &&
  /document\.body\.clientWidth \/ parseFloat\(getComputedStyle\(document\.documentElement\)\.fontSize\)/.test(ui));
check("narrow is effective-width 58rem in ui.js, same mechanism",
  /export const narrow = effectiveWidthQuery\(\(rem\) => rem <= 58\)/.test(ui));
check("pane geometry uses the same 80rem breakpoint in style.css",
  /@container viewport \(min-width: 80rem\) \{\n  \.workspace:has\(> #modal\[open\]\)/.test(css));

// --- conversion mechanism in ui.js -------------------------------------
check("setDialogPane re-shows in the other mode",
  /export function setDialogPane\(dialog, pane\)/.test(ui) &&
  /dialog\.close\(\);\n  release\(\);[\s\S]*?if \(pane\) dialog\.show\(\);\n  else dialog\.showModal\(\);/.test(ui));
check("setDialogPane is a no-op when the form already matches",
  /dialog\.matches\(":modal"\) === !pane\) return true/.test(ui));
check("setDialogPane defers under a modal above, not one below",
  /export function hasModalAbove\(dialog\)/.test(ui) &&
  /stack\.slice\(stack\.indexOf\(dialog\) \+ 1\)/.test(ui) &&
  /if \(hasModalAbove\(dialog\)\) return false/.test(ui));
check("setDialogPane carries scroll and focus (with text selection) over",
  /const scrollTop = dialog\.scrollTop/.test(ui) &&
  /dialog\.scrollTop = scrollTop/.test(ui) &&
  /focus\.focus\(\{ preventScroll: true \}\)/.test(ui) &&
  /focus\.setSelectionRange\(selection\[0\], selection\[1\]\)/.test(ui));
check("body dialog-open tracks any open modal, from one helper",
  /function syncDialogOpenClass\(\)/.test(ui) &&
  (ui.match(/syncDialogOpenClass\(\)/g) || []).length >= 3);

// --- reader wiring in paper-view.js ------------------------------------
check("reader converts on wide breakpoint change, not only at open",
  /wide\.addEventListener\("change", syncReaderMode\)/.test(paperView));
check("deferred conversion retries when a dialog closes (capture: close does not bubble)",
  /document\.addEventListener\("close", \(\) => \{\n  if \(readerModeDeferred\) syncReaderMode\(\);\n\}, true\)/.test(paperView));
check("opening a paper re-syncs an already-open reader's form",
  /openDialog\(dialog, readerOrigin, resolveOrigin, \{ pane: readerPane\(\) \}\);\n  paintCurrentCards\(\);\n  revealCurrentCard\(\{ revealPartial: switching \|\| readerPeek \}\);\n  applyReaderFocus\(\);\n  \/\/ Already open/.test(paperView) &&
  /\n  syncReaderMode\(\);\n  \/\/ renderReader/.test(paperView));
check("peek focus moves to the title when the pane becomes modal",
  /readerPeek = false;\n    if \(!focusInReader\)/.test(paperView));

// --- Esc ownership in app.js -------------------------------------------
check("Esc closes the docked reader only when no modal sits above it",
  /!hasModalAbove\(\$\("#modal"\)\)/.test(appJs));

// --- top bar at extreme effective width (320px at 200% font = 10rem) ---
// Container query, not media: media rem is the initial font size and
// cannot see a doubled root font, so the media form never fired there.
const topbarStart = css.indexOf("@container viewport (max-width: 17rem)");
const topbarBlock = topbarStart === -1 ? "" : css.slice(topbarStart, css.indexOf("@media (pointer: coarse)", topbarStart));
check("17rem top-bar container rule exists", topbarStart !== -1);
check("body declares the named viewport container",
  /body \{[^}]*container: viewport \/ inline-size/.test(css));
check("brand name yields and tools tighten instead of overlapping",
  /\.brand-name \{ display: none; \}/.test(topbarBlock) &&
  /\.top-tools \.icon-btn \{ width: 2rem; min-width: 2rem; \}/.test(topbarBlock),
  topbarBlock || "rule not found");

process.exitCode = failed ? 1 : 0;

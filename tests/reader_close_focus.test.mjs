// Regression: closing the reader moved focus twice — the browser's
// native close-time restore landed on the card focused at first show,
// then the app's deferred restore landed on the last-read card
// 100-300ms later, so keyboard/screen-reader users heard two
// landings. The native target cannot be re-aimed, so closeDialog
// suppresses it (inert for the duration of close()) and lands focus
// once, synchronously, on the return target. Esc (cancel), the close
// button, outside click, the docked-pane Esc, Space peek toggle,
// Back traversal, and author navigation all route through it; a
// fragment pre-reader entry (#main) defers the landing until after
// traversal, with the fragment target inert meanwhile.
// Run: node tests/reader_close_focus.test.mjs
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const ui = readFileSync(join(root, "src", "app", "ui.js"), "utf8");
const paperView = readFileSync(join(root, "src", "app", "paper-view.js"), "utf8");
const appJs = readFileSync(join(root, "src", "app.js"), "utf8");

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

// The browser's restore target is recorded at show time, before show.
check("native focus target recorded before show",
  /nativeFocusTargets\.set\(dialog, document\.activeElement\);\n  \/\/ A pane dialog/.test(ui));

// Suppression is inert-only-for-close, and skips cases with no
// visible intermediate landing (same target, peek focus, inside
// the dialog, body).
check("native restore suppressed via temporary inert",
  /native\.inert = true;\n  return \(\) => \{ native\.inert = false; \};/.test(ui));
check("suppression skips coincident landings",
  /native === target \|\| native === document\.activeElement/.test(ui) &&
  /native === document\.body \|\| !native\.isConnected \|\| dialog\.contains\(native\)/.test(ui));

// closeDialog: suppress, close, land synchronously; explicit null
// lands nowhere (caller moves focus); a deferred restore (fragment
// entry) suppresses without landing.
check("closeDialog lands synchronously after close",
  /const release = suppressNativeFocusRestore\(dialog, intended\);\n  dialog\.close\(\);\n  release\(\);\n  if \(target === null \|\| deferred\) return null;\n  const landed = focusDialogReturn/.test(ui));
check("closeDialog defers landing over fragment entries",
  /dialog\.dataset\.deferFocusRestore === "true"/.test(ui));
check("failed landing falls back to the native target",
  /const native = nativeFocusTargets\.get\(dialog\);[\s\S]*?native\.focus\(\{ preventScroll: true \}\)/.test(ui));

// Return target: body (deep link) and in-dialog elements are not
// targets; a removed origin re-resolves, else the view title.
check("body and in-dialog origins are not return targets",
  /origin === document\.body \|\| dialog\.contains\(origin\)\) return null/.test(ui));
check("landing falls back to the view title",
  /const fallback = getView \? \$\(`#\$\{getView\(\)\}-title`\) : null/.test(ui));

// Every reader close path routes through closeDialog.
check("Esc cancel intercepted into closeDialog",
  /dialog\.addEventListener\("cancel", \(event\) => \{\n      event\.preventDefault\(\);\n      closeDialog\(dialog, \{ getView \}\);/.test(ui));
check("close button and outside click use closeDialog",
  /closeDialog\(dialog, \{ getView \}\);\n      outside = false;/.test(ui));
check("docked Esc and Space toggle use closeDialog",
  (appJs.match(/closeDialog\(\$\("#modal"\), \{ getView: \(\) => navigation\.view \}\)/g) || []).length === 2);
check("Back traversal close uses closeDialog",
  /delete \$\("#modal"\)\.dataset\.deferFocusRestore;\n    closeDialog\(\$\("#modal"\), \{ getView \}\);/.test(paperView));
check("author navigation closes without a return landing",
  /closeDialog\(\$\("#modal"\), \{ target: null \}\)/.test(paperView) &&
  /\$\("#search-title"\)\?\.focus\(\{ preventScroll: true \}\)/.test(paperView));
check("no raw reader close remains",
  !/\$\("#modal"\)\.close\(\)/.test(paperView) && !/\$\("#modal"\)\.close\(\)/.test(appJs));

// The close handler's deferred restore is only a safety net for a
// landing destroyed right after close (Back re-render); it never
// refocuses the landed element.
check("deferred restore never refocuses the landed element",
  /if \(document\.activeElement !== target\) target\.focus/.test(ui) &&
  /focus !== dialogReturnTarget\(dialog, origin\)/.test(ui));

// Comparison sequence: the opener stays authoritative (a results
// card is inert under the comparison modal), and the reader is
// modal above comparison even when wide.
check("switching does not re-anchor origin from comparison",
  /if \(switching && !origin && readerFrom !== "comparison"\)/.test(paperView));
check("reader docks only with no modal below",
  /const readerPane = \(\) => wide\.matches && !hasModalBelow\(\$\("#modal"\)\);/.test(paperView) &&
  /export function hasModalBelow\(dialog\)/.test(ui));

// Fragment entry: recorded at open, deferral only when closing
// traverses, fragment target inert during traversal and restored.
check("return fragment recorded at open",
  /readerReturnFragment = location\.hash \? location\.hash\.slice\(1\) : null/.test(paperView));
check("deferral only above a pre-reader entry",
  /if \(readerReturnFragment && readerDepth > 0\) dialog\.dataset\.deferFocusRestore = "true"/.test(paperView));
check("fragment target inert during traversal, restored after",
  /fragmentTarget\.inert = true;/.test(paperView) &&
  /fragmentTarget\.inert = fragmentInert;/.test(paperView));
check("traversal restore repairs only a lost landing",
  /if \(focusLost\(\)\) \{\n        restoreDialogFocus\(dialog, origin, getView, null, \{ force: true \}\);/.test(paperView));

// Form conversion neither jumps out to the opener nor through the
// close button's autofocus on the way back.
check("setDialogPane suppresses native restore and autofocus jump",
  /suppressNativeFocusRestore\(dialog, focusInDialog \? focus : null\)/.test(ui) &&
  /focus\.setAttribute\("autofocus", ""\)/.test(ui));

assert.equal(failed, 0, `${failed} check(s) failed`);
console.log("reader_close_focus: all checks passed");

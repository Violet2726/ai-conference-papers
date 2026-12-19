// Regression: peek (Space) a card, then click-open another card while the
// reader pane is already open, follow a related paper, go back, Esc.
// Focus and visibility must return to the clicked card, not the peeked
// one. Found by the five-scenarios acceptance probe (2026-12-20): the
// opener was only recorded when the dialog was closed, so the peek
// origin survived the click-open.
// Run: node tests/reader_return_origin.test.mjs
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const paperView = readFileSync(join(root, "src", "app", "paper-view.js"), "utf8");
const ui = readFileSync(join(root, "src", "app", "ui.js"), "utf8");

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

// An explicit external opener re-anchors regardless of dialog state;
// in-dialog navigation (no origin) keeps the recorded opener.
check("explicit origin re-anchors readerOrigin",
  /if \(origin\) readerOrigin = origin;\s*\n\s*else if \(!dialog\.open\) readerOrigin = document\.activeElement;/.test(paperView));
check("result origin id not gated on dialog being closed",
  !/const resultOriginId = !dialog\.open/.test(paperView));

// openDialog records the origin before the already-open early return.
const openDialog = ui.slice(ui.indexOf("export function openDialog"));
const body = openDialog.slice(0, openDialog.indexOf("\n}\n"));
check("openDialog records origin before open check",
  body.indexOf("dialogOrigins.set") !== -1 &&
  body.indexOf("dialogOrigins.set") < body.indexOf("if (dialog.open) return;"), body);

// Restored focus must also be visible: history traversal can land on an
// entry whose scroll position leaves the opener off-screen.
check("restore scrolls opener into view when off-screen",
  /rect\.bottom < 0 \|\| rect\.top > innerHeight/.test(ui) &&
  /scrollIntoView\(\{ block: "nearest"/.test(ui));

check("reader traversal force-restores past native close focus",
  /restoreDialogFocus\(dialog, origin, getView, null, \{ force: true \}\)/.test(paperView) &&
  /if \(!force\)/.test(ui));

assert.equal(failed, 0, `${failed} check(s) failed`);
console.log("reader_return_origin: all checks passed");

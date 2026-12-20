// Regression: the paper open in the reader had no current mark in the
// result list — read state only recedes, so after prev/next inside the
// reader the current paper was indistinguishable from papers already
// passed, the docked pane's reflow could push it below the fold, and
// closing returned focus to the first-opened card, not the last read.
// Found by the results-density acceptance probe (2026-12-20).
// Run: node tests/current_paper_card.test.mjs
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const paperView = readFileSync(join(root, "src", "app", "paper-view.js"), "utf8");
const style = readFileSync(join(root, "src", "style.css"), "utf8");

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

// Opening paints the current mark; closing clears it (readerId is null
// by then, and the already-open guard keeps pane/modal conversion from
// clearing a live session).
check("openReader paints current cards",
  /openDialog\(dialog, readerOrigin, resolveOrigin, \{ pane: readerPane\(\) \}\);\s*\n\s*paintCurrentCards\(\);/.test(paperView));
check("close clears current cards",
  /readerId = null;\s*\n\s*paintCurrentCards\(\);/.test(paperView));
check("paint toggles class and aria-current together",
  /classList\.toggle\("is-current", current\)/.test(paperView) &&
  /setAttribute\("aria-current", "true"\)/.test(paperView) &&
  /removeAttribute\("aria-current"\)/.test(paperView));
// A list re-rendered beside the open pane recreates cards; the mark is
// painted at card construction too, not only at open time.
check("paperCard paints current at construction",
  /if \(readerId === paper\.id\) \{\s*\n\s*card\.classList\.add\("is-current"\);/.test(paperView));

// The stream follows the reader: wholly off-screen always revealed,
// partially clipped revealed for peek/prev-next scanning, left alone
// for a click-open the researcher aimed at.
check("reveal distinguishes outside from partial",
  /const outside = rect\.bottom < 0 \|\| rect\.top > innerHeight;/.test(paperView) &&
  /revealCurrentCard\(\{ revealPartial: switching \|\| readerPeek \}\)/.test(paperView));

// Prev/next moves the return target to the paper last read when it has
// a card in a list; an explicit external opener still wins.
check("switching re-anchors return origin to current card",
  /if \(switching && !origin && readerFrom !== \"comparison\"\) \{/.test(paperView) &&
  /candidate\.dataset\.detail === id/.test(paperView));

// Selected visual language matches the rail's current item and outranks
// the read recession, in both densities and forced colors.
check("current card uses selected wash and accent bar",
  /\.card\.is-current \{ background: var\(--selected\); border-color: var\(--accent\); box-shadow: inset 3px 0 var\(--accent\); \}/.test(style));
check("current title is full-strength, hover/focus stay accent",
  /\.card\.is-current \.paper-title a \{ color: var\(--text\); \}/.test(style) &&
  /\.card\.is-current \.paper-title a:hover/.test(style));
check("compact current row pads without shifting text",
  /\[data-results-view="compact"\] \.paper-list \.card\.is-current \{ background: var\(--selected\); box-shadow: inset 3px 0 var\(--accent\); padding-inline: var\(--s2\); margin-inline: calc\(-1 \* var\(--s2\)\); \}/.test(style) &&
  /html:not\(\[data-results-view="compact"\]\) \.workspace:has\(> #modal\[open\]\) \.card/.test(style));
check("forced-colors outlines the current card",
  /\.card\.is-current\) \{ outline: 1px solid Highlight;/.test(style));

assert.equal(failed, 0, `${failed} check(s) failed`);
console.log("current_paper_card: all checks passed");

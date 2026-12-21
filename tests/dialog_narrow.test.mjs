// Regression tests for dialog layout at extreme effective width
// (src/style.css). Run: node tests/dialog_narrow.test.mjs
// Contract: at max-width 20rem (a 320px window at 200% default font
// size is 10rem; 320px at 100% is 20rem) dialogs become near-full-width
// sheets with tightened chrome, and the two-column arrangements that
// assume a wider column stack instead of squeezing — measured before
// this rule, the help dialog's description column collapsed to 0px and
// titles wrapped two characters per line at 320px/200%. The live
// geometry is verified in a real browser; this file guards the wiring.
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

const start = css.indexOf("@container viewport (max-width: 20rem)");
const block = start === -1 ? "" : css.slice(start, css.indexOf("@media (pointer: coarse)", start));
check("20rem dialog rule exists as an effective-width container query", start !== -1);
check("filter apply takes its own row instead of clipping its count label",
  /#drawer-apply \{ flex: 1 1 100%; \}/.test(block));
check("menu panel floor cannot exceed the viewport it must fit in",
  /\.menu-panel \{[^}]*min-width: min\(10rem, calc\(100vw - 2 \* var\(--page-pad\)\)\)/.test(css));
check("dialogs become near-full-width sheets, reader/filter keep theirs",
  /\.dialog:not\(\.reader, \.filter-dialog\) \{ width: calc\(100% - 1rem\);/.test(block), block || "rule not found");
check("chrome padding and close button tighten",
  /\.dialog-content, \.dialog-bar, \.dialog-actions \{ padding-inline: var\(--s3\); \}/.test(block) &&
  /\.dialog-bar \.icon-btn \{ width: 2rem; min-width: 2rem; min-height: 2rem; \}/.test(block));
check("key/description list and venue/year fields stack",
  /\.kv \{ grid-template-columns: minmax\(0, 1fr\);/.test(block) &&
  /\.range-fields \{ grid-template-columns: minmax\(0, 1fr\); \}/.test(block));
check("reader bar stays one row and the context label yields",
  /\.reader-bar, \.reader-bar \.row \{ flex-wrap: nowrap; \}/.test(block) &&
  /#reader-context \{ display: none; \}/.test(block));

process.exitCode = failed ? 1 : 0;

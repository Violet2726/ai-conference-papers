// Regression: continuous reading crossed page boundaries inside the
// reader (its sequence is the whole result set) while the stream stayed
// on the starting page — the current mark vanished, the pager lied, and
// closing returned focus to the first-opened paper instead of the last
// read. A new search completed beside the docked pane likewise left the
// reader claiming a position in the old result set. Found by the
// continuous-workflow acceptance walk (2026-12-20).
// Run: node tests/reader_list_follow.test.mjs
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const paperView = readFileSync(join(root, "src", "app", "paper-view.js"), "utf8");
const search = readFileSync(join(root, "src", "app", "search.js"), "utf8");
const app = readFileSync(join(root, "src", "app.js"), "utf8");

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

// The stream moves to the page holding the paper being read, by
// replace (the reader chain owns Back), without stealing focus.
check("follow moves list page by replace, focus preserved",
  /function followReaderPosition\(position\) \{/.test(search) &&
  /const page = Math\.floor\(position \/ state\.per\) \+ 1;/.test(search) &&
  /requestSearch\(\{ reset: false, url: "replace", preserveFocus: false \}\)/.test(search));
check("follow is a no-op on the current page and outside search",
  /if \(getView\(\) !== "search" \|\| !successfulSearch \|\| position < 0\) return null;/.test(search) &&
  /if \(page === lastPage\.page \|\| page === followPage\) return null;/.test(search));

// Following is keyed to the reader changing paper or the result set
// changing under it — never to list renders, so manual paging beside
// the pane is not yanked back. Reading-list and comparison sequences
// have no result pages to follow.
check("follow keyed to paper change, search sequence only",
  /if \(readerFrom !== "search" \|\| position < 0\) \{ readerFollowPending = false; return; \}/.test(paperView) &&
  /if \(readerFollowedId === readerId && !readerFollowPending\) return;/.test(paperView) &&
  /followReaderPosition\?\.\(position\)\?\.then/.test(paperView));
check("after the page lands, mark, reveal and return anchor move",
  /paintCurrentCards\(\);\s*\n\s*revealCurrentCard\(\{ revealPartial: true \}\);/.test(paperView) &&
  /readerOrigin\.closest\?\.\("#results"\)/.test(paperView));
// Closing traverses to the pre-reader history entry, which predates
// the follow; the page at close is restored over it and focus lands
// on the last-read paper's card.
check("close restores the followed page over the pre-reader entry",
  /const returnPage = readerFrom === "search" \? state\.page : null;/.test(paperView) &&
  /state\.page = returnPage;\s*\n\s*requestSearch\(\{ reset: false, url: "replace", preserveFocus: false \}\)/.test(paperView));
check("close resets follow state",
  /readerFollowedId = null;\s*\n\s*readerFollowPending = false;/.test(paperView));

// A completed search re-anchors the open reader; page-only changes keep
// the anchor, and only a filters/per change owes the stream a follow
// (a scope expansion updating the count must not move the list).
check("search completion notifies the reader anchor",
  /onSearchApplied\?\.\(successfulSearch\);/.test(search) &&
  /onSearchApplied: \(applied\) => paperViews\?\.onSearchApplied\(applied\)/.test(app));
check("re-anchor ignores page-only changes",
  /\[value\.filters, value\.keys, value\.scopeKeys, value\.per\]/.test(paperView) &&
  /if \(identity\(search\) === identity\(readerSearch\)\) return;/.test(paperView));
check("follow owed only when filters or page size changed",
  /readerFollowPending = JSON\.stringify\(\[search\.filters, search\.per\]\) !==/.test(paperView));
check("reader sequence uses the search's frozen noted set, like read ids",
  /corpusFilters\(readerSearch\?\.filters \|\| queryState\(\), readerSearch\?\.readIds, readerSearch\?\.notedIds\)/.test(paperView));

// The list/comparison sequences re-anchor the same way: removing the
// paper being read from the list beside (or inside) the pane used to
// leave the header claiming 第 1 / 2 篇 with prev/next stepping through
// the old set. Membership changes arrive via syncPaperActions, list
// filter changes via the reading-list event; the sequence key makes
// the duplicate signals and no-op renders free.
check("list/comparison sequence changes notify the reader anchor",
  /paperViews\?\.\onSequenceChanged\?\.\(\);/.test(app) &&
  /document\.addEventListener\("acp:reading-list-changed", \(\) => paperViews\?\.\onSequenceChanged\?\.\(\)\);/.test(app));
check("sequence re-anchor is keyed by the sequence itself",
  /function readerSequenceIds\(\) \{/.test(paperView) &&
  /readerSequenceKey = adjacent \? readerFrom \+ ":" \+ adjacent\.join\(","\) : null;/.test(paperView) &&
  /if \(readerFrom \+ ":" \+ adjacent\.join\(","\) === readerSequenceKey\) return;/.test(paperView));
check("sequence re-anchor only for list/comparison readers",
  /function onSequenceChanged\(\) \{\s*\n\s*if \(readerId === null \|\| !\$\("#modal"\)\.open\) return;\s*\n\s*const adjacent = readerSequenceIds\(\);\s*\n\s*if \(!adjacent\) return;/.test(paperView));
check("close resets the sequence anchor",
  /readerNeighbors = \{\};\s*\n\s*readerSequenceKey = null;/.test(paperView));

assert.equal(failed, 0, `${failed} check(s) failed`);
console.log("reader_list_follow: all checks passed");

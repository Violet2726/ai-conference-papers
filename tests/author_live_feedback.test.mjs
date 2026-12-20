// Regression: desktop author typing gave no feedback until blur/Enter
// (input was wired only for the mobile drawer's staged count), so the
// result count, list, chips and URL kept describing the old filter
// while the field showed a name. Measured 2026-12-20 with real data:
// "diffusion" + typed "Jonathan Ho" still showed 1,016 results and no
// author chip 1.2s after typing; the 390px drawer already counted live.
// Desktop typing now previews with the main query's semantics: 250ms
// debounce, first change pushes one history entry, later keystrokes
// replace it, commit (change) ends the session without re-searching a
// value the preview already applied. IME composition never applies a
// half-composed value, and a typed-but-unapplied value cannot resurrect
// after clear/traversal/drawer staging or wipe out under a control sync.
// Run: node tests/author_live_feedback.test.mjs
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const filters = readFileSync(join(root, "src", "app", "filters.js"), "utf8");
const app = readFileSync(join(root, "src", "app.js"), "utf8");

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}
function block(source, start, end) {
  const from = source.indexOf(start);
  assert.notEqual(from, -1, `missing ${start}`);
  const to = end ? source.indexOf(end, from) : source.length;
  assert.notEqual(to, -1, `missing ${end}`);
  return source.slice(from, to);
}

// Input is no longer drawer-only: staged typing counts, desktop typing
// schedules a preview; composition input never applies.
const input = block(filters, '"#f-author").addEventListener("input"', '"#f-author").addEventListener("compositionstart"');
check("desktop input schedules author preview, drawer input stages count",
  /if \(event\.isComposing\) return;/.test(input) &&
  /staged\.author = value;/.test(input) &&
  /scheduleDrawerCount\(\)/.test(input) &&
  /else scheduleAuthorPreview\(value\);/.test(input), input);
check("composition start cancels pending, end reschedules full value",
  /compositionstart", \(\) => cancelPendingAuthor\(\)/.test(filters) &&
  /compositionend"[\s\S]*?else scheduleAuthorPreview\(value\);/.test(filters));

// Preview application: debounced, deduped against the applied value,
// one pushed entry then replaces (shared preview flag with the query).
const apply = block(filters, "function applyAuthorPreview()", "function scheduleAuthorPreview");
check("preview dedupes and uses push-then-replace history",
  /value === state\.author\) return;/.test(apply) &&
  /getPreview\(\) \? "replace" : "push"/.test(apply) &&
  /setPreview\(true\);/.test(apply), apply);
check("preview debounce is 250ms like the main query",
  /authorTimer = setTimeout\(applyAuthorPreview, 250\);/.test(filters));

// Commit applies an uncaught-up value once and ends the session; a
// value the preview already applied is not searched again on blur.
const change = block(filters, '"#f-author").addEventListener("change"', '"#f-author").addEventListener("input"');
check("commit dedupes, applies pending value, ends preview session",
  /cancelPendingAuthor\(\);/.test(change) &&
  /if \(value !== state\.author\)/.test(change) &&
  /setPreview\(false\);/.test(change), change);

// Pending typed text lifecycle: another filter absorbs it into the same
// search, an explicit author change or clear replaces/discards it, and
// traversal/view switches cancel it before it can resurrect.
const update = block(filters, "function updateFilter(key, value)", "function applyAuthorPreview");
check("other filter absorbs pending author, author change discards it",
  /if \(key === "author"\) cancelPendingAuthor\(\);/.test(update) &&
  /state\.author = pendingAuthor; cancelPendingAuthor\(\);/.test(update), update);
check("clear filters discards pending author",
  /function clearFilters\(\) \{\s*\n\s*cancelPendingAuthor\(\);/.test(filters));
check("traversal and view switch cancel pending author",
  (app.match(/filtersUI\.clearPendingAuthor\(\);/g) || []).length >= 2 &&
  /clearPendingAuthor: cancelPendingAuthor,/.test(filters));

// A control sync re-asserting the base value cannot wipe in-flight
// typing; an externally set author (link/traversal) supersedes it.
const sync = block(filters, "function syncFilterControls()", "function updateFilter");
check("sync preserves in-flight typing, external author wins",
  /current\.author !== pendingAuthorBase\) cancelPendingAuthor\(\);/.test(sync) &&
  /pendingAuthor === null\) \$\("#f-author"\)\.value = current\.author;/.test(sync), sync);

// Drawer staging adopts the typed text it displays, so its live count
// and apply action describe the same author value.
check("drawer adopts typed author into staged state",
  /cancelPendingAuthor\(\);\s*\n\s*staged = takeFilters\(\);[\s\S]*?staged\.author = \$\("#f-author"\)\.value\.trim\(\);/.test(filters));

// The preview flag is the shared one, not a second history session.
check("filters share the query preview flag",
  /getPreview: \(\) => previewEntry,/.test(app) &&
  /setPreview: \(value\) => \{ previewEntry = value; \},/.test(app));

assert.equal(failed, 0, `${failed} check(s) failed`);
console.log("author_live_feedback: all checks passed");

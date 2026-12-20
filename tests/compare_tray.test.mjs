// The compare tray is a global anchor: the selection is assembled across
// searches, the reading list and browse, and the tray follows the user
// between views. Its "本页 N 篇" segment counts selected papers on the
// current results page, which only exists in the search view. Counting
// the hidden results DOM from the reading list reported "本页 0 篇"
// while the selected papers sat visible in the list, so the segment is
// scoped to search and the tray re-derives on every view change.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const comparison = readFileSync(join(ROOT, "src/app/comparison.js"), "utf-8");
const navigation = readFileSync(join(ROOT, "src/app/navigation.js"), "utf-8");
const css = readFileSync(join(ROOT, "src/style.css"), "utf-8");

test("on-this-page count is derived only in the search view", () => {
  assert.match(comparison, /getView\?\.\(\) === "search"\s*\?\s*\$\$\("#results \.card"\)/);
  assert.match(comparison, /onPage !== null \? ` · 本页 \$\{onPage\} 篇` : ""/);
});

test("view changes refresh the tray statement", () => {
  assert.match(navigation, /dispatchEvent\(new CustomEvent\("acp:view-changed"/);
  assert.match(comparison, /addEventListener\("acp:view-changed", \(\) => renderTray\(\)\)/);
});

test("tray count never collapses into a per-character column", () => {
  const rule = css.match(/\.compare-tray > span \{([^}]*)\}/)[1];
  assert.match(rule, /white-space:\s*nowrap/);
});

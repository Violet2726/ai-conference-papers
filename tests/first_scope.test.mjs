// First-visit scope cognition: a top-bar search auto-loads one starter
// edition (NeurIPS 2026, 9,002 of 97,155 papers), so the results must
// name that partial scope next to the count and offer the widening step
// where the results are — not behind the muted scope label's dialog, and
// not in the phone overflow menu. The expand label carries the remaining
// editions and download cost, disclosed before the click like every
// other load; only when the whole library is already on the machine
// does the same button clear the scope instead.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const html = readFileSync(join(root, "index.html"), "utf8");
const catalog = readFileSync(join(root, "src/app/catalog.js"), "utf8");
const catalogView = readFileSync(join(root, "src/app/catalog-view.js"), "utf8");
const search = readFileSync(join(root, "src/app/search.js"), "utf8");
const filters = readFileSync(join(root, "src/app/filters.js"), "utf8");
const css = readFileSync(join(root, "src/style.css"), "utf8");

// The scope qualifies the count: it follows the count in the summary,
// ahead of the freshness line that used to separate them.
const summary = html.slice(html.indexOf('<div class="result-summary">'));
assert.ok(summary.indexOf('id="result-count"') < summary.indexOf('id="result-scope"'));
assert.ok(summary.indexOf('id="result-scope"') < summary.indexOf('id="result-freshness"'));
assert.match(css, /\.result-scope \{ color: var\(--secondary\);/);

// The range action stays in the navigation row at every width; nothing
// relocates it into the overflow menu on narrow screens.
assert.ok(!filters.includes("placeRangeAction"));
assert.ok(!filters.includes('menu.append(action)'));

// While editions remain unloaded the button is the expand step, with the
// remaining count and cost; afterwards it clears the scope.
assert.match(catalogView, /扩大到全库检索（再载入 \$\{remaining\.length\} 届/);
assert.match(catalogView, /remainingBytes === null \? "" : ` · 约 \$\{formatBytes\(remainingBytes\)\}`/);
assert.match(catalogView, /rangeAction\.textContent = "在全部已加载论文中检索"/);
assert.match(search, /catalog\.loaded\.size < catalog\.entries\.length\) \{\s*catalog\.loadAll\(\)/);

// One whole-library path serves the dialog button and the expand action.
assert.match(catalog, /function loadAll\(\) \{/);
assert.match(catalog, /\$\("#load-all-btn"\)\.onclick = loadAll;/);

// The starter edition is named against the whole library on the start
// panel, so its paper count cannot read as the corpus size.
assert.match(catalogView, /（全库 \$\{fmt\(catalog\.manifest\.totals\.papers\)\} 篇）/);

console.log("first-scope checks passed");

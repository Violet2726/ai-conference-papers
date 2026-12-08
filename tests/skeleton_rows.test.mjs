// Regression tests for the search skeleton rows (§3.4 loading state).
// Run: node tests/skeleton_rows.test.mjs  (from the repo root; no framework, no browser)
// The skeleton must match the real result-row layout (title line + metadata
// line + two abstract lines), not a single centred block: five rows, each
// reusing .card for geometry so results replacing the skeleton do not shift
// the page, with line heights built from the same token products as the
// real card so the text-size preference scales both together. This guards:
//   - exactly five .skeleton-row divs in #search-skeleton, each carrying
//     the .card class and six segments in order (title, authors, meta,
//     abstract x2, actions row with two button bars);
//   - the row is a grid (spans are block-level, heights apply);
//   - span heights are token products, not literals: title
//     calc(var(--card-title) * var(--leading-title)), meta
//     calc(var(--sm) * var(--leading-body)), abstract
//     calc(var(--base) * var(--leading-body)); the authors line is 1.5rem
//     because .author-link sets that min-height, and the actions bars use
//     the .btn content height (text line + .42rem padding each side + 1px
//     borders) because that beats min-height var(--card-action) in both
//     densities, so the skeleton matches the real buttons in both;
//   - the vertical rhythm mirrors the card: authors margin-top var(--s1)
//     (as .authors), meta margin-top var(--s2) (as .paper-meta), first
//     abstract margin-top var(--s3) (as .paper-abstract), second abstract
//     line continuous (margin-top 0), actions margin-top var(--s2) (as
//     .card-actions);
//   - the container adds no padding or gap between rows, so the rows'
//     separators run uninterrupted exactly like .card separators;
//   - .card itself still defines the padding and border the rows rely on.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const html = readFileSync(join(root, "index.html"), "utf8");
const css = readFileSync(join(root, "src", "style.css"), "utf8");

let failed = 0;
let total = 0;
function check(name, ok, detail = "") {
  total++;
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

// --- block extraction (brace matching) -----------------------------------
function extractBlock(text, start) {
  const open = text.indexOf("{", start);
  let depth = 0;
  for (let i = open; i < text.length; i++) {
    if (text[i] === "{") depth++;
    else if (text[i] === "}") { depth--; if (!depth) return { body: text.slice(open + 1, i), end: i + 1 }; }
  }
  throw new Error("unbalanced braces");
}
function ruleBody(selector) {
  // Anchor on a line start so "[data-density=...] .card {" does not shadow ".card {".
  const start = css.search(new RegExp(`^${selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")} \\{`, "m"));
  if (start === -1) return null;
  return extractBlock(css, start).body;
}
function declaration(body, property) {
  if (body === null) return null;
  const match = body.match(new RegExp(`${property}\\s*:\\s*([^;]+);`));
  return match ? match[1].trim() : null;
}

// --- HTML: five rows, each a .card with six segments in order -----------
const rows = [...html.matchAll(/<div class="card skeleton-row">([\s\S]*?)<\/div><\/div>/g)];
check("five skeleton rows", rows.length === 5, `found ${rows.length}`);
check("rows live inside #search-skeleton",
  rows.length === 5 &&
  html.indexOf('id="search-skeleton"') < rows[0].index &&
  rows[4].index + rows[4][0].length < html.indexOf('id="results"'));
const segmentPattern = /<(span|div) class="(skeleton-title|skeleton-authors|skeleton-meta|skeleton-abstract|skeleton-actions)">/g;
const rowShapes = rows.map((row) => [...row[1].matchAll(segmentPattern)].map((m) => m[2]));
const expectedShape = ["skeleton-title", "skeleton-authors", "skeleton-meta",
  "skeleton-abstract", "skeleton-abstract", "skeleton-actions"];
check("each row has title, authors, meta, abstract, abstract, actions in order",
  rowShapes.length === 5 && rowShapes.every((shape) =>
    shape.length === 6 && shape.every((segment, i) => segment === expectedShape[i])),
  JSON.stringify(rowShapes));
check("each actions row has two button bars",
  rows.length === 5 && rows.every((row) => {
    const actions = row[1].match(/<div class="skeleton-actions">([\s\S]*)$/)?.[1] ?? "";
    return (actions.match(/<span><\/span>/g) ?? []).length === 2;
  }));

// --- CSS: heights are token products, rhythm mirrors the card -------------
check("skeleton row is a grid", declaration(ruleBody(".skeleton-row"), "display") === "grid");
check("title height is card-title x leading-title",
  declaration(ruleBody(".skeleton-title"), "height") === "calc(var(--card-title) * var(--leading-title))",
  declaration(ruleBody(".skeleton-title"), "height"));
check("meta height is sm x leading-body",
  declaration(ruleBody(".skeleton-meta"), "height") === "calc(var(--sm) * var(--leading-body))",
  declaration(ruleBody(".skeleton-meta"), "height"));
check("authors height is 1.5rem (mirrors .author-link min-height)",
  declaration(ruleBody(".skeleton-authors"), "height") === "1.5rem",
  declaration(ruleBody(".skeleton-authors"), "height"));
check("authors margin-top matches .authors (var(--s1) = .25rem)",
  declaration(ruleBody(".skeleton-authors"), "margin-top") === "var(--s1)");
check("abstract height is base x leading-body",
  declaration(ruleBody(".skeleton-abstract"), "height") === "calc(var(--base) * var(--leading-body))",
  declaration(ruleBody(".skeleton-abstract"), "height"));
check("meta margin-top matches .paper-meta (var(--s2))",
  declaration(ruleBody(".skeleton-meta"), "margin-top") === "var(--s2)");
check("first abstract margin-top matches .paper-abstract (var(--s3))",
  declaration(ruleBody(".skeleton-abstract"), "margin-top") === "var(--s3)");
check("second abstract line is continuous (margin-top 0)",
  declaration(ruleBody(".skeleton-abstract + .skeleton-abstract"), "margin-top") === "0");
check("actions row mirrors .card-actions (flex, space-between, margin-top s2)",
  declaration(ruleBody(".skeleton-actions"), "display") === "flex" &&
  declaration(ruleBody(".skeleton-actions"), "justify-content") === "space-between" &&
  declaration(ruleBody(".skeleton-actions"), "margin-top") === "var(--s2)",
  JSON.stringify({
    display: declaration(ruleBody(".skeleton-actions"), "display"),
    justify: declaration(ruleBody(".skeleton-actions"), "justify-content"),
    margin: declaration(ruleBody(".skeleton-actions"), "margin-top"),
  }));
check("actions bars are the .btn content height",
  declaration(ruleBody(".skeleton-actions span"), "height") === "calc(var(--sm) * var(--leading-body) + .84rem + 2px)",
  declaration(ruleBody(".skeleton-actions span"), "height"));
check("no literal rem height in skeleton spans",
  [".skeleton-title", ".skeleton-meta", ".skeleton-abstract"].every((selector) => {
    const height = declaration(ruleBody(selector), "height");
    return height && !height.includes("rem");
  }));

// --- CSS: container adds no padding or gap between rows -------------------
const containerBody = ruleBody(".search-skeleton");
check("skeleton container has no padding",
  declaration(containerBody, "padding") === null, declaration(containerBody, "padding"));
check("skeleton container has no gap",
  declaration(containerBody, "gap") === null, declaration(containerBody, "gap"));

// --- CSS: .card still defines the geometry the rows rely on --------------
const cardBody = ruleBody(".card");
check(".card padding is s5 top / s3 bottom",
  declaration(cardBody, "padding") === "var(--s5) 0 var(--s3)",
  declaration(cardBody, "padding"));
check(".card has bottom separator",
  declaration(cardBody, "border-bottom") === "1px solid var(--line)",
  declaration(cardBody, "border-bottom"));
check(".card first child has top separator",
  declaration(ruleBody(".card:first-child"), "border-top") === "1px solid var(--line)");

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log(`${total} passed`);
assert.equal(failed, 0);

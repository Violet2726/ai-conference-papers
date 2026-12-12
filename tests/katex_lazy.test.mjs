// KaTeX lazy-load contract: index.html ships no KaTeX script or stylesheet
// (the stylesheet was render-blocking), the renderer loads on data-load
// intent with a render-time safety net, and math rendered before it arrives
// carries a [data-math] placeholder that upgrades in place. In Node (no
// document) renderRichText keeps the exact plain-text fallback.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { renderRichText } from "../src/paper-format.js";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const read = (path) => readFileSync(join(ROOT, path), "utf-8");

test("index.html loads no KaTeX up front", () => {
  const html = read("index.html");
  assert.ok(!html.includes("vendor/katex"), "KaTeX must not be in the first load");
});

test("the lazy loader fetches script and stylesheet together and settles placeholders", () => {
  const format = read("src/paper-format.js");
  assert.ok(format.includes("export function ensureMathRenderer()"));
  assert.ok(format.includes("../vendor/katex/katex.min.js"));
  assert.ok(format.includes("../vendor/katex/katex.min.css"));
  assert.ok(format.includes('document.querySelectorAll("[data-math]")'));
  assert.ok(format.includes("data-math="), "early math renders a placeholder");
});

test("data loading is the intent trigger", () => {
  const catalog = read("src/app/catalog.js");
  assert.ok(catalog.includes('import { ensureMathRenderer } from "../paper-format.js"'));
  const startBatch = catalog.slice(catalog.indexOf("function startBatch"));
  assert.ok(startBatch.slice(0, 400).includes("ensureMathRenderer()"));
});

test("without a document, math falls back to exact plain text", () => {
  assert.equal(renderRichText("$\\alpha$Depth", ""), "αDepth");
  assert.equal(renderRichText("a $x_1$ b", ""), "a x₁ b");
});

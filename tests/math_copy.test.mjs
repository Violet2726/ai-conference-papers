// Math copy contract: KaTeX htmlAndMathml puts each formula in the DOM
// twice (MathML + glyph spans), so native copy pastes it twice. The copy
// interceptor rewrites only selections containing rendered math, swapping
// each formula for cleanLatex plain text; the browser fixture
// (check_math_copy_plain_text) proves the clipboard result end to end.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { cleanLatex } from "../src/paper-format.js";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const read = (path) => readFileSync(join(ROOT, path), "utf-8");

test("the copy interceptor only rewrites math-bearing selections", () => {
  const format = read("src/paper-format.js");
  assert.ok(format.includes("export function installMathCopy()"));
  assert.ok(format.includes('document.addEventListener("copy"'));
  assert.ok(format.includes('closest(".katex")'));
  assert.ok(format.includes('querySelector("annotation")'),
    "formula source comes from the KaTeX annotation");
  assert.ok(format.includes("cleanLatex(source, true)"));
  assert.ok(format.includes("selection.rangeCount !== 1"),
    "multi-range selections stay native");
});

test("the composition root installs the interceptor", () => {
  const app = read("src/app.js");
  assert.ok(app.includes("installMathCopy"));
  assert.ok(app.includes("installMathCopy();"));
});

test("copied formula text is the readable plain form", () => {
  assert.equal(cleanLatex(String.raw`\&`, true), "&");
  assert.equal(cleanLatex(String.raw`\alpha`, true), "α");
  assert.equal(cleanLatex(String.raw`\frac{a}{b} + x_i^2`, true), "a/b + x_i²");
});

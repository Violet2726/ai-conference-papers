// Regression tests for cleanLatex() plain-text fallback (paper-format.js).
// Run: node tests/clean_latex.test.mjs  (from the repo root; no framework, no browser)
// These guard the P0-1 class of bug: the fallback must never silently rewrite
// scientific meaning — negations must stay negations, sub/superscripts must
// keep their structure, environment names must never leak into the text.
import { strict as assert } from "node:assert";
import { cleanLatex, renderRichText } from "../src/paper-format.js";

const cases = [
  ["a \\ne b", "a ≠ b"],
  ["x \\notin X", "x ∉ X"],
  ["x_i + y_{ij}", "x_i + yᵢⱼ"],
  ["\\begin{aligned}a\\end{aligned}", "a"],
  ["\\frac{a}{b}", "a/b"],
  ["\\sqrt{x}", "√x"],
  ["a \\le b \\ge c", "a ≤ b ≥ c"],
  ["\\forall x \\exists y", "∀ x ∃ y"],
  ["A \\subseteq B", "A ⊆ B"],
  ["x^2 + y^{10}", "x² + y¹⁰"],
  ["e^{i\\pi}", "e^iπ"],
  ["a \\approx b \\equiv c", "a ≈ b ≡ c"],
  ["\\alpha \\in \\mathbb{R}", "α ∈ R"],
  ["x \\to y", "x → y"],
  ["\\sin x + \\cos y", "sin x + cos y"],
  ["\\lim_{x\\to 0} f(x)", "lim_x→ 0 f(x)"],
  ["\\alphaX", "αX"],
  ["\\mathcal{A}", "A"],
  ["\\limsup_{n} x", "lim supₙ x"],
];

let failed = 0;
for (const [input, expected] of cases) {
  const actual = cleanLatex(input);
  if (actual === expected) console.log(`ok   ${JSON.stringify(input)}`);
  else { failed++; console.log(`FAIL ${JSON.stringify(input)}\n     expected: ${JSON.stringify(expected)}\n     actual:   ${JSON.stringify(actual)}`); }
}
for (const [input, expected] of [
  ["$a \\ne b$", "a ≠ b"],
  ["$\\ell_2$", "ℓ₂"],
  ["\\\\alphaX", "αX"],
  ["$a \\not\\in b$", "a ¬∈ b"],
]) {
  const actual = renderRichText(input, "");
  if (actual === expected) console.log(`ok   renderRichText ${JSON.stringify(input)}`);
  else { failed++; console.log(`FAIL renderRichText ${JSON.stringify(input)}\n     expected: ${JSON.stringify(expected)}\n     actual:   ${JSON.stringify(actual)}`); }
}
const ferom = renderRichText("\\texttt{FEROM}", "");
if (ferom.includes("FEROM")) console.log("ok   renderRichText \\texttt{FEROM}");
else { failed++; console.log(`FAIL renderRichText \\texttt{FEROM}: ${JSON.stringify(ferom)}`); }
assert.equal(failed, 0, `${failed} case(s) failed`);
console.log("all cleanLatex cases passed");

// Regression tests for translateCjkQuery() (corpus.js).
// Run: node tests/cjk_translation.test.mjs  (from the repo root; no framework, no browser)
// These guard the P0-3 segmentation half: a Chinese query is split with
// Intl.Segmenter at word granularity, every Chinese word is translated
// through the known topic labels only, and English words or years pass
// through as typed. Any Chinese word without a known label makes the whole
// translation null — the empty state then shows only the generic guidance
// instead of an invented translation.
import { strict as assert } from "node:assert";
import { translateCjkQuery } from "../src/corpus.js";

const LABELS = new Map([
  ["扩散模型", "diffusion"],
  ["检索增强生成", "retrieval augmented generation"],
  ["多智能体辩论", "multi-agent debate"],
  ["长上下文", "long context"],
]);

const cases = [
  // Exact labels, the previous behaviour.
  ["扩散模型", "diffusion"],
  ["检索增强生成", "retrieval augmented generation"],
  ["多智能体辩论", "multi-agent debate"],
  ["长上下文", "long context"],
  // A label may span several Segmenter words; mixed queries compose.
  ["扩散模型 2024", "diffusion 2024"],
  ["扩散模型 transformer", "diffusion transformer"],
  ["多智能体辩论 2026", "multi-agent debate 2026"],
  ["长上下文 debate", "long context debate"],
  ["扩散模型transformer", "diffusion transformer"],
  ["扩散模型，2024", "diffusion 2024"],
  // An unmapped Chinese word blocks the whole translation.
  ["大语言模型", null],
  ["大语言模型 debate", null],
  ["扩散模型和长上下文", null],
  ["扩散模型的东西", null],
  // No CJK at all: nothing to translate.
  ["diffusion", null],
  ["diffusion 2024", null],
  ["", null],
  ["   ", null],
  // Longest match wins when a shorter label is a prefix of a longer one.
  ["长上下文", "long context"],
];

let failed = 0;
for (const [input, expected] of cases) {
  const actual = translateCjkQuery(input, LABELS);
  if (actual === expected) console.log(`ok   ${JSON.stringify(input)} -> ${JSON.stringify(actual)}`);
  else { failed++; console.log(`FAIL ${JSON.stringify(input)}\n     expected: ${JSON.stringify(expected)}\n     actual:   ${JSON.stringify(actual)}`); }
}
// A shorter label must not shadow a longer one starting at the same word.
const shadowed = translateCjkQuery("扩散模型", new Map([["扩散", "diffuse"], ["扩散模型", "diffusion"]]));
if (shadowed === "diffusion") console.log(`ok   longest match wins -> ${JSON.stringify(shadowed)}`);
else { failed++; console.log(`FAIL longest match\n     expected: "diffusion"\n     actual:   ${JSON.stringify(shadowed)}`); }
if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log(`${cases.length + 1} passed`);
assert.equal(failed, 0);

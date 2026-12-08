// Regression tests for queryHasCjk() (corpus.js).
// Run: node tests/cjk_guidance.test.mjs  (from the repo root; no framework, no browser)
// These guard the P0-3 guidance: a query containing CJK characters can never
// match the English-only corpus, so the empty state must explain that instead
// of leaving the user at a bare zero. Detection is script-based, not a
// hand-maintained word list, so any CJK input is covered.
import { strict as assert } from "node:assert";
import { queryHasCjk } from "../src/corpus.js";

const cases = [
  ["扩散模型", true],
  ["多智能体辩论", true],
  ["多智能体 debate", true],
  ["大语言模型", true],
  ["モデル", true],
  ["한글", true],
  ["diffusion", false],
  ["multi-agent debate", false],
  ["Müller", false],
  ["gpt-4", false],
  ["123", false],
  ["", false],
  ["   ", false],
  ["!!!", false],
];

let failed = 0;
for (const [input, expected] of cases) {
  const actual = queryHasCjk(input);
  if (actual === expected) console.log(`ok   ${JSON.stringify(input)} -> ${actual}`);
  else { failed++; console.log(`FAIL ${JSON.stringify(input)}\n     expected: ${expected}\n     actual:   ${actual}`); }
}
if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log(`${cases.length} passed`);
assert.equal(failed, 0);

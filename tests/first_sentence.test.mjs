import { strict as assert } from "node:assert";
import { test } from "node:test";
import { firstSentence } from "../src/paper-format.js";

test("first abstract sentence ignores abbreviations, decimals and initials", () => {
  assert.equal(
    firstSentence("Few-step sampling sharpens the tension. At low NFE (e.g., 4 steps), Smith et al. compare 3.5 points."),
    "Few-step sampling sharpens the tension.",
  );
  assert.equal(firstSentence("J. R. Smith et al. show gains. Results follow."),
    "J. R. Smith et al. show gains.");
});

test("a sentence ending in an acronym still ends", () => {
  assert.equal(firstSentence("We study AI. The model improves."), "We study AI.");
});

test("math spans and punctuation inside them stay in the first sentence", () => {
  assert.equal(
    firstSentence(String.raw`We minimize $$\sum_i x_i. \text{Then stop}$$ and report. Done now.`),
    String.raw`We minimize $$\sum_i x_i. \text{Then stop}$$ and report.`,
  );
  assert.equal(
    firstSentence(String.raw`The bound \[a = 1.5. b\] holds. Next.`),
    String.raw`The bound \[a = 1.5. b\] holds.`,
  );
});

test("Chinese terminators work without spaces and semicolons stay in the sentence", () => {
  assert.equal(firstSentence("扩散模型已成为主导范式。本文提出新框架！"), "扩散模型已成为主导范式。");
  assert.equal(firstSentence("效果如何？实验表明有效；且可叠加。"), "效果如何？");
});

test("single-sentence fragments and empty abstracts pass through", () => {
  assert.equal(firstSentence("No terminator fragment"), "No terminator fragment");
  assert.equal(firstSentence(""), "");
  assert.equal(firstSentence(null), "");
});

test("a paragraph break does not absorb the next abstract sentence", () => {
  assert.equal(firstSentence("The first paragraph ends here.\n\nA second paragraph follows."),
    "The first paragraph ends here.");
});

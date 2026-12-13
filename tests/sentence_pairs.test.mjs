// Sentence splitting + pairing for the reader's 对照 view
// (src/paper-format.js). Contract: pairing happens only when the
// translation splits into exactly as many sentences as the original;
// abbreviations, decimals, initials and math spans never split a
// sentence, so each paired sentence typesets on its own.
import { strict as assert } from "node:assert";
import { test } from "node:test";
import { pairedSentences, splitSentences } from "../src/paper-format.js";

test("english sentences split on terminators, not abbreviations or decimals", () => {
  assert.deepEqual(
    splitSentences("Few-step sampling sharpens the tension. At low NFE (e.g., 4 steps), ODE and SDE differ. We gain 3.5 points. Smith et al. agree."),
    ["Few-step sampling sharpens the tension.",
     "At low NFE (e.g., 4 steps), ODE and SDE differ.",
     "We gain 3.5 points.",
     "Smith et al. agree."]);
});

test("math spans are never split", () => {
  assert.deepEqual(
    splitSentences("The covariance $Q$, which sets the level, matters. With $p = 0.05$ it holds. Next."),
    ["The covariance $Q$, which sets the level, matters.",
     "With $p = 0.05$ it holds.",
     "Next."]);
  assert.deepEqual(
    splitSentences(String.raw`We use \(x = 1.5\) here. Done.`),
    [String.raw`We use \(x = 1.5\) here.`, "Done."]);
});

test("display math is one span; periods inside $$…$$ never split", () => {
  assert.deepEqual(
    splitSentences(String.raw`We minimize $$\sum_i x_i. \text{Then stop}$$ and report. Done now.`),
    [String.raw`We minimize $$\sum_i x_i. \text{Then stop}$$ and report.`, "Done now."]);
  assert.deepEqual(
    splitSentences(String.raw`The bound \[a = 1.5. b\] holds. Next.`),
    [String.raw`The bound \[a = 1.5. b\] holds.`, "Next."]);
});

test("a sentence ending in a capitalized word or acronym still ends", () => {
  assert.deepEqual(
    splitSentences("We study AI. The model improves. It runs on GPU. Results follow."),
    ["We study AI.", "The model improves.", "It runs on GPU.", "Results follow."]);
  // A lone capital remains an initial, not a sentence end.
  assert.deepEqual(
    splitSentences("J. R. Smith et al. show gains. Results follow."),
    ["J. R. Smith et al. show gains.", "Results follow."]);
});

test("chinese terminators need no following space; semicolons do not split", () => {
  assert.deepEqual(
    splitSentences("扩散模型已成为主导范式。本文提出新框架！效果如何？实验表明有效；且可叠加。"),
    ["扩散模型已成为主导范式。", "本文提出新框架！", "效果如何？", "实验表明有效；且可叠加。"]);
});

test("paragraph breaks and fragments", () => {
  assert.deepEqual(splitSentences("First para ends here.\n\nSecond para starts. And continues."),
    ["First para ends here.", "Second para starts.", "And continues."]);
  assert.deepEqual(splitSentences("No terminator fragment"), ["No terminator fragment"]);
  assert.deepEqual(splitSentences(""), []);
  assert.deepEqual(splitSentences(null), []);
});

test("pairing requires equal counts of at least two", () => {
  assert.deepEqual(pairedSentences("第一句。第二句。", "First one. Second one."),
    [["第一句。", "First one."], ["第二句。", "Second one."]]);
  // Model merged two sentences into one: no pairing, stacked blocks instead.
  assert.equal(pairedSentences("合并后的一句。", "First one. Second one."), null);
  assert.equal(pairedSentences("第一句。第二句。第三句。", "First one. Second one."), null);
  assert.equal(pairedSentences("只有一句。", "Only one."), null);
});

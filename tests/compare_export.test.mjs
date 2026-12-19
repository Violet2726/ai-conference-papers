// The comparison export's 摘要首句 row must hold a whole first sentence.
// A naive ". " split truncated real abstracts at abbreviations —
// "(e.g., videos, …)" exported as "… processes (e.g." — presenting a
// fragment as the paper's opening claim.
// Run: node tests/compare_export.test.mjs (from the repo root)
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { firstSentence } from "../src/paper-format.js";

test("abbreviations do not end the first sentence", () => {
  assert.equal(
    firstSentence("Generative modeling processes (e.g., videos, weather forecasts) conditioned on partial observations. We propose a bridge."),
    "Generative modeling processes (e.g., videos, weather forecasts) conditioned on partial observations.");
  assert.equal(
    firstSentence("Smith et al. show that debate helps. We replicate the result."),
    "Smith et al. show that debate helps.");
  assert.equal(
    firstSentence("Models trained in the U.S. generalize poorly. We study why."),
    "Models trained in the U.S. generalize poorly.");
  assert.equal(
    firstSentence("As shown in Fig. 1, accuracy rises. It then plateaus."),
    "As shown in Fig. 1, accuracy rises.");
});

test("closing quotes and decimals stay inside the sentence", () => {
  assert.equal(
    firstSentence('After learning "$A$ is $B$," they fail on "$B$ is $A$." Masked diffusion differs.'),
    'After learning "$A$ is $B$," they fail on "$B$ is $A$."');
  assert.equal(
    firstSentence("We improve accuracy by 3.5 points. The gain holds."),
    "We improve accuracy by 3.5 points.");
  assert.equal(
    firstSentence("J. Smith proposed the method. It works."),
    "J. Smith proposed the method.");
});

test("plain, single-sentence and empty abstracts pass through", () => {
  assert.equal(firstSentence("Diffusion models generate images. They denoise."),
    "Diffusion models generate images.");
  assert.equal(firstSentence("How do models generalize? We answer."),
    "How do models generalize?");
  assert.equal(firstSentence("One sentence only"), "One sentence only");
  assert.equal(firstSentence(""), "");
  assert.equal(firstSentence(null), "");
});

test("comparison export uses firstSentence and screen-identical fields", () => {
  const comparison = readFileSync(new URL("../src/app/comparison.js", import.meta.url), "utf8");
  assert.ok(comparison.includes("firstSentence(paper.abstract)"), "摘要首句 must use firstSentence");
  assert.ok(!comparison.includes("split(/(?<=[.!?])"), "naive sentence split must not return");
  assert.ok(comparison.includes("displayCategoryValue(values(paper, field))"),
    "exported fields must match the screen (topic arrow hierarchy)");
});

test("five comparison columns fit the dialog instead of hiding two papers", () => {
  const css = readFileSync(new URL("../src/style.css", import.meta.url), "utf8");
  const table = css.match(/\.compare-table \{([^}]*)\}/)[1];
  assert.ok(table.includes("--paper-col: 15rem"), table);
  assert.ok(!table.includes("28vw"), "column floor must not scale past the dialog");
});

test("summary translations are never evicted to make room", () => {
  const translation = readFileSync(new URL("../src/app/translation.js", import.meta.url), "utf8")
    + readFileSync(new URL("../src/app/summary-cache.js", import.meta.url), "utf8")
    + readFileSync(new URL("../src/app/summary-translation.js", import.meta.url), "utf8");
  assert.ok(!translation.includes("SUMMARY_TRANSLATION_LIMIT"), "no eviction bound may return");
  assert.ok(!translation.includes("slice(0, 80)"), "silent 80-paper eviction must not return");
  assert.ok(!translation.includes("已被移除"), "eviction announcement must not return");
});

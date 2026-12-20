// tokenTexts is the strings-only fast path used when indexing a shard;
// it must stay token-for-token identical to searchTokens' texts, including
// Unicode lowercasing at token boundaries (final sigma) and NFKC folding.
import { strict as assert } from "node:assert";
import { test } from "node:test";
import { searchTokens, tokenTexts } from "../src/corpus.js";

const cases = [
  "Diffusion Models for Image Generation",
  "ΟΣ'Α final sigma at a token boundary",
  "İstanbul ﬁle ＦＵＬＬＷＩＤＴＨ ①②",
  "$\\alpha$Depth: Learning Scene-Understanding",
  "naïve café — co-occurrence, 3DGS & NeRF++",
  "β-VAE, $\\varepsilon$-greedy, ΔΔG, μLM, θ̄, λόγος",
  "C++ and C# and F#, C/C++, C++17, plain C",
  "",
  null,
  undefined,
  "!!! --- ...",
];

test("tokenTexts matches searchTokens texts", () => {
  for (const input of cases) {
    assert.deepEqual(
      tokenTexts(input),
      searchTokens(input).map((token) => token.text),
      JSON.stringify(input),
    );
  }
});

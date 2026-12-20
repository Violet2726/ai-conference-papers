// Tokenizer fidelity: notation copied from a paper must search as the
// same term the paper was indexed under. "β-VAE" used to miss every
// "$\beta$-VAE" title (the symbol and the name were different tokens),
// and "C++"/"C#" collapsed to the bare letter "c", matching thousands
// of papers with a standalone c. One tokenizer serves index, query and
// highlighting, so these equivalences hold in both directions.
import { strict as assert } from "node:assert";
import { test } from "node:test";
import {
  SEARCH_FIELDS, parseSearchQuery, queryExclusions, scorePaper,
  searchTokens, stemSearchWord, tokenTexts,
} from "../src/corpus.js";
import { highlight } from "../src/paper-format.js";

function recordFor({ title = "", abstract = "", topic = "", authors = [] }) {
  const values = { title, abstract, topic };
  const fields = SEARCH_FIELDS.map((field) => tokenTexts(values[field]));
  const authorTokens = authors.map((author) => tokenTexts(author));
  return {
    fields,
    stems: fields.map((field) => new Set(field.map(stemSearchWord))),
    authorTokens,
    authorStems: new Set(authorTokens.flat().map(stemSearchWord)),
  };
}
const score = (record, query) => scorePaper(record, parseSearchQuery(query));

test("a Greek letter is one term as symbol, LaTeX command, or name", () => {
  for (const [symbol, name] of [
    ["α", "alpha"], ["β", "beta"], ["γ", "gamma"], ["δ", "delta"],
    ["ε", "epsilon"], ["θ", "theta"], ["λ", "lambda"], ["μ", "mu"],
    ["π", "pi"], ["σ", "sigma"], ["τ", "tau"], ["φ", "phi"],
    ["ψ", "psi"], ["ω", "omega"], ["Δ", "delta"], ["Ω", "omega"],
    ["Σ", "sigma"], ["ς", "sigma"],
  ]) {
    assert.deepEqual(tokenTexts(symbol), [name], symbol);
    assert.deepEqual(tokenTexts(`$\\${name}$`), [name], name);
    assert.deepEqual(tokenTexts(name), [name], name);
  }
  // LaTeX variant commands read as the letter they render.
  assert.deepEqual(tokenTexts("$\\varepsilon$-fractional"), ["epsilon", "fractional"]);
  assert.deepEqual(tokenTexts("$\\varphi$-divergence"), ["phi", "divergence"]);
  // Symbol glued to a word splits the way the LaTeX form already did.
  assert.deepEqual(tokenTexts("αDepth"), tokenTexts("$\\alpha$Depth"));
  assert.deepEqual(tokenTexts("μLM"), ["mu", "lm"]);
  assert.deepEqual(tokenTexts("ΔΔG"), ["delta", "delta", "g"]);
  assert.deepEqual(tokenTexts("θ̄"), ["theta"]);
  // A longer Greek run is a word, not a string of symbols.
  assert.deepEqual(tokenTexts("λόγος"), ["λόγος"]);
});

test("symbol and name queries retrieve the same papers", () => {
  const latex = recordFor({ title: "$\\beta$-VAE: Disentanglement", abstract: "variational" });
  const symbol = recordFor({ title: "β-VAE Revisited", abstract: "variational" });
  const named = recordFor({ title: "Beta VAE Revisited", abstract: "variational" });
  for (const query of ["β-VAE", "β VAE", "beta VAE", "$\\beta$-VAE"]) {
    for (const record of [latex, symbol, named]) {
      assert.ok(score(record, query) > 0, `${query} should match`);
    }
  }
  // Phrase, field, exclusion and prefix syntax keep the equivalence.
  assert.ok(score(latex, '"β vae"') > 0);
  assert.ok(score(symbol, '"beta vae"') > 0);
  assert.ok(score(latex, "title:β") > 0);
  assert.ok(score(symbol, "title:beta") > 0);
  assert.equal(score(latex, "vae -β"), -1);
  assert.equal(score(symbol, "vae -beta"), -1);
  assert.deepEqual(queryExclusions("vae -β"), ["beta"]);
  assert.ok(score(latex, "β*") > 0);
  // Acronym expansion still applies beside a Greek term.
  assert.ok(score(recordFor({ abstract: "beta variational autoencoder" }), "β VAE") > 0);
});

test("C++ and C# are language names, not the bare letter c", () => {
  assert.deepEqual(tokenTexts("C++"), ["c++"]);
  assert.deepEqual(tokenTexts("C#"), ["c#"]);
  assert.deepEqual(tokenTexts("F#"), ["f#"]);
  assert.deepEqual(tokenTexts("C/C++"), ["c", "c++"]);
  assert.deepEqual(tokenTexts("C++17"), ["c++", "17"]);
  // A longer stem keeps its plain form: "++" there is a version marker.
  assert.deepEqual(tokenTexts("NeRF++"), ["nerf"]);

  const cpp = recordFor({ title: "CLARC: C/C++ Benchmark", abstract: "code search" });
  const csharp = recordFor({ abstract: "completion in C# and Java" });
  const bareC = recordFor({ title: "The C Language", abstract: "a c compiler" });
  assert.ok(score(cpp, "C++") > 0);
  assert.equal(score(csharp, "C++"), -1);
  assert.equal(score(bareC, "C++"), -1);
  assert.ok(score(csharp, "C#") > 0);
  assert.equal(score(cpp, "C#"), -1);
  assert.equal(score(bareC, "C#"), -1);
  assert.ok(score(cpp, "title:C++") > 0);
  assert.ok(score(cpp, '"C++ benchmark"') > 0);
  assert.equal(score(cpp, "benchmark -C++"), -1);
  assert.deepEqual(queryExclusions("benchmark -C++"), ["c++"]);
  assert.ok(score(recordFor({ title: "NeRF++: Radiance Fields" }), "nerf") > 0);
});

test("highlighting marks the notation the query named", () => {
  assert.equal(
    highlight("$\\beta$-VAE", "β"),
    "$\\<mark>beta</mark>$-VAE",
  );
  assert.equal(highlight("β-VAE", "beta"), "<mark>β</mark>-VAE");
  assert.equal(highlight("written in C++", "C++"), "written in <mark>C++</mark>");
  assert.equal(highlight("written in C", "C++"), "written in C");
  // Token positions cover the whole notation, symbol included.
  assert.deepEqual(searchTokens("β-VAE in C++", true), [
    { text: "beta", start: 0, end: 1 },
    { text: "vae", start: 2, end: 5 },
    { text: "in", start: 6, end: 8 },
    { text: "c++", start: 9, end: 12 },
  ]);
});

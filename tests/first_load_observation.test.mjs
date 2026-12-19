// First-load JavaScript observation.
//
// The gzipped total is reported as a diagnostic, not asserted against a
// byte ceiling: a fixed cap would trade real features and architecture
// simplicity for an arbitrary number. Performance is governed by measured
// behaviour instead (tests/frontend_performance.py: LCP, first readable,
// full-corpus load, query and reader medians, layout shift, long tasks).
//
// What stays asserted is structure that directly serves the first screen:
// every first-load script is same-origin, the resolver really reaches the
// entry modules (so the reported total cannot collapse vacuously), and the
// heavy optional modules stay lazy — KaTeX loads when data loading starts
// (ensureMathRenderer), translation loads on translation intent or when a
// stored summary cache / task reference must paint (loadTranslation).
//
// What counts: the <script src> tags in index.html plus, recursively,
// their static `import ... from "..."` graph. Dynamic imports (the test
// fixture bridge, the lazy modules above) are excluded by construction,
// matching what a real first load fetches.
import { strict as assert } from "node:assert";
import { gzipSync } from "node:zlib";
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");

function collectFirstLoadScripts() {
  const html = readFileSync(join(ROOT, "index.html"), "utf-8");
  const sources = [...html.matchAll(/<script[^>]*\bsrc="([^"]+)"/g)].map((m) => m[1]);
  assert.ok(sources.length > 0, "index.html has no <script src> tags");
  for (const src of sources) {
    assert.ok(
      !/^(https?:)?\/\//.test(src),
      `first-load script must be same-origin, got ${src}`,
    );
  }
  const seen = new Set();
  const queue = sources.map((src) => join(ROOT, src));
  while (queue.length > 0) {
    const file = queue.pop();
    if (seen.has(file)) continue;
    seen.add(file);
    const source = readFileSync(file, "utf-8");
    for (const match of source.matchAll(/from\s+"([^"]+)"/g)) {
      const specifier = match[1];
      assert.ok(
        specifier.startsWith("./") || specifier.startsWith("../"),
        `unexpected non-relative import ${specifier} in ${file}`,
      );
      queue.push(resolve(dirname(file), specifier));
    }
  }
  return [...seen].sort();
}

test("first-load JavaScript structure holds; size is observed, not capped", (t) => {
  const files = collectFirstLoadScripts();
  for (const required of ["src/app.js", "src/corpus.js", "src/paper-format.js"]) {
    assert.ok(
      files.includes(join(ROOT, required)),
      `resolver missed ${required}; refusing to report vacuously`,
    );
  }
  assert.ok(
    !files.includes(join(ROOT, "src/app/translation.js")),
    "translation module is back in the first load; it must stay lazy (loadTranslation)",
  );
  assert.ok(
    !files.includes(join(ROOT, "vendor/katex/katex.min.js")),
    "KaTeX is back in the first load; it must stay lazy (ensureMathRenderer)",
  );
  const sizes = files
    .map((file) => ({
      file: file.slice(ROOT.length + 1),
      bytes: gzipSync(readFileSync(file)).length,
    }))
    .sort((a, b) => b.bytes - a.bytes);
  const total = sizes.reduce((sum, entry) => sum + entry.bytes, 0);
  t.diagnostic(
    `first-load JS ${total} bytes gzipped across ${sizes.length} files; ` +
      `largest ${sizes[0].file} ${sizes[0].bytes} bytes`,
  );
});

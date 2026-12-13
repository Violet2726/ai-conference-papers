// Performance budget gate: first-load JavaScript must stay under 120 KB
// gzipped (deep-dive report §3.3, ranked item 11 — "Performance budgets as
// CI gates"). Run: node tests/performance_budget.test.mjs (from the repo
// root; no framework, no browser).
//
// What counts: every same-origin script the browser fetches on first load —
// the <script src> tags in index.html plus, recursively, their static
// `import ... from "..."` graph. That covers the app modules, the shared
// corpus/paper-format modules, and the module Worker (corpus.js), which is
// fetched once as a Worker script and once as a module import.
// What does not count: the dynamic `import("../tests/fixture_bridge.js")`
// in app.js — it only runs when window.__ACP_FIXTURE__ is set, i.e. in
// tests, never on a real first load. Static imports are the only ones
// followed, so it is excluded by construction.
//
// Sensitivity: KaTeX (~76 KB gz) used to be first-load and filled the old
// 200,000-byte budget on its own; it is lazy now (loaded when data loading
// starts, placeholders upgrade in place), and the budget ratcheted down to
// 135,000 so the gain cannot silently regrow. Raised once to 136,000
// for PDF task failure recovery (stale-progress state, polling resume,
// retry with original settings), then to 137,000 for the closing-
// acceptance correctness fixes (note save race, clear-all confirmation,
// honest retry reuse), then to 139,000 for the retained-upload lifecycle
// convergence (content-hash identity, expiry tracking, stale-upload
// self-healing); the gate still catches regrowth. The translation
// module (~22 KB gz) then went lazy — loaded on translation intent or
// when a stored summary cache / task reference must paint — and the
// budget ratcheted down to 120,000 (measured ~116.7 KB). The assertions below that
// KaTeX stays out of the first load guards the mechanism, not just the
// number. If the resolver ever stops finding files, the total would
// collapse and the budget would pass vacuously — the entry-file assertions
// below exist to fail loudly instead.
import { strict as assert } from "node:assert";
import { gzipSync } from "node:zlib";
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const FIRST_LOAD_JS_BUDGET_BYTES = 120_000;

function scriptSources(html) {
  const sources = [];
  for (const match of html.matchAll(/<script[^>]*\bsrc="([^"]+)"[^>]*>/g)) {
    sources.push(match[1]);
  }
  return sources;
}

function staticImports(source) {
  const imports = [];
  for (const match of source.matchAll(/from\s+"([^"]+)"/g)) {
    imports.push(match[1]);
  }
  return imports;
}

function collectFirstLoadScripts() {
  const html = readFileSync(join(ROOT, "index.html"), "utf-8");
  const sources = scriptSources(html);
  assert.ok(sources.length > 0, "index.html has no <script src> tags");
  for (const src of sources) {
    assert.ok(
      !src.startsWith("http://") && !src.startsWith("https://") && !src.startsWith("//"),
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
    for (const specifier of staticImports(source)) {
      assert.ok(
        specifier.startsWith("./") || specifier.startsWith("../"),
        `unexpected non-relative import ${specifier} in ${file}`,
      );
      queue.push(resolve(dirname(file), specifier));
    }
  }
  return [...seen].sort();
}

test("first-load JavaScript stays under the 120 KB gzipped budget", () => {
  const files = collectFirstLoadScripts();
  for (const required of ["src/app.js", "src/corpus.js", "src/paper-format.js"]) {
    assert.ok(
      files.includes(join(ROOT, required)),
      `resolver missed ${required}; refusing to pass vacuously`,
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
  const sizes = files.map((file) => ({
    file: file.slice(ROOT.length + 1),
    bytes: gzipSync(readFileSync(file)).length,
  }));
  const total = sizes.reduce((sum, entry) => sum + entry.bytes, 0);
  const largest = [...sizes].sort((a, b) => b.bytes - a.bytes)[0];
  assert.ok(
    total <= FIRST_LOAD_JS_BUDGET_BYTES,
    `first-load JS is ${total} bytes gzipped (${sizes.length} files, largest ${largest.file} ${largest.bytes} bytes), over the ${FIRST_LOAD_JS_BUDGET_BYTES}-byte budget`,
  );
  assert.ok(
    total > 100_000,
    `first-load JS is only ${total} bytes gzipped; the resolver is probably missing files`,
  );
});

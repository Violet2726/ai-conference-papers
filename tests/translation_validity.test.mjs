// Regression tests for summary-translation validity (src/app/summary-cache.js,
// src/app/paper-view.js). Contract: one source fingerprint (id + title +
// abstract) decides validity; any source change invalidates the whole
// entry and the reader says so instead of silently reverting to 开始翻译.
// Behavioural coverage lives in summary_translation.test.mjs; this file
// guards the mechanism's shape against regrowth.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const cache = readFileSync(join(root, "src", "app", "summary-cache.js"), "utf8");
const paperView = readFileSync(join(root, "src", "app", "paper-view.js"), "utf8");

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

check("one fingerprint covers id, title and abstract",
  cache.includes('const title = paper.title || "";') &&
  cache.includes('const abstract = paper.abstract || "";') &&
  cache.includes("JSON.stringify([paper.id, title, abstract])"));
check("saved entries record the digest and the source title",
  cache.includes("source_digest: digest") &&
  cache.includes("source_title: paper.title"));
check("validity is fingerprint equality, whole entry",
  cache.includes("entry.source_digest !== digest"));
check("no per-field or legacy fingerprint compatibility remains",
  !cache.includes("title_digest") && !cache.includes("abstract_digest") &&
  !cache.includes("legacy"));
check("clear is a generation bump, late saves are discarded",
  cache.includes("generation: gen, items: []") &&
  cache.includes("cache.generation !== expectedGeneration"));
check("no persisted request-claims protocol remains",
  !cache.includes("claim") && !cache.includes("translationSummaryRequests"));
check("reader names the stale state instead of silently reverting",
  paperView.includes("原文已更新，旧译文已失效；重新翻译将按当前原文生成。"));

if (failed) { console.log(`${failed} checks failed`); process.exit(1); }
console.log("all checks passed");
assert.equal(failed, 0);

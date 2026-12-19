// Translation lazy-load contract: the ~80 KB translation module is not
// statically imported by the composition root; it loads on translation
// intent (button, reader events) or when stored summary/pending state must
// paint, and surfaces repaint via acp:summary-translations-synced once
// it arrives. The performance budget test guards the byte total; this
// guards the mechanism.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const read = (path) => readFileSync(join(ROOT, path), "utf-8");

test("app.js does not statically import the translation module", () => {
  const app = read("src/app.js");
  assert.ok(!app.includes('from "./app/translation.js"'),
    "static import puts translation back in the first load");
  assert.ok(app.includes('import("./app/translation.js")'),
    "the lazy loader must dynamic-import the module");
});

test("translation intent and stored state are the load triggers", () => {
  const app = read("src/app.js");
  for (const trigger of [
    '"acp:translate-open"', '"acp:translate-summary"',
    '"#translation-btn"', '"#translation-mobile-btn"',
    "keys.translationSummaries", "keys.translationSummaryRequests",
    "keys.translationPending",
  ]) {
    assert.ok(app.includes(trigger), `missing load trigger ${trigger}`);
  }
  assert.ok(app.includes('new CustomEvent("acp:summary-translations-synced")'),
    "surfaces must repaint when the module arrives");
});

test("cached-translation painting stays best-effort without the module", () => {
  const app = read("src/app.js");
  const facade = app.slice(app.indexOf("const getSummaryTranslation"));
  assert.ok(facade.slice(0, 600).includes("catch { return null; }"),
    "a failed lazy load must not reject card/reader painting");
});

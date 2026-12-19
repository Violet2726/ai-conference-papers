import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const source = readFileSync(join(root, "src", "app", "comparison.js"), "utf8");
const start = source.indexOf("function comparisonSourceSnapshot");
const end = source.indexOf("export function createComparison", start);
assert.notEqual(start, -1);
assert.notEqual(end, -1);
const helpers = source.slice(start, end);
const lookupHarness = runInNewContext(`(() => {
  ${helpers}
  return {
    beginComparisonTranslationLookup,
    refreshComparisonPaper,
    lookupComparisonTranslation,
    comparisonSourceSnapshot,
  };
})()`);

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

test("refreshing a compared paper invalidates its delayed old-source lookup", async () => {
  const oldPaper = {
    id: "same-paper", title: "Old title", abstract: "Old abstract",
  };
  const newPaper = {
    id: oldPaper.id, title: "Corrected title", abstract: "Corrected abstract",
  };
  const selected = new Map([[oldPaper.id, oldPaper]]);
  const revisions = new Map();
  const translations = new Map();
  const rendered = [];
  const oldLookup = deferred();
  const oldRevision = lookupHarness.beginComparisonTranslationLookup(
    revisions, oldPaper.id,
  );
  const pendingOld = lookupHarness.lookupComparisonTranslation({
    paper: oldPaper,
    source: lookupHarness.comparisonSourceSnapshot(oldPaper),
    revision: oldRevision,
    selected,
    revisions,
    getTranslation: () => oldLookup.promise,
    apply: (translation) => {
      translations.set(oldPaper.id, translation);
      rendered.push(translation);
    },
  });

  assert.equal(lookupHarness.refreshComparisonPaper(
    selected, revisions, translations, newPaper,
  ), true);
  oldLookup.resolve({
    title: "Old title translation", abstract: "Old abstract translation",
  });
  await pendingOld;

  assert.equal(selected.get(oldPaper.id), newPaper);
  assert.equal(translations.has(oldPaper.id), false);
  assert.deepEqual(rendered, []);

  const currentTranslation = {
    title: "Corrected title translation",
    abstract: "Corrected abstract translation",
  };
  const currentRevision = lookupHarness.beginComparisonTranslationLookup(
    revisions, newPaper.id,
  );
  await lookupHarness.lookupComparisonTranslation({
    paper: newPaper,
    source: lookupHarness.comparisonSourceSnapshot(newPaper),
    revision: currentRevision,
    selected,
    revisions,
    getTranslation: async () => currentTranslation,
    apply: (translation) => {
      translations.set(newPaper.id, translation);
      rendered.push(translation);
    },
  });

  assert.equal(translations.get(newPaper.id), currentTranslation);
  assert.deepEqual(rendered, [currentTranslation]);
});

test("an in-place source mutation also invalidates a pending comparison lookup", async () => {
  const paper = { id: "mutated-paper", title: "Before", abstract: "Abstract" };
  const selected = new Map([[paper.id, paper]]);
  const revisions = new Map();
  const rendered = [];
  const oldLookup = deferred();
  const revision = lookupHarness.beginComparisonTranslationLookup(
    revisions, paper.id,
  );
  const pending = lookupHarness.lookupComparisonTranslation({
    paper,
    source: lookupHarness.comparisonSourceSnapshot(paper),
    revision,
    selected,
    revisions,
    getTranslation: () => oldLookup.promise,
    apply: (translation) => rendered.push(translation),
  });

  paper.title = "After";
  oldLookup.resolve({ title: "Must not paint", abstract: "" });
  await pending;

  assert.deepEqual(rendered, []);
});

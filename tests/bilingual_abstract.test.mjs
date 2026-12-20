// Regression tests for bilingual abstract reading (src/app/paper-view.js,
// src/app/comparison.js, src/app/translation.js, src/style.css). Run:
// node tests/bilingual_abstract.test.mjs (from the repo root; no browser)
// Contract: a cached title/abstract translation is first-class reading
// content. The reader's abstract section carries a 中文 / 原文 / 对照 switch
// (Chinese by default, choice persisted), result and reading-list cards
// show the Chinese title with an 已译 mark, the comparison titles each
// column in Chinese and reads abstracts in the same language choice,
// exports carry the translation in named fields (never in BibTeX/RIS),
// and clearing translations unpaints all of it. Translation consent and
// submission stay disclosed, but the entry point is alongside the abstract
// heading rather than after the full source text.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const paperView = readFileSync(join(root, "src", "app", "paper-view.js"), "utf8");
const comparison = readFileSync(join(root, "src", "app", "comparison.js"), "utf8");
const translation = readFileSync(join(root, "src", "app", "translation.js"), "utf8")
  + readFileSync(join(root, "src", "app", "summary-cache.js"), "utf8");
const appJs = readFileSync(join(root, "src", "app.js"), "utf8");
const storage = readFileSync(join(root, "src", "app", "storage.js"), "utf8");
const css = readFileSync(join(root, "src", "style.css"), "utf8");

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

// --- reader: one abstract section, language switch on its header ----------
check("no separate Chinese-abstract section remains",
  !paperView.includes('id="reader-abstract-translation"'));
const abstractSection = paperView.match(/<section class="reader-section reader-abstract"[\s\S]*?<\/section>/);
check("abstract section exists", abstractSection !== null);
const section = abstractSection ? abstractSection[0] : "";
for (const value of ["zh", "en", "both"]) {
  check(`language switch offers ${value}`,
    section.includes(`name="abstract-lang" value="${value}"`));
}
check("Chinese view, bilingual blocks, and original stay in one section",
  section.indexOf("reader-abstract-translation-text") < section.indexOf("bilingual-abstract") &&
  section.indexOf("bilingual-abstract") < section.indexOf("full-abstract"));
check("switch starts hidden until a translation exists",
  /abstract-lang" role="radiogroup"[^>]*hidden/.test(section));
check("summary translation is discoverable before reading the full abstract",
  /<div class="reader-abstract-head">[\s\S]*?<details class="reader-translation-controls">[\s\S]*?<\/details>[\s\S]*?<div class="segmented abstract-lang"/.test(section) &&
  section.indexOf("reader-translation-controls") < section.indexOf("full-abstract") &&
  section.includes('data-summary-status role="status" aria-live="polite"'));
check("translation status survives automatic disclosure close",
  /<details class="reader-translation-controls">[\s\S]*?<\/details>[\s\S]*?<p class="muted reader-translation-status" data-summary-status/.test(section) &&
  paperView.includes('$(".reader-translation-controls", body).open = false;'));
check("clearing a cached translation removes its stale success status",
  paperView.includes('status?.dataset.kind === "success" && !button?.disabled') &&
  paperView.includes('if (readerRenderedPaper) renderSummaryTranslation(readerRenderedPaper, null);'));
check("ready events repaint from source-validated cache state",
  paperView.includes("repaintSummaryTranslations(event.detail?.paperId)") &&
  paperView.includes("lookupReaderSummaryTranslation(readerPaper)") &&
  paperView.includes("lookupCardSummaryTranslation(card, paper)") &&
  paperView.includes("summaryLookupIsCurrent"));
check("expanded consent controls respect the reader line length",
  css.includes("flex: 0 1 min(100%, var(--line-length))") &&
  css.includes("max-width: min(100%, var(--line-length))"));
check("applyAbstractLang hides the unchosen language",
  paperView.includes('$("#reader-abstract-translation-text", body).hidden = lang === "en" || showingBilingual') &&
  paperView.includes('$(".full-abstract", body).hidden = lang === "zh" || showingBilingual'));
check("对照 keeps intact language blocks without sentence-count pairing",
  paperView.includes('class="abstract-language-block" lang="zh-CN"') &&
  paperView.includes('class="abstract-language-block" lang="en"') &&
  !paperView.includes("pairedSentences") && !paperView.includes("abstract-pair"));
check("language choice persists through the storage key",
  storage.includes('abstractLang: "acp-abstract-lang-v1"') &&
  appJs.includes("getAbstractLang") && appJs.includes("setAbstractLang") &&
  paperView.includes("setAbstractLang(input.value)"));
check("default language is Chinese",
  appJs.includes(': "zh"') && paperView.includes('|| "zh"'));
check("对照 separates complete language blocks and adds columns at wide reader widths",
  css.includes(".bilingual-abstract { display: grid;") &&
  css.includes(".abstract-language-block + .abstract-language-block { border-top: 1px solid") &&
  css.includes("grid-template-columns: repeat(2, minmax(0, 1fr))"));
// The two-column decision must key off the reader's own width: the
// docked inspector is 30rem on wide viewports, so a viewport media
// query squeezed both languages into ~12rem columns there.
check("对照 columns key off the reader container, not the viewport",
  css.includes("container-type: inline-size") &&
  css.includes("@container (min-width: 44rem)") &&
  !/@media \(min-width: 58\.01rem\)/.test(css));
check("Chinese abstract measure caps below the Latin line length",
  css.includes('.abstract-language-block[lang="zh-CN"] .abstract-language-text { max-width: 40em; }'));
check("quality note follows the abstract in every language state",
  section.indexOf("bilingual-abstract") < section.indexOf("reader-translation-quality") &&
  section.indexOf("reader-translation-quality") < section.indexOf("full-abstract"));

// --- cards and comparison carry the Chinese title --------------------------
check("cards paint Chinese title and 已译 mark",
  paperView.includes("card-title-translation") &&
  paperView.includes('mark.textContent = "已译"'));
check("card lookup is digest-verified through getSummaryTranslation",
  /paperCard[\s\S]*?getSummaryTranslation\?\.\(paper\)/.test(paperView));
check("translation completion paints the cards behind the reader",
  paperView.includes('addEventListener("acp:summary-translation-ready"') &&
  paperView.includes("paintTranslated(card, translation || null)"));
check("comparison titles columns in Chinese",
  comparison.includes("compare-title-translation") &&
  comparison.includes("getSummaryTranslation"));
check("clearing translations unpaints cards and comparison",
  translation.includes("acp:summary-translations-cleared") &&
  paperView.includes('addEventListener("acp:summary-translations-cleared"') &&
  comparison.includes('addEventListener("acp:summary-translations-cleared"'));
check("summary cache parse is memoized for per-card lookups",
  translation.includes("summaryCacheMemo"));
const readingList = readFileSync(join(root, "src", "app", "reading-list.js"), "utf8");
check("reading-list filter does not match the Chinese title",
  translation.includes("summaryTranslations") &&
  !readingList.includes("translatedTitles"));

// --- comparison abstract + exports carry the translation -------------------
const indexHtml = readFileSync(join(root, "index.html"), "utf8");
const exportJs = readFileSync(join(root, "src", "app", "export.js"), "utf8");
check("comparison abstract follows the shared language choice",
  comparison.includes("abstractBlocks") &&
  comparison.includes("getAbstractLang") && comparison.includes("setAbstractLang") &&
  indexHtml.includes('name="compare-abstract-lang"'));
check("comparison language switch starts hidden until a translation exists",
  /compare-abstract-lang" role="radiogroup"[^>]*hidden/.test(indexHtml) &&
  comparison.includes('$(".compare-abstract-lang").hidden = !anyTranslated'));
check("comparison export carries Chinese title and abstract rows",
  comparison.includes('rows.push(["中文标题"') &&
  comparison.includes('rows.push(["中文摘要"'));
check("md/csv/json exports carry named translation fields",
  exportJs.includes("- 中文标题：") && exportJs.includes("**中文摘要**") &&
  exportJs.includes("title_zh,abstract_zh") && exportJs.includes("title_zh: translation.title"));
check("bib/ris exports never absorb the translation",
  /case "bib": return papers\.map\(bibtex\)/.test(exportJs) &&
  /case "ris": return papers\.map\(ris\)/.test(exportJs));
check("export dialog discloses the translation fields when a cache exists",
  exportJs.includes("getTranslationCount") &&
  exportJs.includes("BibTeX 与 RIS 保持原文"));

const lookupGuardSource = paperView.match(
  /function summaryLookupIsCurrent\(revision, currentRevision, paper, currentPaper\) \{[\s\S]*?\n\}/,
);
const readerLookupSource = paperView.match(
  /function lookupReaderSummaryTranslation\(paper\) \{[\s\S]*?\n\}/,
);
check("reader lookup guard ties each result to its render revision and paper object",
  !!lookupGuardSource &&
  !!readerLookupSource &&
  paperView.includes("const revision = ++readerSummaryLookupRevision;") &&
  paperView.includes("revision, readerSummaryLookupRevision, paper, readerRenderedPaper"));

if (lookupGuardSource && readerLookupSource) {
  const lookupHarness = runInNewContext(`(() => {
    let readerSummaryLookupRevision = 0;
    let readerRenderedPaper = null;
    let getSummaryTranslation = () => Promise.resolve(null);
    const rendered = [];
    const renderSummaryTranslation = (paper, translation) => rendered.push({ paper, translation });
    ${lookupGuardSource[0]}
    ${readerLookupSource[0]}
    return {
      rendered,
      render(paper, lookup) {
        readerRenderedPaper = paper;
        getSummaryTranslation = lookup;
        lookupReaderSummaryTranslation(paper);
      },
    };
  })()`);
  const oldPaper = { id: "same-paper", title: "Old source", abstract: "Old abstract" };
  const updatedPaper = { id: "same-paper", title: "Corrected source", abstract: "Corrected abstract" };
  const oldTranslation = { title: "旧原文对应的译文", abstract: "旧摘要译文" };
  const currentTranslation = { title: "当前原文译文", abstract: "当前摘要译文" };
  let resolveOldLookup;
  let resolveCurrentLookup;
  const oldLookup = new Promise((resolve) => { resolveOldLookup = resolve; });
  const currentLookup = new Promise((resolve) => { resolveCurrentLookup = resolve; });
  lookupHarness.render(oldPaper, () => oldLookup);
  lookupHarness.render(updatedPaper, () => currentLookup);

  // A corpus refresh renders corrected source text under the same paper ID
  // before the first cache read finishes.
  resolveOldLookup(oldTranslation);
  await new Promise((resolve) => setImmediate(resolve));
  const oldLookupWasRejected = lookupHarness.rendered.length === 0;

  resolveCurrentLookup(currentTranslation);
  await new Promise((resolve) => setImmediate(resolve));
  check("late old-source lookup cannot repaint a corrected same-ID reader",
    oldLookupWasRejected && lookupHarness.rendered.length === 1 &&
    lookupHarness.rendered[0].paper === updatedPaper &&
    lookupHarness.rendered[0].translation === currentTranslation);
}

if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
console.log("all bilingual abstract checks passed");

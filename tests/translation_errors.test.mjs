// Regression tests for service error presentation (src/app/translation-service.js).
// Run: node tests/translation_errors.test.mjs (from the repo root; no browser)
// Contract: every user-facing Services error code has a Chinese explanation
// in SERVICE_ERROR_TEXT; the raw English service message is only a fallback
// for codes the frontend does not know yet. The paper-source download
// failure (PAPER_SOURCE_UNAVAILABLE) reached users in English before this.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const translation =
  readFileSync(join(root, "src", "app", "translation-service.js"), "utf8") +
  readFileSync(join(root, "src", "app", "translation.js"), "utf8");

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

const table = translation.match(/const SERVICE_ERROR_TEXT = \{([\s\S]*?)\n\};/);
check("error table exists", Boolean(table));
const entries = new Map(
  [...table[1].matchAll(/^  ([A-Z][A-Z0-9_]+): "([^"]+)",$/gm)].map((m) => [m[1], m[2]]),
);
check("error table parses", entries.size >= 70, `parsed ${entries.size}`);

const required = [
  "PAPER_SOURCE_UNAVAILABLE", "PAPER_SOURCE_TIMEOUT", "PAPER_SOURCE_TOO_LARGE",
  "PAPER_NOT_FOUND", "PDF_NOT_AVAILABLE", "PDF_TOO_LARGE",
  "PAPER_LIBRARY_DISABLED", "PAPER_SNAPSHOT_MISMATCH",
  "UPLOAD_NOT_FOUND", "UPLOAD_EXPIRED", "ARTIFACT_EXPIRED", "TASK_NOT_FOUND",
  "INVALID_CLIENT_TOKEN", "INVALID_PROVIDER_URL", "RATE_LIMITED",
  "PROVIDER_UNREACHABLE", "TRANSLATION_COVERAGE_FAILED", "QUEUE_FULL",
];
for (const code of required) {
  check(`${code} explained in Chinese`,
    entries.has(code) && /[一-鿿]/.test(entries.get(code)),
    entries.get(code) || "missing");
}
for (const [code, text] of entries) {
  check(`${code} text is Chinese`, /[一-鿿]/.test(text), text);
}

// The paper source intent survives the connect step: opening from a paper
// records the intent, and the message refresh applies the selection.
check("paper source intent recorded on open",
  translation.includes("paperSourceWanted = Boolean(activePaper?.pdf_url)"));
check("selection re-applied when source state refreshes",
  /function paperSourceMessage\(\) \{[\s\S]*?applySourceSelection\(\);\n  \}/.test(translation));
check("pre-connect message does not claim a version mismatch",
  translation.includes("连接 Services 后将下载当前论文的 PDF 原文。"));

assert.equal(failed, 0, `${failed} checks failed`);
console.log("all translation error checks passed");

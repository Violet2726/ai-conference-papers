// Regression tests for the results-page heading (src/style.css,
// src/app/catalog-view.js, index.html).
// Run: node tests/results_heading.test.mjs  (from the repo root; no framework, no browser)
// Contract: the welcome header is a first-visit device. Once a scope is
// loaded and the query workspace is showing, it leaves the visual flow
// entirely (there is no compact intermediate state any more); the h1 stays
// in the DOM, clip-hidden, so aria-labelledby, the #search-title focus
// fallbacks and scrollToView keep working. First-visit rendering is
// untouched: the display heading, summary and stats are still there.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const css = readFileSync(join(root, "src", "style.css"), "utf8");
const catalogView = readFileSync(join(root, "src", "app", "catalog-view.js"), "utf8");
const html = readFileSync(join(root, "index.html"), "utf8");

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

function ruleBody(text, selector) {
  const start = text.indexOf(selector);
  if (start === -1) return null;
  const open = text.indexOf("{", start);
  let depth = 0;
  for (let i = open; i < text.length; i++) {
    if (text[i] === "{") depth++;
    else if (text[i] === "}") { depth--; if (!depth) return text.slice(open + 1, i); }
  }
  throw new Error("unbalanced braces");
}

// --- the has-results rule hides the welcome header, clip-style -----------
const hidden = ruleBody(css, "#search-view.has-results #welcome {");
check("has-results rule exists", hidden !== null, hidden ?? "rule not found");
for (const [prop, value] of [
  ["position", "absolute"], ["width", "1px"], ["height", "1px"],
  ["overflow", "hidden"], ["clip-path", "inset(50%)"], ["white-space", "nowrap"],
]) {
  check(`has-results rule sets ${prop}: ${value}`,
    hidden !== null && new RegExp(`${prop}:\\s*${value.replace(/[()]/g, "\\$&")}`).test(hidden),
    hidden ?? "rule not found");
}
check("has-results rule zeroes the padding", hidden !== null && /padding:\s*0/.test(hidden),
  hidden ?? "rule not found");

// --- no compact intermediate state is left anywhere -----------------------
check("no .welcome.compact selector remains in the stylesheet",
  !/\.welcome\.compact/.test(css));
check("no .welcome:not(.compact) selector remains in the stylesheet",
  !/\.welcome:not\(\.compact\)/.test(css));
check("catalog-view toggles has-results on #search-view when total > 0",
  /\$\("#search-view"\)\.classList\.toggle\("has-results", total > 0\)/.test(catalogView));
check("catalog-view no longer toggles compact on #welcome",
  !/classList\.toggle\("compact"/.test(catalogView));

// --- first-visit rendering and the AT contract are intact ------------------
const welcomeH1 = ruleBody(css, ".welcome h1 {");
check("welcome h1 keeps the display size on first visit",
  welcomeH1 !== null && /font-size:\s*var\(--display\)/.test(welcomeH1),
  welcomeH1 ?? "rule not found");
check("welcome summary and stats are still rendered (not display:none)",
  !/\.welcome[^{]*\{[^}]*display:\s*none/.test(css));
check("search view is still labelled by the h1",
  /<section id="search-view" aria-labelledby="search-title">/.test(html));
check("h1 keeps tabindex=-1 so the focus fallbacks still land on it",
  /<h1 id="search-title" tabindex="-1">/.test(html));

process.exitCode = failed ? 1 : 0;

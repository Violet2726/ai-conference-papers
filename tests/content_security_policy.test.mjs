// Regression tests for the Content Security Policy (P1-13).
// Run: node tests/content_security_policy.test.mjs  (from the repo root; no framework, no browser)
// The policy lives in two places, each owning what the other cannot express:
// the meta tag in index.html carries every fetch directive, and the
// Content-Security-Policy header in vercel.json carries only
// frame-ancestors (a meta tag cannot express it). This guards that split and
// the policy's shape:
//   - script-src stays strict: same-origin scripts plus the sha256 of the
//     single inline theme/density/text-size/reader-leading/reader-font
//     pre-paint script. No 'unsafe-inline',
//     no 'unsafe-eval', no wildcard. The hash is recomputed from the inline
//     script's exact textContent and must match the policy, so editing the
//     script without updating the hash fails here instead of silently
//     blocking the script in the browser (the fixture also proves it runs).
//   - style-src is 'self' 'unsafe-inline': KaTeX emits inline style
//     attributes in its rendered output, and hashes/nonces do not apply to
//     style attributes, so a strict style-src would break every formula.
//     Style injection is the accepted half; script execution stays blocked.
//   - https://vercel.live is allowlisted for script and connect only: Vercel
//     injects its preview feedback script from that origin into preview
//     deployments. Production HTML never loads it, and Vercel already has
//     edge-level injection power on previews, so the marginal risk is nil.
//     frame-src allows the same origin for the same reason: the feedback
//     script renders the toolbar inside an iframe at
//     vercel.live/_next-live/feedback/feedback.html, so frame-src 'none'
//     would leave an empty iframe and no toolbar on previews. The app
//     itself never frames anything.
//   - no inline event handlers, no <iframe>/<object>/<embed>/<base>, no
//     eval/new Function/javascript: URLs anywhere in served scripts.
import { strict as assert } from "node:assert";
import { createHash } from "node:crypto";
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const html = readFileSync(join(root, "index.html"), "utf8");
const vercel = JSON.parse(readFileSync(join(root, "vercel.json"), "utf8"));

let failed = 0;
let total = 0;
function check(name, ok, detail = "") {
  total++;
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

// --- meta CSP -------------------------------------------------------------
const metas = [...html.matchAll(/<meta http-equiv="Content-Security-Policy" content="([^"]+)">/g)];
check("exactly one CSP meta tag", metas.length === 1, `found ${metas.length}`);
const policy = metas.length ? metas[0][1] : "";
const directives = new Map(
  policy.split(";").map((part) => part.trim()).filter(Boolean)
    .map((part) => { const [name, ...values] = part.split(/\s+/); return [name, values]; }),
);
check("meta CSP precedes the inline script",
  html.indexOf("Content-Security-Policy") < html.indexOf("<script>"));

// --- the single inline script and its hash --------------------------------
const inlineScripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)];
check("exactly one inline script", inlineScripts.length === 1, `found ${inlineScripts.length}`);
const inlineText = inlineScripts.length ? inlineScripts[0][1] : "";
const hash = "'sha256-" + createHash("sha256").update(inlineText, "utf8").digest("base64") + "'";
check("inline script is the theme/density/text-size/reader-leading/reader-font pre-paint script",
  inlineText.includes("acp-theme-v1") && inlineText.includes("acp-density-v1")
    && inlineText.includes("acp-text-size-v1")
    && inlineText.includes("acp-reader-leading-v1")
    && inlineText.includes("acp-reader-font-v1"));
check("script-src carries the inline script's hash",
  (directives.get("script-src") ?? []).includes(hash), `computed ${hash}`);

// --- policy shape ----------------------------------------------------------
const expected = {
  "default-src": ["'self'"],
  "script-src": ["'self'", "https://vercel.live", hash],
  "style-src": ["'self'", "'unsafe-inline'"],
  "font-src": ["'self'"],
  "img-src": ["'self'"],
  "connect-src": ["'self'", "https://vercel.live", "https:", "http://localhost:8000", "http://127.0.0.1:8000"],
  "worker-src": ["'self'"],
  "object-src": ["'none'"],
  "base-uri": ["'none'"],
  "form-action": ["'self'"],
  "frame-src": ["'self'", "https://vercel.live"],
};
for (const [name, values] of Object.entries(expected)) {
  check(`${name} is exactly ${values.join(" ")}`,
    JSON.stringify(directives.get(name)) === JSON.stringify(values),
    `actual: ${(directives.get(name) ?? []).join(" ")}`);
}
check("no extra directives beyond the eleven listed",
  [...directives.keys()].every((name) => name in expected),
  `found: ${[...directives.keys()].join(", ")}`);
check("meta CSP has no frame-ancestors (a meta tag cannot express it)",
  !directives.has("frame-ancestors"));
const connectSrc = directives.get("connect-src") ?? [];
check("connect-src allows HTTPS and only exact loopback services over HTTP",
  connectSrc.includes("https:") && connectSrc.includes("http://localhost:8000")
    && connectSrc.includes("http://127.0.0.1:8000")
    && !connectSrc.includes("http:") && !connectSrc.includes("*"));
const scriptSrc = directives.get("script-src") ?? [];
check("script-src has no 'unsafe-inline'", !scriptSrc.includes("'unsafe-inline'"));
check("script-src has no 'unsafe-eval'", !scriptSrc.includes("'unsafe-eval'"));
check("script-src has no wildcard or scheme source",
  !scriptSrc.some((value) => value === "*" || value.endsWith(":")));
check("style-src 'unsafe-inline' is the only unsafe token in the policy",
  ![...directives.values()].flat().some((value) => value === "'unsafe-eval'") &&
  [...directives.entries()].filter(([, values]) => values.includes("'unsafe-inline'"))
    .map(([name]) => name).join(",") === "style-src");

// --- index.html surface ------------------------------------------------------
check("no <style> element in index.html", !/<style[\s>]/.test(html));
check("no inline event handler attribute in index.html", !/\son\w+\s*=/.test(html));
for (const tag of ["iframe", "object", "embed", "base"]) {
  check(`no <${tag}> in index.html`, !new RegExp(`<${tag}[\\s>]`).test(html));
}
check("no javascript: URL in index.html", !/javascript:/i.test(html));

// --- served scripts: no dynamic code execution -------------------------------
function jsFiles(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return jsFiles(path);
    return entry.name.endsWith(".js") ? [path] : [];
  });
}
const served = [...jsFiles(join(root, "src")), ...jsFiles(join(root, "vendor"))];
check("served scripts found", served.length > 0, `found ${served.length}`);
const forbidden = [
  [/\beval\s*\(/, "eval("],
  [/\bnew\s+Function\s*\(/, "new Function("],
  [/javascript:/i, "javascript:"],
  [/\bsetTimeout\s*\(\s*["'`]/, "string setTimeout"],
  [/\bsetInterval\s*\(\s*["'`]/, "string setInterval"],
  [/\bdocument\.write\s*\(/, "document.write"],
];
for (const [pattern, label] of forbidden) {
  const hits = served.filter((path) => pattern.test(readFileSync(path, "utf8")));
  check(`no ${label} in served scripts`, hits.length === 0,
    hits.map((path) => path.slice(root.length + 1)).join(", "));
}

// --- vercel.json: frame-ancestors header only ---------------------------------
const headerEntries = (vercel.headers ?? []).filter((entry) =>
  (entry.headers ?? []).some((header) => header.key === "Content-Security-Policy"));
check("exactly one CSP header entry in vercel.json", headerEntries.length === 1,
  `found ${headerEntries.length}`);
const cspHeaders = headerEntries.length ? headerEntries[0].headers.filter(
  (header) => header.key === "Content-Security-Policy") : [];
check("CSP header is exactly frame-ancestors 'none'",
  cspHeaders.length === 1 && cspHeaders[0].value === "frame-ancestors 'none'",
  cspHeaders.map((header) => header.value).join("; "));
check("CSP header entry covers every route",
  headerEntries.length === 1 && headerEntries[0].source === "/(.*)",
  headerEntries.length ? headerEntries[0].source : "none");

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log(`${total} passed`);
assert.equal(failed, 0);

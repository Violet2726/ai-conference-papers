// Regression tests for the settings dialog's information architecture
// (index.html, src/app.js, src/style.css). Run:
// node tests/settings_groups.test.mjs (from the repo root; no browser)
// Contract: settings are three groups in reading order -- 界面 (theme,
// text size), 阅读 (reader font, abstract leading), 本机数据与隐私.
// Every preference is the same segmented radio control. There is one
// size preference (文字大小): a separate 摘要字号 control duplicated it,
// since the abstract size already scales with the text scale.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const html = readFileSync(join(root, "index.html"), "utf8");
const appJs = readFileSync(join(root, "src", "app.js"), "utf8");
const css = readFileSync(join(root, "src", "style.css"), "utf8");

let failed = 0;
function check(name, ok, detail = "") {
  if (ok) console.log(`ok   ${name}`);
  else { failed++; console.log(`FAIL ${name}${detail ? `\n     ${detail}` : ""}`); }
}

const dialog = html.match(/<dialog id="settings-dialog"[\s\S]*?<\/dialog>/);
check("settings dialog exists", dialog !== null);
const body = dialog ? dialog[0] : "";

// --- three groups, in order -------------------------------------------------
const groups = [...body.matchAll(/<section class="settings-section"[^>]*><h3[^>]*>([^<]+)<\/h3>/g)]
  .map((match) => match[1]);
check("settings groups are 界面 / 阅读 / 本机数据与隐私 in order",
  JSON.stringify(groups) === JSON.stringify(["界面", "阅读", "本机数据与隐私"]),
  groups.join(" / "));

// --- each control sits in its group -----------------------------------------
function sectionOf(heading) {
  const start = body.indexOf(`>${heading}</h3>`);
  if (start < 0) return "";
  const rest = body.slice(start);
  const next = rest.indexOf('<section class="settings-section"', 1);
  return next < 0 ? rest : rest.slice(0, next);
}
for (const name of ["theme", "text-size"]) {
  check(`${name} is in the 界面 group`, sectionOf("界面").includes(`name="${name}"`));
}
for (const name of ["reader-font", "reader-leading"]) {
  check(`${name} is in the 阅读 group`, sectionOf("阅读").includes(`name="${name}"`));
}

// --- one size preference only ----------------------------------------------
check("no 摘要字号 control remains", !body.includes("摘要字号") && !body.includes('name="reader-size"'));
check("settings dialog has no <select> at all", !body.includes("<select"));
check("no reader-size wiring in app.js", !appJs.includes("reader-size") && !appJs.includes("keys.size"));
check("no data-reader-size rule in style.css", !css.includes("[data-reader-size"));

// --- group rhythm -------------------------------------------------------------
check("first settings group has no rule above it",
  css.includes("#settings-dialog .settings-section:first-child { padding-top: 0; border-top: 0; }"));

assert.equal(failed, 0, `${failed} check(s) failed`);
console.log("settings_groups: all checks passed");

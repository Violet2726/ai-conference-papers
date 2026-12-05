/* AI Conference Papers — final logic only.
   Data: same-origin assets/data/<slug>/<year>.json.gz, one compact
   JSON array per shard. No other data source.
   UX model: sticky search on top, faceted sidebar, paginated results,
   URL-synced state (?q=&venue=&year=&track=&topic=&presentation=&author=&sort=&page=&per=). */
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const TOTAL = 97155, SHARDS = 42;
const VENUES = ["NeurIPS", "ICML", "ICLR", "CVPR", "ICCV", "ACL", "AAAI", "KDD", "ACM MM", "WWW", "SIGIR"];
const SLUG = { "NeurIPS": "neurips", "ICML": "icml", "ICLR": "iclr", "CVPR": "cvpr", "ICCV": "iccv", "ACL": "acl", "AAAI": "aaai", "KDD": "kdd", "ACM MM": "acmmm", "WWW": "www", "SIGIR": "sigir" };
/* Compact record order: id, venue, year, title, authors, abstract,
   track, topic, presentation, url, pdf_url, doi, openreview_id */
const fmt = (n) => Number(n).toLocaleString("en-US");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const yieldUI = () => new Promise((r) => setTimeout(r, 0));
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

const papers = new Map();          // id -> paper object
const loaded = new Set();          // "slug/year"
let manifest = null;
let loadingAll = false, paused = false, loading = false, lastFailed = null;
/* Remembered loaded shards (localStorage): a refresh re-loads them
   automatically instead of asking the user to load again. */
const LOADED_KEY = "acp-loaded-shards-v1";
const readLoadedShards = () => { try { const v = JSON.parse(localStorage.getItem(LOADED_KEY) || "[]"); return Array.isArray(v) ? v.filter((k) => typeof k === "string") : []; } catch { return []; } };
const writeLoadedShards = (list) => { try { localStorage.setItem(LOADED_KEY, JSON.stringify(list)); } catch { /* storage unavailable: restore simply won't happen */ } };
const saveLoadedShards = () => writeLoadedShards([...loaded]);
function updateRestoreNote() {
  const el = $("#restore-note");
  if (!el) return;
  const n = readLoadedShards().length;
  el.hidden = n === 0;
  if (n) el.querySelector("span").textContent = `已记住 ${n} 个分片，下次打开自动恢复`;
}

/* ---- appearance: light / dark / auto (system), remembered in localStorage.
   apple.com itself ships no in-app toggle, but developer.apple.com does
   (Light / Dark / Auto); this site follows that pattern because the toggle
   was explicitly asked for. ---- */
const THEME_KEY = "acp-theme-v1";
const THEME_ORDER = ["auto", "light", "dark"];
const THEME_LABELS = { auto: "跟随系统", light: "浅色", dark: "深色" };
const THEME_ICONS = {
  auto: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 1 0 18Z" fill="currentColor" stroke="none"/></svg>',
  light: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
  dark: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3 7 7 0 0 0 21 12.8Z"/></svg>',
};
const readTheme = () => { let v = null; try { v = localStorage.getItem(THEME_KEY); } catch { /* no storage */ } return THEME_ORDER.includes(v) ? v : "auto"; };
const resolveTheme = (mode) => (mode === "dark" || (mode === "auto" && window.matchMedia("(prefers-color-scheme: dark)").matches) ? "dark" : "light");
function applyTheme(mode) {
  document.documentElement.dataset.theme = resolveTheme(mode);
  const b = $("#theme-btn");
  if (b) {
    b.innerHTML = THEME_ICONS[mode];
    const next = THEME_ORDER[(THEME_ORDER.indexOf(mode) + 1) % THEME_ORDER.length];
    b.setAttribute("aria-label", `外观：${THEME_LABELS[mode]}（点击切换为${THEME_LABELS[next]}）`);
    b.title = `外观：${THEME_LABELS[mode]}，点击切换为${THEME_LABELS[next]}`;
  }
}
function setTheme(mode) { try { localStorage.setItem(THEME_KEY, mode); } catch { /* storage unavailable: theme applies for this visit only */ } applyTheme(mode); }
window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (readTheme() === "auto") applyTheme("auto"); });
let lastResults = [], lastMs = 0, lastQuery = "";
let kbIndex = -1;
const compare = new Set();
let staged = null;               // drawer-mode filter staging (≤1023px): apply on "查看 N 个结果"
let lastFocused = null;
const inDrawerMode = () => window.innerWidth <= 1023;
const eff = () => staged || state;   // effective filter source: staged while the drawer is open
const snapshotFilters = () => ({ venue: state.venue, year: state.year, track: state.track, topic: state.topic, presentation: state.presentation, author: state.author, any: state.any });

/* ---- state (single source of truth, mirrored to the URL) ---- */
const state = {
  q: "", venue: "", year: "", track: "", topic: "", presentation: "", author: "",
  any: false, sort: "relevance", page: 1, per: 20,
};
const activeFilterCount = () => ["venue", "year", "track", "topic", "presentation", "author"].filter((k) => state[k]).length;

function toPaper(a) {
  return { id: a[0], venue: a[1], year: a[2], title: a[3], authors: a[4] || [], abstract: a[5], track: a[6], topic: a[7], presentation: a[8], url: a[9], pdf_url: a[10], doi: a[11], openreview_id: a[12] };
}
function stem(w) {
  if (w.length > 4 && w.endsWith("ies")) return w.slice(0, -3) + "y";
  if (w.length > 5 && w.endsWith("ing")) return w.slice(0, -3);
  if (w.length > 4 && w.endsWith("ed")) return w.slice(0, -2);
  if (w.length > 4 && w.endsWith("es")) return w.slice(0, -2);
  if (w.length > 3 && w.endsWith("s")) return w.slice(0, -1);
  return w;
}
function tokens(text) {
  return String(text || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").split(" ").filter(Boolean).map(stem);
}
function highlight(text, q) {
  let out = esc(text || "");
  const terms = (q || "").replace(/["*]/g, " ").split(/\s+/).filter((w) => w.length > 2);
  for (const t of new Set(terms)) out = out.replace(new RegExp("(" + t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + ")", "gi"), "<mark>$1</mark>");
  return out;
}
/* Display-only LaTeX cleanup. Titles/abstracts arrive with raw LaTeX (\texttt{FEROM}, \$OneMillion,
   \mathcal{A}^3, $\alpha$): 305 titles and 14,494 abstracts contain backslashes, and the commands were
   showing literally. Strip them to plain text for display only; BibTeX/RIS/CSV exports keep the raw title. */
const LATEX_SYM = { alpha: "α", beta: "β", gamma: "γ", delta: "δ", epsilon: "ε", varepsilon: "ε", zeta: "ζ", eta: "η", theta: "θ", vartheta: "θ", iota: "ι", kappa: "κ", lambda: "λ", mu: "μ", nu: "ν", xi: "ξ", pi: "π", rho: "ρ", sigma: "σ", varsigma: "ς", tau: "τ", upsilon: "υ", phi: "φ", varphi: "φ", chi: "χ", psi: "ψ", omega: "ω", Gamma: "Γ", Delta: "Δ", Theta: "Θ", Lambda: "Λ", Xi: "Ξ", Pi: "Π", Sigma: "Σ", Upsilon: "Υ", Phi: "Φ", Psi: "Ψ", Omega: "Ω", infty: "∞", ell: "ℓ", times: "×", pm: "±", mp: "∓", leq: "≤", geq: "≥", neq: "≠", approx: "≈", cdot: "·", ldots: "…", rightarrow: "→", leftarrow: "←", Rightarrow: "⇒", in: "∈", subset: "⊂", cup: "∪", cap: "∩", partial: "∂", nabla: "∇" };
const LATEX_SUP = { "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴", "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹", "-": "⁻", n: "ⁿ" };
const LATEX_SUB = { "0": "₀", "1": "₁", "2": "₂", "3": "₃", "4": "₄", "5": "₅", "6": "₆", "7": "₇", "8": "₈", "9": "₉", n: "ₙ" };
const LATEX_ESC = { "$": "", "%": "", "&": "", _: "", "{": "", "}": "", "#": "" };
/* ---- Rich LaTeX display (vendored KaTeX, offline-safe) ----
   Titles/abstracts carry real LaTeX (\texttt{FEROM}, $\ell_2$, \mathcal{A}^3, \begin{aligned}...).
   splitLatex() cuts text into plain runs and math fragments; math fragments render with KaTeX
   (throwOnError, so an unsupported fragment never shows KaTeX's red error — it falls back to
   cleanLatex plain text). When KaTeX failed to load, everything falls back to cleanLatex. */
const KATEX_BRACE = new Set("texttt textbf textit emph text mathrm mathbf mathcal mathbb mathit textrm textsf textsc underline operatorname boldsymbol mathscr mathfrak mathtt mathsf tilde acute grave breve bar hat check dot ddot vec sqrt frac tfrac dfrac binom dbinom log ln sin cos tan sec csc cot sinh cosh tanh coth lim limsup liminf sup inf max min arg deg det dim exp gcd hom ker Pr arcsin arccos arctan lg rm bf it sf tt cal Bbb widetilde widehat overline overleftarrow overrightarrow underbrace overbrace".split(" "));
const KATEX_BARE = new Set([...Object.keys(LATEX_SYM), "log", "ln", "sin", "cos", "tan", "sec", "csc", "cot", "sinh", "cosh", "tanh", "coth", "lim", "limsup", "liminf", "sup", "inf", "max", "min", "arg", "deg", "det", "dim", "exp", "gcd", "hom", "ker", "Pr", "arcsin", "arccos", "arctan", "lg", "oslash", "natural", "exists", "circ", "sharp", "star", "not", "textdegree", "L", "notin", "sim", "to", "sum", "top", "ge", "le", "ll", "ast", "mid", "uparrow", "downarrow", "Leftrightarrow", "iff", "ni", "propto", "equiv", "cong", "simeq", "perp", "parallel", "angle", "forall", "neg", "land", "lor", "oplus", "otimes", "odot", "div", "subseteq", "supset", "supseteq", "emptyset", "varnothing", "aleph", "hbar", "Re", "Im", "prime", "dagger", "ddagger", "prod", "int", "oint", "bigcup", "bigcap", "vdots", "ddots", "ne", "Leftarrow", "leftrightarrow", "mapsto", "hookrightarrow", "updownarrow", "nearrow", "searrow", "swarrow", "nwarrow", "triangle", "bot", "vdash", "models", "smile", "frown", "wr", "diamondsuit", "heartsuit", "clubsuit", "spadesuit", "surd", "amalg", "bullet", "cdots", "flat", "maltese", "S", "P", "copyright", "pounds", "dag", "ddag"]);
const KATEX_UNARY = new Set("tilde acute grave breve bar hat check dot ddot vec sqrt mathcal mathbb mathfrak mathscr mathrm mathbf mathit mathsf mathtt textrm textit textbf textsf texttt textsc rm bf it sf tt cal Bbb widetilde widehat overline overleftarrow overrightarrow".split(" "));
const TEXT_CMD_WRAP = { emph: "em", textit: "em", textbf: "strong", texttt: "code", underline: "u" };
function splitLatex(s) {
  // The data double-escapes LaTeX in 184 abstracts + 2 titles (\\mathcal instead of \mathcal):
  // collapse a doubled backslash back to one when it introduces a known command, so the
  // $...$ capture below does not hand KaTeX a line break (\\) followed by math variables.
  s = s.replace(/\\\\([a-zA-Z]+)/g, (m, word) => {
    for (let k = word.length; k > 0; k--) {
      const pre = word.slice(0, k);
      if (KATEX_BRACE.has(pre) || KATEX_BARE.has(pre)) return "\\" + word;
    }
    return m;
  });
  const out = [];
  let buf = "";
  const flush = () => { if (buf) { out.push({ t: "text", s: buf }); buf = ""; } };
  const pushMath = (m) => { flush(); if (m) out.push({ t: "math", s: m }); };
  const n = s.length;
  let i = 0;
  const readBalanced = (j) => {
    if (s[j] !== "{") return null;
    let depth = 0;
    for (let k = j; k < n; k++) {
      if (s[k] === "{") depth++;
      else if (s[k] === "}") { depth--; if (depth === 0) return [s.slice(j, k + 1), k + 1]; }
    }
    return null;
  };
  const readScripts = (j) => {
    let end = j;
    while (end < n && (s[end] === "^" || s[end] === "_")) {
      if (s[end + 1] === "{") { const r = readBalanced(end + 1); if (!r) break; end = r[1]; }
      else if (end + 1 < n && /[A-Za-z0-9]/.test(s[end + 1])) end += 2;
      else break;
    }
    return end;
  };
  const resolveCmd = (word) => {
    for (let k = word.length; k > 0; k--) {
      const pre = word.slice(0, k);
      if (KATEX_BRACE.has(pre) || KATEX_BARE.has(pre)) return [pre, k];
    }
    return [null, 0];
  };
  while (i < n) {
    const ch = s[i];
    if (ch === "$") {
      if (s[i + 1] === "$") {
        const close = s.indexOf("$$", i + 2);
        if (close > 0) { pushMath(s.slice(i + 2, close)); i = close + 2; continue; }
        buf += "$$"; i += 2; continue;
      }
      const close = s.indexOf("$", i + 1);
      if (close > 0) { pushMath(s.slice(i + 1, close)); i = close + 1; continue; }
      buf += "$"; i++; continue;
    }
    if (ch === "\\") {
      const nx = s[i + 1];
      if (nx && /[a-zA-Z]/.test(nx)) {
        let j = i + 1; while (j < n && /[a-zA-Z]/.test(s[j])) j++;
        const word = s.slice(i + 1, j);
        const [cmd, klen] = resolveCmd(word);
        if (!cmd) {
          // \href{url}{text} -> a real link; \url{url} -> a link showing the URL.
          if (word === "href" || word === "url") {
            let end = j;
            const r1 = s[end] === "{" ? readBalanced(end) : null;
            if (r1) {
              end = r1[1];
              const url = r1[0].slice(1, -1);
              if (word === "url") { flush(); out.push({ t: "link", href: url, s: url }); i = end; continue; }
              const r2 = s[end] === "{" ? readBalanced(end) : null;
              if (r2) { flush(); out.push({ t: "link", href: url, s: r2[0].slice(1, -1) }); i = r2[1]; continue; }
            }
          }
          let end = j;
          if (s[end] === "{") { const r = readBalanced(end); if (r) end = r[1]; }
          buf += cleanLatex(s.slice(i, end)); i = end; continue;
        }
        const cmdEnd = i + 1 + klen;
        if (cmd === "begin") {
          const r = readBalanced(cmdEnd);
          if (r) {
            const endTag = "\\end{" + r[0].slice(1, -1) + "}";
            const close = s.indexOf(endTag, r[1]);
            if (close >= 0) { pushMath(s.slice(i, close + endTag.length)); i = close + endTag.length; continue; }
          }
          buf += cleanLatex(s.slice(i, cmdEnd)); i = cmdEnd; continue;
        }
        if (KATEX_BRACE.has(cmd)) {
          // Text-mode commands (\emph, \textbf, \texttt, ...) wrap prose that may itself hold
          // math or \href — render their content recursively instead of feeding it to KaTeX.
          if (TEXT_CMD_WRAP[cmd] !== undefined || cmd === "text" || cmd === "textrm" || cmd === "textsf" || cmd === "textsc") {
            const r = readBalanced(cmdEnd);
            if (r) { flush(); out.push({ t: "rich", s: r[0].slice(1, -1), wrap: TEXT_CMD_WRAP[cmd] || "" }); i = r[1]; continue; }
          }
          let end = cmdEnd, frag = s.slice(i, cmdEnd);
          if (cmd === "frac" || cmd === "tfrac" || cmd === "dfrac" || cmd === "binom" || cmd === "dbinom") {
            for (let g = 0; g < 2; g++) { if (s[end] === "{") { const r = readBalanced(end); if (!r) break; frag += r[0]; end = r[1]; } else break; }
          } else if (cmd === "sqrt") {
            if (s[end] === "[") { const c = s.indexOf("]", end); if (c > 0) { frag += s.slice(end, c + 1); end = c + 1; } }
            if (s[end] === "{") { const r = readBalanced(end); if (r) { frag += r[0]; end = r[1]; } }
            else if (end < n && /[A-Za-z0-9]/.test(s[end])) { frag += s[end]; end++; }
          } else if (s[end] === "{") {
            const r = readBalanced(end); if (r) { frag += r[0]; end = r[1]; }
          } else if (KATEX_UNARY.has(cmd) && end < n && /[A-Za-z0-9]/.test(s[end])) {
            frag += s[end]; end++;
          }
          const se = readScripts(end);
          frag += s.slice(end, se); end = se;
          pushMath(frag); i = end; continue;
        }
        let frag = s.slice(i, cmdEnd), end = cmdEnd;
        if (cmd === "not" && s[end] === "\\") {
          let j2 = end + 1; while (j2 < n && /[a-zA-Z]/.test(s[j2])) j2++;
          const [cmd2, k2] = resolveCmd(s.slice(end + 1, j2));
          if (cmd2 && KATEX_BARE.has(cmd2)) { frag += s.slice(end, end + 1 + k2); end = end + 1 + k2; }
        }
        const se = readScripts(end);
        frag += s.slice(end, se); end = se;
        pushMath(frag); i = end; continue;
      }
      if (nx && "$%&#_{}".includes(nx)) { buf += nx; i += 2; continue; }
      if (nx === " ") { buf += " "; i += 2; continue; }
      i++; continue;
    }
    if (ch === "^" || ch === "_") {
      const last = out[out.length - 1];
      if (last && last.t === "math" && !buf && !last.s.includes("$")) {
        let end = i;
        if (s[i + 1] === "{") { const r = readBalanced(i + 1); if (r) end = r[1]; }
        else if (i + 1 < n && /[A-Za-z0-9]/.test(s[i + 1])) end = i + 2;
        if (end > i) { last.s += s.slice(i, end); i = end; continue; }
      }
      if (s[i + 1] === "{") { const r = readBalanced(i + 1); if (r) { buf += cleanLatex(s.slice(i, r[1])); i = r[1]; continue; } }
      if (i + 1 < n && /[A-Za-z0-9]/.test(s[i + 1])) { buf += cleanLatex(s.slice(i, i + 2)); i += 2; continue; }
      buf += ch; i++; continue;
    }
    if (ch === "~") { buf += " "; i++; continue; } // LaTeX ~ is a non-breaking space
    buf += ch; i++;
  }
  flush();
  return out;
}
function renderRichText(text, q) {
  return splitLatex(text || "").map((seg) => {
    if (seg.t === "text") return highlight(seg.s, q);
    if (seg.t === "rich") {
      const inner = renderRichText(seg.s, q);
      return seg.wrap ? `<${seg.wrap}>${inner}</${seg.wrap}>` : inner;
    }
    if (seg.t === "link") {
      return `<a href="${esc(seg.href)}" target="_blank" rel="noopener">${renderRichText(seg.s, q)}</a>`;
    }
    if (typeof katex !== "undefined") {
      try {
        const html = katex.renderToString(seg.s, { displayMode: false, throwOnError: true, strict: false });
        // KaTeX renders some unsupported input (e.g. \url without trust) as red error text
        // instead of throwing — never show that; fall back to plain text.
        if (!html.includes("katex-error") && !html.includes('mathcolor="#cc0000"')) return html;
      } catch { /* fall through to plain text */ }
    }
    return highlight(cleanLatex(seg.s), q);
  }).join("");
}
function cleanLatex(s) {
  if (!s) return s;
  let out = String(s);
  out = out.replace(/\\(?:cite[a-z]*|footnote)\{[^{}]*\}/g, "");
  out = out.replace(/\\href\{[^{}]*\}\{([^{}]*)\}/g, "$1");
  out = out.replace(/\\url\{([^{}]*)\}/g, "$1");
  out = out.replace(/\\(?:texttt|textbf|textit|emph|text|mathrm|mathbf|mathcal|mathbb|mathit|textrm|textsc|textsf|underline|operatorname|boldsymbol)\{([^{}]*)\}/g, "$1");
  out = out.replace(/\\([a-zA-Z]+)/g, (m, name) => {
    if (name === "eg") return "e.g.";
    if (name === "ie") return "i.e.";
    if (name === "etal") return "et al.";
    for (let i = name.length; i > 0; i--) {
      const pre = name.slice(0, i);
      if (LATEX_SYM[pre]) return LATEX_SYM[pre] + name.slice(i);
    }
    return "";
  });
  out = out.replace(/\\([%$&#_{}])/g, (_, c) => LATEX_ESC[c]);
  out = out.replace(/\$/g, "");
  out = out.replace(/\^\{([^{}]*)\}/g, (_, c) => [...c].map((ch) => LATEX_SUP[ch] ?? ch).join(""));
  out = out.replace(/\^([0-9n-])/g, (_, c) => LATEX_SUP[c] ?? c);
  out = out.replace(/_\{([^{}]*)\}/g, (_, c) => [...c].map((ch) => LATEX_SUB[ch] ?? ch).join(""));
  out = out.replace(/_([0-9n])/g, (_, c) => LATEX_SUB[c] ?? c);
  out = out.replace(/[{}]/g, "").replace(/\\/g, "").replace(/~/g, " ");
  for (const [c, ph] of Object.entries(LATEX_ESC)) out = out.split(ph).join(c);
  return out.replace(/\s+/g, " ").trim();
}
function bibtex(p) {
  const first = (p.authors[0] || "Unknown").trim().split(/\s+/).pop().replace(/[^A-Za-z]/g, "") || "unknown";
  // the key uses the cleaned title: the raw title may start with a LaTeX command
  // (e.g. \texttt{FEROM}) whose command name would otherwise leak into the key
  const word = (cleanLatex(p.title || "paper")).split(/[^A-Za-z0-9]+/).filter(Boolean)[0] || "paper";
  const lines = [`@inproceedings{${(first + p.year + word).toLowerCase()},`, `  title = {${p.title}},`, `  author = {${p.authors.join(" and ")}},`, `  booktitle = {Proceedings of ${p.venue} ${p.year}},`, `  year = {${p.year}},`];
  if (p.url) lines.push(`  url = {${p.url}},`);
  if (p.doi) lines.push(`  doi = {${p.doi}},`);
  lines.push("}");
  return lines.join("\n");
}
function ris(p) {
  const lines = ["TY  - CONF", `TI  - ${p.title}`];
  for (const a of p.authors) lines.push(`AU  - ${a}`);
  lines.push(`PY  - ${p.year}`, `T2  - Proceedings of ${p.venue} ${p.year}`);
  if (p.doi) lines.push(`DO  - ${p.doi}`);
  if (p.url) lines.push(`UR  - ${p.url}`);
  lines.push(`ID  - ${p.id}`, "ER  - ");
  return lines.join("\n");
}
function download(name, text, type = "text/plain") {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type })); a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
const csvCell = (v) => '"' + String(v ?? "").replace(/"/g, '""') + '"';
function exportPapers(list, kind, name) {
  if (!list.length) { alert("没有可导出的论文"); return; }
  const capped = list.slice(0, 5000);
  if (kind === "bib") download(name, capped.map(bibtex).join("\n\n"));
  else if (kind === "ris") download(name, capped.map(ris).join("\n"));
  else if (kind === "md") download(name, capped.map((p) => `## ${p.title}\n\n- ${p.venue} ${p.year} · ${p.track || ""} · ${p.presentation || ""}\n- 作者：${p.authors.join(", ")}\n- 链接：${p.url || ""}${p.pdf_url ? " · PDF：" + p.pdf_url : ""}\n\n${p.abstract || ""}\n`).join("\n"));
  else if (kind === "csv") download(name, ["id,venue,year,title,authors,track,topic,presentation,url,pdf_url,doi", ...capped.map((p) => [p.id, p.venue, p.year, p.title, p.authors.join("; "), p.track, p.topic, p.presentation, p.url, p.pdf_url, p.doi].map(csvCell).join(","))].join("\n"), "text/csv");
  else download(name, JSON.stringify(capped, null, 2), "application/json");
  if (list.length > 5000) alert(`结果共 ${fmt(list.length)} 篇，本次导出了前 5000 篇。`);
}

/* ---- scope / dashboard (manifest only) ---- */
function updateScope() {
  $("#scope").textContent = `已加载 ${fmt(papers.size)} / ${fmt(TOTAL)} 篇 · ${loaded.size} / ${SHARDS} 分片`;
  $("#progress-fill").style.width = (loaded.size / SHARDS * 100).toFixed(1) + "%";
  $("#filter-count").textContent = activeFilterCount();
}
async function loadManifest() {
  // Revalidate every visit: the manifest carries the per-shard hashes the
  // loader versions its fetches with, so a stale manifest would pin the
  // loader to stale shard URLs. It is a few KB; a 304 is cheap.
  const r = await fetch("assets/manifest.json", { cache: "no-cache" });
  if (!r.ok) throw new Error("manifest 加载失败");
  manifest = await r.json();
  $("#stat-total").textContent = fmt(manifest.totals.papers);
  $("#stat-abstract").textContent = fmt(manifest.totals.coverage.abstract);
  const matrix = {};
  for (const f of manifest.files) (matrix[f.venue] ||= {})[f.year] = f.papers;
  renderMatrix(matrix);
  const totals = {}, byYear = {};
  for (const f of manifest.files) { totals[f.venue] = (totals[f.venue] || 0) + f.papers; byYear[f.year] = (byYear[f.year] || 0) + f.papers; }
  const max = Math.max(...Object.values(totals), 1), box = $("#venue-bars");
  for (const v of [...VENUES].sort((a, b) => (totals[b] || 0) - (totals[a] || 0))) {
    const row = document.createElement("div"); row.className = "bar-row";
    row.innerHTML = `<span>${esc(v)}</span><div class="bar-track"><div class="bar-fill" style="width:${((totals[v] || 0) / max * 100).toFixed(1)}%"></div></div><span class="n">${fmt(totals[v])}</span>`;
    box.appendChild(row);
  }
  const yc = $("#year-chart"), ymax = Math.max(...Object.values(byYear), 1);
  for (const y of [2023, 2024, 2025, 2026]) {
    const col = document.createElement("div"); col.className = "year-col";
    col.innerHTML = `<span class="v">${fmt(byYear[y])}</span><div class="year-bar" style="height:${Math.max(8, (byYear[y] || 0) / ymax * 72)}px"></div><span class="y">${y}</span>`;
    yc.appendChild(col);
  }
  for (const v of VENUES) { const o = document.createElement("option"); o.value = v; o.textContent = v; $("#load-venue").appendChild(o); }
  refreshLoadYears();
  renderVenueYearFacets(totals, byYear);
}
function renderMatrix(matrix) {
  const box = $("#matrix"); box.innerHTML = "";
  box.appendChild(Object.assign(document.createElement("div"), { className: "mh" }));
  for (const y of [2023, 2024, 2025, 2026]) box.appendChild(Object.assign(document.createElement("div"), { className: "mh", textContent: y }));
  const all = Object.values(matrix).flatMap((o) => Object.values(o)), max = Math.max(...all, 1);
  for (const v of VENUES) {
    const lab = document.createElement("div"); lab.className = "vh"; lab.textContent = v; box.appendChild(lab);
    for (const y of [2023, 2024, 2025, 2026]) {
      const n = (matrix[v] || {})[y], c = document.createElement("div");
      c.className = "cell " + (n == null ? "" : n / max > .66 ? "s4" : n / max > .33 ? "s3" : n / max > .12 ? "s2" : "s1");
      c.textContent = n == null ? "—" : fmt(n);
      c.title = n == null ? `${v} ${y} 未举办` : `${v} ${y}：${fmt(n)} 篇`;
      if (n != null) c.onclick = async () => {
        closeDrawer();
        $("#load-venue").value = v; refreshLoadYears(); $("#load-year").value = String(y);
        showSkeletons();
        await loadShard(SLUG[v], y);
        state.venue = v; state.year = String(y); syncFacetUI();
        doSearch({ push: true });
        $("#results-col").scrollIntoView({ behavior: "smooth" });
      };
      box.appendChild(c);
    }
  }
}
function refreshLoadYears() {
  const v = $("#load-venue").value, years = v === "ICCV" ? [2023, 2025] : [2023, 2024, 2025, 2026];
  const el = $("#load-year"); el.innerHTML = "";
  for (const y of years) { const o = document.createElement("option"); o.value = y; o.textContent = y; el.appendChild(o); }
}

/* ---- loading: same-origin gz shards only ---- */
function showSkeletons() {
  const box = $("#results");
  $("#pager-top").innerHTML = ""; $("#pager-bottom").innerHTML = "";
  clearTimeout(showSkeletons.timer);
  showSkeletons.timer = setTimeout(() => {
    box.innerHTML = Array.from({ length: 3 }, () => '<div class="skel" aria-hidden="true"><i></i><i></i><i></i></div>').join("");
  }, 180);   // <200ms loads show nothing (avoids flashing)
}
async function loadShard(slug, year) {
  const key = `${slug}/${year}`;
  if (loaded.has(key)) { $("#load-status").textContent = `${key} 已加载`; return true; }
  if (typeof DecompressionStream === "undefined") throw new Error("浏览器不支持 gzip 解压，请用新版 Chrome / Edge / Firefox");
  const err = $("#load-error"); err.hidden = true;
  $("#load-status").classList.remove("ok");
  $("#load-status").textContent = `正在加载 ${key} 分片（${loaded.size + 1}/42）…`;
  try {
    // Shards are served immutable for a year: version the URL with the
    // manifest's per-shard hash, so a data fix is a new URL and reaches
    // browsers that already cached the old bytes. Falls back to the plain
    // URL when the manifest has no hash for the shard.
    const entry = manifest && manifest.files ? manifest.files.find((f) => f.path === `papers/${slug}/${year}.jsonl`) : null;
    const url = `assets/data/${slug}/${year}.json.gz` + (entry && entry.hash ? `?v=${entry.hash}` : "");
    const r = await fetch(url);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const buf = await r.arrayBuffer();
    let text;
    if (buf.byteLength >= 2 && new Uint8Array(buf)[0] === 0x1f && new Uint8Array(buf)[1] === 0x8b) {
      text = await new Response(new Blob([buf]).stream().pipeThrough(new DecompressionStream("gzip"))).text();
    } else {
      text = new TextDecoder().decode(buf);
    }
    const rows = JSON.parse(text);
    let added = 0;
    for (let i = 0; i < rows.length; i += 2500) {
      for (const row of rows.slice(i, i + 2500)) {
        const p = toPaper(row);
        if (!papers.has(p.id)) { papers.set(p.id, p); added++; }
      }
      updateScope(); await yieldUI();
    }
    loaded.add(key);
    lastFailed = null;
    saveLoadedShards();
    updateRestoreNote();
    // keep the load panel in sync with the shard that was just loaded, so the
    // venue/year selects never disagree with what is actually loaded
    const venueName = Object.keys(SLUG).find((k) => SLUG[k] === slug);
    if (venueName) { $("#load-venue").value = venueName; refreshLoadYears(); $("#load-year").value = String(year); }
    updateScope(); refreshFacets();
    $("#load-status").textContent = `${key} 已加载：${fmt(added)} 篇`;
    $("#load-status").classList.add("ok");
    return true;
  } catch (e) {
    lastFailed = key;
    err.hidden = false;
    err.innerHTML = `加载 ${key} 失败：${esc(e.message)} <button class="btn small" id="retry-load-btn">重试</button>`;
    $("#retry-load-btn").onclick = async () => { showSkeletons(); await loadShard(slug, year); doSearch({}); };
    $("#load-status").textContent = `加载 ${key} 失败`;
    return false;
  }
}
/* Restore the shards that were loaded in a previous visit, so a refresh
   does not ask the user to load them again. The shard files are cached by
   the browser (immutable, 1 year), so this re-fetches nothing over the
   network — it only decompresses and parses them again. */
async function restoreLoadedShards() {
  const saved = readLoadedShards().filter((k) => !loaded.has(k));
  if (!saved.length) return;
  loading = true;
  showSkeletons();
  $("#load-status").textContent = `正在恢复上次加载的 ${saved.length} 个分片…`;
  const failed = [];
  for (const key of saved) {
    const [slug, y] = key.split("/");
    if (!(await loadShard(slug, y))) failed.push(key);
  }
  loading = false;
  if (failed.length) writeLoadedShards(readLoadedShards().filter((k) => !failed.includes(k)));
  updateRestoreNote();
}
async function loadAll() {
  if (loadingAll) return;
  loadingAll = true; paused = false;
  $("#pause-btn").hidden = false; $("#pause-btn").textContent = "暂停";
  $("#load-all-btn").disabled = true;
  showSkeletons();
  let ok = 0, fail = 0;
  for (const f of manifest.files) {
    if (paused) break;
    const slug = SLUG[f.venue];
    if (loaded.has(`${slug}/${f.year}`)) { ok++; continue; }
    if (await loadShard(slug, f.year)) ok++; else fail++;
  }
  loadingAll = false;
  $("#pause-btn").hidden = true; $("#load-all-btn").disabled = false;
  $("#load-status").textContent = paused ? `已暂停：已加载 ${ok} 个分片，失败 ${fail} 个` : `加载全部结束：成功 ${ok} 个分片，失败 ${fail} 个`;
  doSearch({});
}
$("#pause-btn").onclick = () => { paused = true; $("#pause-btn").textContent = "已暂停"; };
$("#load-one-btn").onclick = async () => {
  if (loading) return; loading = true;
  showSkeletons();
  await loadShard(SLUG[$("#load-venue").value], $("#load-year").value);
  loading = false; doSearch({});
};
$("#load-all-btn").onclick = loadAll;
$("#theme-btn").onclick = () => setTheme(THEME_ORDER[(THEME_ORDER.indexOf(readTheme()) + 1) % THEME_ORDER.length]);
$("#restore-clear").onclick = () => { writeLoadedShards([]); updateRestoreNote(); };
$("#load-venue").addEventListener("change", refreshLoadYears);

/* ---- facets (sidebar, with counts) ---- */
function facetButton(value, count, active, onClick) {
  const b = document.createElement("button");
  b.className = "facet-opt"; b.type = "button";
  b.setAttribute("aria-pressed", active ? "true" : "false");
  b.innerHTML = `<span>${esc(value)}</span>${count != null ? `<span class="n">${fmt(count)}</span>` : ""}`;
  b.onclick = onClick;
  return b;
}
function renderVenueYearFacets(venueTotals, yearTotals) {
  const vb = $("#facet-venue"), yb = $("#facet-year");
  for (const v of VENUES) vb.appendChild(facetButton(v, venueTotals[v] || 0, false, () => toggleFacet("venue", v)));
  for (const y of [2023, 2024, 2025, 2026]) yb.appendChild(facetButton(String(y), yearTotals[y] || 0, false, () => toggleFacet("year", String(y))));
}
function renderFacetList(el, entries, key, limit = 12) {
  const cur = eff()[key];
  el.innerHTML = "";
  if (!entries.length) { el.innerHTML = '<div class="facet-empty">加载分片后显示</div>'; return; }
  const sorted = [...entries].sort((a, b) => b[1] - a[1]);
  const shown = sorted.slice(0, limit);
  for (const [v, n] of shown) el.appendChild(facetButton(v, n, cur === v, () => toggleFacet(key, v)));
  if (sorted.length > limit) {
    const more = document.createElement("button");
    more.className = "facet-opt"; more.type = "button";
    more.innerHTML = `<span>显示全部 ${sorted.length} 项</span>`;
    more.onclick = () => renderFacetList(el, entries, key, sorted.length);
    el.appendChild(more);
  }
}
function refreshFacets() {
  const tracks = new Map(), topics = new Map(), pres = new Map();
  for (const p of papers.values()) {
    if (p.track) tracks.set(p.track, (tracks.get(p.track) || 0) + 1);
    if (p.topic) topics.set(p.topic, (topics.get(p.topic) || 0) + 1);
    if (p.presentation) pres.set(p.presentation, (pres.get(p.presentation) || 0) + 1);
  }
  renderFacetList($("#facet-track"), [...tracks.entries()], "track");
  renderFacetList($("#facet-topic"), [...topics.entries()], "topic");
  const presOrder = ["Oral", "Spotlight", "Poster"];
  renderFacetList($("#facet-presentation"), [...pres.entries()].sort((a, b) => presOrder.indexOf(a[0]) - presOrder.indexOf(b[0])), "presentation", 10);
  syncFacetUI();
}
function toggleFacet(key, value) {
  const target = inDrawerMode() ? (staged || (staged = snapshotFilters())) : state;
  target[key] = target[key] === value ? "" : value;
  if (key === "year" && target.year && !["2023", "2024", "2025", "2026"].includes(target.year)) target.year = "";
  syncFacetUI();
  if (inDrawerMode()) updateDrawerBar();   // staged: apply only via "查看 N 个结果"
  else doSearch({ push: true });
}
function syncFacetUI() {
  const f = eff();
  for (const [sel, key] of [["#facet-venue", "venue"], ["#facet-year", "year"], ["#facet-track", "track"], ["#facet-topic", "topic"], ["#facet-presentation", "presentation"]]) {
    $$(sel + " .facet-opt").forEach((b) => {
      const label = b.querySelector("span").textContent;
      b.setAttribute("aria-pressed", f[key] && f[key] === label ? "true" : "false");
    });
  }
  $("#f-author").value = f.author;
  $("#f-any").checked = f.any;
  $("#f-sort").value = state.sort;
  $("#f-per").value = String(state.per);
  renderActiveChips();
  updateScope();
}
function renderActiveChips() {
  const box = $("#active-chips"); box.innerHTML = "";
  const labels = { venue: "会议", year: "年份", track: "轨道", topic: "方向", presentation: "报告形式", author: "作者" };
  for (const k of ["venue", "year", "track", "topic", "presentation", "author"]) {
    if (!state[k]) continue;
    const c = document.createElement("span");
    c.className = "fchip";
    c.innerHTML = `${labels[k]}：${esc(state[k])} <button aria-label="移除该过滤">×</button>`;
    c.querySelector("button").onclick = () => { state[k] = ""; syncFacetUI(); doSearch({ push: true }); };
    box.appendChild(c);
  }
  if (state.q) {
    const c = document.createElement("span");
    c.className = "fchip";
    c.innerHTML = `关键词：${esc(state.q)} <button aria-label="清除关键词">×</button>`;
    c.querySelector("button").onclick = () => { state.q = ""; $("#top-search").value = ""; doSearch({ push: true }); };
    box.appendChild(c);
  }
}
$("#clear-filters-btn").onclick = () => {
  const target = inDrawerMode() ? (staged || (staged = snapshotFilters())) : state;
  for (const k of ["venue", "year", "track", "topic", "presentation", "author"]) target[k] = "";
  target.any = false;
  syncFacetUI();
  if (inDrawerMode()) updateDrawerBar();
  else doSearch({ push: true });
};
$("#f-author").addEventListener("change", () => {
  if (inDrawerMode()) { (staged || (staged = snapshotFilters())).author = $("#f-author").value.trim(); syncFacetUI(); updateDrawerBar(); }
  else { state.author = $("#f-author").value.trim(); doSearch({ push: true }); }
});
$("#f-any").addEventListener("change", () => {
  if (inDrawerMode()) { (staged || (staged = snapshotFilters())).any = $("#f-any").checked; syncFacetUI(); updateDrawerBar(); }
  else { state.any = $("#f-any").checked; doSearch({ push: true }); }
});
$$(".facet-title").forEach((t) => t.addEventListener("click", () => {
  const list = t.nextElementSibling, open = t.getAttribute("aria-expanded") !== "false";
  t.setAttribute("aria-expanded", String(!open));
  list.classList.toggle("collapsed", open);
}));

/* ---- search (loaded papers only) ---- */
function parseQuery(q) {
  const phrases = [], terms = [];
  let rest = q.replace(/"([^"]+)"/g, (_, p) => { phrases.push(p.toLowerCase()); return " "; });
  for (const t of rest.split(/\s+/).filter(Boolean)) terms.push(t);
  return { phrases, terms };
}
function matchPaper(p, { phrases, terms }, any) {
  const title = (p.title || "").toLowerCase(), abs = (p.abstract || "").toLowerCase(), top = (p.topic || "").toLowerCase(), auth = p.authors.join(" ").toLowerCase();
  const checkPhrase = (ph) => {
    let s = 0;
    if (title.includes(ph)) s += 6; if (top.includes(ph)) s += 2; if (abs.includes(ph)) s += 1; if (auth.includes(ph)) s += 2;
    return s;
  };
  const checkTerm = (t) => {
    const prefix = t.endsWith("*"), raw = t.replace(/\*+$/, "").toLowerCase(), st = stem(raw);
    if (!st) return 0;
    const titleTokens = tokens(title), absTokens = tokens(abs), topTokens = tokens(top), authTokens = tokens(auth);
    const has = (arr) => prefix ? arr.some((w) => w.startsWith(st)) : arr.includes(st);
    let s = 0;
    if (has(titleTokens)) s += 6; if (has(topTokens)) s += 2; if (has(absTokens)) s += 1; if (has(authTokens)) s += 2;
    return s;
  };
  const parts = [...phrases.map(checkPhrase), ...terms.map(checkTerm)];
  if (!parts.length) return 0;
  if (any) { const s = Math.max(...parts); return s > 0 ? s : -1; }
  if (parts.some((s) => s === 0)) return -1;
  return parts.reduce((a, b) => a + b, 0);
}
/* Filter + score the loaded papers for a given filter set and query (shared by search and the drawer "查看 N 个结果" count). */
function filterPapers(f, q) {
  const parsed = parseQuery(q);
  const out = [];
  for (const p of papers.values()) {
    if (f.venue && p.venue !== f.venue) continue;
    if (f.year && String(p.year) !== f.year) continue;
    if (f.track && p.track !== f.track) continue;
    if (f.topic && p.topic !== f.topic) continue;
    if (f.presentation && p.presentation !== f.presentation) continue;
    if (f.author && !p.authors.join(" ").toLowerCase().includes(f.author.toLowerCase())) continue;
    const score = q ? matchPaper(p, parsed, f.any) : 0;
    if (q && score < 0) continue;
    out.push({ ...p, score });
  }
  return out;
}
function doSearch({ resetPage = true, push = false, saveRecent = false } = {}) {
  const t0 = performance.now();
  const q = state.q.trim();
  const out = filterPapers(state, q);
  out.sort((a, b) => state.sort === "title" ? a.title.localeCompare(b.title) : state.sort === "year-desc" ? b.year - a.year || a.title.localeCompare(b.title) : state.sort === "year-asc" ? a.year - b.year || a.title.localeCompare(b.title) : (b.score - a.score) || b.year - a.year || a.title.localeCompare(b.title));
  lastResults = out; lastMs = Math.round(performance.now() - t0); lastQuery = q;
  const totalPages = Math.max(1, Math.ceil(out.length / state.per));
  if (resetPage) state.page = 1;
  state.page = Math.min(state.page, totalPages);
  kbIndex = -1;
  syncUrl(push);
  renderResults();
  renderActiveChips();
  updateScope();
  if (saveRecent && q) addRecent();
}
function renderResults() {
  clearTimeout(showSkeletons.timer);
  const box = $("#results");
  const total = lastResults.length;
  const totalPages = Math.max(1, Math.ceil(total / state.per));
  const start = (state.page - 1) * state.per, end = Math.min(start + state.per, total);
  const scopeText = `已加载 ${fmt(papers.size)} 篇（${loaded.size} / ${SHARDS} 分片）`;
  $("#result-count").textContent = total
    ? `Showing ${fmt(start + 1)}–${fmt(end)} of ${fmt(total)} results${lastQuery ? ` for “${lastQuery}”` : ""} · ${scopeText}`
    : `共 0 篇 · ${scopeText}`;
  $("#result-ms").textContent = total ? `用时 ${lastMs} ms` : "";
  renderPagers(totalPages);
  if (loadingAll || loading) { /* skeletons already shown by the loader */ return; }
  if (!loaded.size) { renderEmpty("not-loaded"); return; }
  if (!total) { renderEmpty("no-results"); return; }
  box.innerHTML = "";
  lastResults.slice(start, end).forEach((p, i) => box.appendChild(paperCard(p, i)));
}
function renderPagers(totalPages) {
  for (const id of ["#pager-top", "#pager-bottom"]) {
    const el = $(id); el.innerHTML = "";
    if (totalPages <= 1) continue;
    const mk = (label, page, opts = {}) => {
      const b = document.createElement("button");
      b.textContent = label; b.disabled = !!opts.disabled;
      if (opts.current) b.setAttribute("aria-current", "page");
      if (!opts.disabled && !opts.current) b.onclick = () => { state.page = page; doSearch({ resetPage: false, push: true }); $("#results-col").scrollIntoView({ behavior: "smooth" }); };
      el.appendChild(b);
    };
    mk("‹ 上一页", state.page - 1, { disabled: state.page <= 1 });
    const pages = totalPages <= 7 ? [...Array(totalPages)].map((_, i) => i + 1)
      : [1, ...([state.page - 1, state.page, state.page + 1].filter((p) => p > 1 && p < totalPages)), totalPages];
    let prev = 0;
    for (const p of [...new Set(pages)].sort((a, b) => a - b)) {
      if (p - prev > 1) { const s = document.createElement("span"); s.className = "ellipsis"; s.textContent = "…"; el.appendChild(s); }
      mk(String(p), p, { current: p === state.page });
      prev = p;
    }
    mk("下一页 ›", state.page + 1, { disabled: state.page >= totalPages });
  }
}
function renderEmpty(kind) {
  const box = $("#results");
  if (kind === "not-loaded") {
    box.innerHTML = `<div class="empty"><h3>还没有加载任何分片</h3><p>数据按会议 + 年份分片存放，先加载再检索。已加载的论文才能搜到。</p><div class="row"><button class="btn primary" id="empty-load-all">加载全部 42 个分片</button><button class="btn" id="empty-load-one">加载 NeurIPS 2026</button></div></div>`;
    $("#empty-load-all").onclick = loadAll;
    $("#empty-load-one").onclick = async () => { showSkeletons(); await loadShard("neurips", 2026); doSearch({}); };
    return;
  }
  const blocking = [];
  if (state.venue) blocking.push(`会议 ${state.venue}`);
  if (state.year) blocking.push(`年份 ${state.year}`);
  if (state.track) blocking.push(`轨道 ${state.track}`);
  if (state.topic) blocking.push(`方向 ${state.topic}`);
  if (state.presentation) blocking.push(`报告形式 ${state.presentation}`);
  if (state.author) blocking.push(`作者 ${state.author}`);
  const missing = [];
  if (state.venue && state.year && !loaded.has(`${SLUG[state.venue]}/${state.year}`)) missing.push(`${state.venue} ${state.year}`);
  else if (state.venue && ![2023, 2024, 2025, 2026].some((y) => loaded.has(`${SLUG[state.venue]}/${y}`))) missing.push(`${state.venue} 全部年份`);
  box.innerHTML = `<div class="empty"><h3>没有找到匹配${lastQuery ? ` “${esc(lastQuery)}” ` : ""}的论文</h3><p>${blocking.length ? `当前过滤：${esc(blocking.join(" · "))}。` : "当前没有过滤条件。"}检索范围：已加载 ${fmt(papers.size)} 篇（${loaded.size} / ${SHARDS} 分片）${missing.length ? `，${esc(missing.join("、"))} 分片尚未加载` : ""}。</p><div class="row">${missing.length ? `<button class="btn primary" id="empty-load-missing">加载 ${esc(missing.join("、"))}</button>` : ""}<button class="btn" id="empty-clear">清除全部过滤</button><button class="btn" id="empty-short">只搜关键词</button></div><p class="muted small" style="margin-top:14px">也可以试试热门主题：</p><div class="row">${["diffusion", "multi-agent debate", "retrieval augmented generation"].map((t) => `<button class="chip" data-q="${t}">${t}</button>`).join("")}</div></div>`;
  if (missing.length) $("#empty-load-missing").onclick = async () => {
    showSkeletons();
    if (state.venue && state.year) await loadShard(SLUG[state.venue], state.year);
    else if (state.venue) for (const y of [2023, 2024, 2025, 2026]) { if (state.venue === "ICCV" && ![2023, 2025].includes(y)) continue; await loadShard(SLUG[state.venue], y); }
    doSearch({});
  };
  $("#empty-clear").onclick = () => { for (const k of ["venue", "year", "track", "topic", "presentation", "author"]) state[k] = ""; syncFacetUI(); doSearch({ push: true }); };
  $("#empty-short").onclick = () => { for (const k of ["venue", "year", "track", "topic", "presentation", "author"]) state[k] = ""; syncFacetUI(); doSearch({ push: true }); };
  box.querySelectorAll(".chip").forEach((c) => c.addEventListener("click", () => { state.q = c.dataset.q; $("#top-search").value = state.q; doSearch({ push: true, saveRecent: true }); }));
}

/* ---- result cards ---- */
function authorButtons(p) {
  const shown = p.authors.slice(0, 5);
  const wrap = document.createElement("span");
  shown.forEach((a, i) => {
    const b = document.createElement("button");
    b.className = "linklike"; b.type = "button"; b.textContent = a;
    b.onclick = () => { state.author = a; syncFacetUI(); doSearch({ push: true }); };
    wrap.appendChild(b);
    if (i < shown.length - 1) wrap.appendChild(document.createTextNode(", "));
  });
  if (p.authors.length > 5) wrap.appendChild(document.createTextNode(` 等 ${p.authors.length} 位作者`));
  return wrap;
}
function paperCard(p, index) {
  const el = document.createElement("article"); el.className = "card";
  if (index === kbIndex) el.classList.add("kb-focus");
  const pres = p.presentation ? `<span class="badge">${esc(p.presentation)}</span>` : "";
  const links = [
    p.url ? `<a class="ext-link" href="${esc(p.url)}" target="_blank" rel="noopener">论文页 ↗</a>` : "",
    p.pdf_url ? `<a class="ext-link" href="${esc(p.pdf_url)}" target="_blank" rel="noopener">PDF ↗</a>` : "",
    p.doi ? `<a class="ext-link" href="https://doi.org/${esc(p.doi)}" target="_blank" rel="noopener">DOI ↗</a>` : "",
    p.openreview_id ? `<a class="ext-link" href="https://openreview.net/forum?id=${esc(p.openreview_id)}" target="_blank" rel="noopener">OpenReview ↗</a>` : "",
  ].filter(Boolean).join("");
  el.innerHTML = `
    <div class="card-head">
      <h4><a href="#paper=${encodeURIComponent(p.id)}" data-detail="${esc(p.id)}">${renderRichText(p.title, lastQuery)}</a></h4>
      <span class="venue-tag">${esc(p.venue)} · ${p.year}</span>
    </div>
    <div class="meta"><span>${esc(p.track || "")}</span>${pres}<span>${esc(p.topic || "")}</span>${p.score ? `<span>相关度 ${p.score}</span>` : ""}</div>
    <div class="meta authors"></div>
    <p class="abs">${renderRichText(p.abstract || "（无摘要）", lastQuery)}</p>
    <div class="card-actions">
      <div class="group"><button class="abs-toggle" type="button">▽ 展开摘要</button>${links}
        <button class="quiet" data-detail="${esc(p.id)}">详情</button>
        <button class="quiet bib-btn" data-bib="${esc(p.id)}">复制 BibTeX</button>
      </div>
      <div class="group">
        <button class="quiet list-btn${inList(p.id) ? " on" : ""}" data-list="${esc(p.id)}">${inList(p.id) ? "★ 已在清单" : "☆ 加入清单"}</button>
        <button class="quiet" data-compare="${esc(p.id)}" aria-pressed="${compare.has(p.id)}">${compare.has(p.id) ? "✓ 比较中" : "比较"}</button>
      </div>
    </div>`;
  el.querySelector(".authors").appendChild(authorButtons(p));
  el.querySelector(".abs-toggle").onclick = (e) => {
    const abs = el.querySelector(".abs"), btn = e.currentTarget;
    const open = abs.classList.toggle("expanded");
    btn.textContent = open ? "△ 收起摘要" : "▽ 展开摘要";
  };
  el.querySelectorAll("[data-detail]").forEach((b) => b.addEventListener("click", (e) => { e.preventDefault(); openDetail(p.id); }));
  el.querySelectorAll("[data-list]").forEach((b) => b.addEventListener("click", () => toggleList(p)));
  el.querySelectorAll("[data-bib]").forEach((b) => b.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(bibtex(p)); b.textContent = "已复制 ✓"; setTimeout(() => { b.textContent = "复制 BibTeX"; }, 1200); }
    catch { alert(bibtex(p)); }
  }));
  el.querySelector("[data-compare]").addEventListener("click", () => {
    if (compare.has(p.id)) compare.delete(p.id);
    else {
      if (compare.size >= 5) { alert("比较最多选 5 篇"); return; }
      compare.add(p.id);
    }
    // the same paper can appear twice on the page (results + reading list):
    // update every copy, not just the one that was clicked
    syncCompareButtons(p.id);
    updateCompareTray();
  });
  return el;
}

/* ---- cards / detail / reading list ---- */
const LIST_KEY = "acp-reading-list-v1";
const getList = () => { try { return JSON.parse(localStorage.getItem(LIST_KEY) || "[]"); } catch { return []; } };
function setList(l) { localStorage.setItem(LIST_KEY, JSON.stringify(l)); updateListUI(); }
const inList = (id) => getList().some((p) => p.id === id);
function toggleList(p) {
  const l = getList(), i = l.findIndex((x) => x.id === p.id);
  if (i >= 0) l.splice(i, 1); else l.push(p);
  setList(l); renderResults(); updateListUI();
}
function updateListUI() {
  const l = getList();
  $("#list-count").textContent = l.length;
  $$(".export-count").forEach((s) => { s.textContent = l.length; });
  const box = $("#reading-list");
  box.innerHTML = l.length ? "" : '<p class="muted">清单还是空的。在结果里点「☆ 加入清单」收藏论文。</p>';
  for (const p of l) box.appendChild(paperCard(p, -1));
}
function relatedPapers(p) {
  const out = { venueTrack: [], author: [], topic: [] };
  const authors = new Set(p.authors);
  for (const q of papers.values()) {
    if (q.id === p.id) continue;
    if (out.venueTrack.length < 5 && q.venue === p.venue && q.track && q.track === p.track) out.venueTrack.push(q);
    if (out.author.length < 5 && q.authors.some((a) => authors.has(a))) out.author.push(q);
    if (out.topic.length < 5 && q.topic && q.topic === p.topic) out.topic.push(q);
    if (out.venueTrack.length >= 5 && out.author.length >= 5 && out.topic.length >= 5) break;
  }
  return out;
}
function relatedSection(title, list) {
  if (!list.length) return "";
  return `<div class="related"><h4>${title}</h4><ul>${list.map((q) => `<li><a href="#paper=${encodeURIComponent(q.id)}" data-related="${esc(q.id)}">${renderRichText(q.title)}</a><span class="rmeta">${esc(q.venue)} ${q.year}</span></li>`).join("")}</ul></div>`;
}
let detailId = null;
function openDetail(id) {
  lastFocused = document.activeElement;
  const p = papers.get(id) || getList().find((x) => x.id === id);
  const body = $("#modal-body");
  if (!p) {
    body.innerHTML = `<h3>这篇论文所在分片尚未加载</h3><p class="muted">详情需要先加载它所在的分片。点下面按钮加载全部 42 个分片，然后再打开它。</p><div class="row" style="display:flex;gap:10px;margin-top:12px"><button class="btn primary" id="modal-load-all">加载全部并打开</button></div>`;
    $("#modal").hidden = false; detailId = id;
    $("#modal-load-all").onclick = async () => { $("#modal").hidden = true; showSkeletons(); await loadAll(); openDetail(id); };
    $("#modal-load-all").focus();
    return;
  }
  detailId = id;
  const idx = lastResults.findIndex((x) => x.id === id);
  const rel = relatedPapers(p);  body.innerHTML = `
    <h3>${renderRichText(p.title)}</h3>
    <div class="meta"><span class="mono">${esc(p.venue)} · ${p.year}</span><span>${esc(p.track || "")}</span><span>${esc(p.presentation || "")}</span><span>${esc(p.topic || "")}</span></div>
    <dl class="kv">
      <dt>作者</dt><dd class="detail-authors"></dd>
      <dt>论文 ID</dt><dd><code>${esc(p.id)}</code></dd>
      ${p.doi ? `<dt>DOI</dt><dd><a href="https://doi.org/${esc(p.doi)}" target="_blank" rel="noopener">${esc(p.doi)}</a></dd>` : ""}
      ${p.openreview_id ? `<dt>OpenReview</dt><dd><a href="https://openreview.net/forum?id=${esc(p.openreview_id)}" target="_blank" rel="noopener">${esc(p.openreview_id)}</a></dd>` : ""}
    </dl>
    <h4>摘要</h4><p class="full-abs">${renderRichText(p.abstract || "（无摘要）")}</p>
    <div class="card-actions" style="margin:12px 0">
      <div class="group">
        ${p.url ? `<a class="ext-link" href="${esc(p.url)}" target="_blank" rel="noopener">论文页 ↗</a>` : ""}
        ${p.pdf_url ? `<a class="ext-link" href="${esc(p.pdf_url)}" target="_blank" rel="noopener">PDF ↗</a>` : ""}
        <button class="quiet bib-btn" id="modal-copy-bib">复制 BibTeX</button>
        <button class="quiet bib-btn" id="modal-copy-ris">复制 RIS</button>
      </div>
      <div class="group">
        <button class="quiet list-btn${inList(p.id) ? " on" : ""}" id="modal-list">${inList(p.id) ? "★ 已在清单" : "☆ 加入清单"}</button>
        ${idx > 0 ? `<button class="quiet" id="modal-prev">← 上一篇</button>` : ""}
        ${idx >= 0 && idx < lastResults.length - 1 ? `<button class="quiet" id="modal-next">下一篇 →</button>` : ""}
      </div>
    </div>
    <h4>BibTeX</h4><pre>${esc(bibtex(p))}</pre>
    ${relatedSection("同会议 · 同轨道", rel.venueTrack)}
    ${relatedSection("同作者", rel.author)}
    ${relatedSection("同研究方向", rel.topic)}`;
  const ad = body.querySelector(".detail-authors");
  p.authors.forEach((a, i) => {
    const b = document.createElement("button");
    b.className = "linklike"; b.type = "button"; b.textContent = a;
    b.onclick = () => { closeModal(); state.author = a; syncFacetUI(); doSearch({ push: true }); $("#results-col").scrollIntoView({ behavior: "smooth" }); };
    ad.appendChild(b);
    if (i < p.authors.length - 1) ad.appendChild(document.createTextNode(", "));
  });
  body.querySelectorAll("[data-related]").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); openDetail(a.dataset.related); }));
  $("#modal-list").onclick = () => { toggleList(p); const b = $("#modal-list"); b.textContent = inList(p.id) ? "★ 已在清单" : "☆ 加入清单"; b.classList.toggle("on", inList(p.id)); };
  $("#modal-copy-bib").onclick = async () => { try { await navigator.clipboard.writeText(bibtex(p)); $("#modal-copy-bib").textContent = "已复制 ✓"; } catch { alert(bibtex(p)); } };
  $("#modal-copy-ris").onclick = async () => { try { await navigator.clipboard.writeText(ris(p)); $("#modal-copy-ris").textContent = "已复制 ✓"; } catch { alert(ris(p)); } };
  const prev = $("#modal-prev"), next = $("#modal-next");
  if (prev) prev.onclick = () => openDetail(lastResults[idx - 1].id);
  if (next) next.onclick = () => openDetail(lastResults[idx + 1].id);
  $("#modal").hidden = false;
  try { history.replaceState(null, "", `#paper=${encodeURIComponent(id)}`); } catch { /* ignore */ }
  $("#modal-close").focus();
}
function closeModal() {
  $("#modal").hidden = true; detailId = null;
  try { history.replaceState(null, "", location.pathname + location.search); } catch { /* ignore */ }
  if (lastFocused && lastFocused.focus) lastFocused.focus();
}
$("#modal-close").onclick = closeModal;
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal") closeModal(); });

/* ---- compare view ---- */
function syncCompareButtons(id) {
  $$(`[data-compare="${id}"]`).forEach((b) => {
    b.setAttribute("aria-pressed", String(compare.has(id)));
    b.textContent = compare.has(id) ? "✓ 比较中" : "比较";
  });
}
function updateCompareTray() {
  const t = $("#compare-tray");
  t.hidden = compare.size === 0;
  $("#compare-count").textContent = compare.size;
  $("#compare-open-btn").disabled = compare.size < 2;
  // keep the fixed tray from covering the footer text at the bottom of the page
  document.body.classList.toggle("has-compare-tray", compare.size > 0);
}
$("#compare-clear-btn").onclick = () => { compare.clear(); updateCompareTray(); renderResults(); updateListUI(); };
$("#compare-open-btn").onclick = () => {
  const list = [...compare].map((id) => papers.get(id) || getList().find((x) => x.id === id)).filter(Boolean);
  const rows = [
    ["会议", (p) => p.venue], ["年份", (p) => p.year], ["轨道", (p) => p.track || "—"],
    ["报告形式", (p) => p.presentation || "—"], ["研究方向", (p) => p.topic || "—"],
    ["作者", (p) => p.authors.join(", ")], ["摘要首句", (p) => (p.abstract || "（无摘要）").split(/(?<=[.!?])\s/)[0]],
  ];
  // hide rows where every paper has the same value — they dilute the comparison;
  // the CSV export below still keeps all rows
  const rowVals = rows.map(([label, fn]) => [label, list.map((p) => String(fn(p)))]);
  const shown = rowVals.filter(([, vals]) => new Set(vals).size > 1);
  const hiddenLabels = rowVals.filter(([, vals]) => new Set(vals).size === 1).map(([label]) => label);
  $("#compare-body").innerHTML = `<h3>比较 ${list.length} 篇论文</h3>
    <table class="compare-table"><tr><th></th>${list.map((p) => `<th>${renderRichText(p.title)}</th>`).join("")}</tr>
    ${shown.map(([label, vals]) => `<tr><td>${label}</td>${vals.map((v) => `<td>${esc(v)}</td>`).join("")}</tr>`).join("")}
    <tr><td>链接</td>${list.map((p) => `<td>${p.pdf_url ? `<a href="${esc(p.pdf_url)}" target="_blank" rel="noopener">PDF ↗</a>` : ""} ${p.url ? `<a href="${esc(p.url)}" target="_blank" rel="noopener">论文页 ↗</a>` : ""}</td>`).join("")}</tr></table>
    ${hiddenLabels.length ? `<p class="muted small" style="margin-top:10px">相同项已隐藏：${esc(hiddenLabels.join("、"))}</p>` : ""}
    <div class="card-actions" style="margin-top:14px"><button class="btn primary small" id="compare-export">导出对照表 CSV</button></div>`;
  $("#compare-modal").hidden = false;
  $("#compare-export").onclick = () => {
    const head = ["属性", ...list.map((p) => p.title)];
    const lines = [head.map(csvCell).join(",")];
    for (const [label, fn] of rows) lines.push([label, ...list.map((p) => String(fn(p)))].map(csvCell).join(","));
    download("compare.csv", lines.join("\n"), "text/csv");
  };
};
$("#compare-close").onclick = () => { $("#compare-modal").hidden = true; };
$("#compare-modal").addEventListener("click", (e) => { if (e.target.id === "compare-modal") $("#compare-modal").hidden = true; });

/* ---- recent + saved searches ---- */
const RECENT_KEY = "acp-recent-v1", SAVED_KEY = "acp-saved-v1";
const readJSON = (k) => { try { return JSON.parse(localStorage.getItem(k) || "[]"); } catch { return []; } };
const writeJSON = (k, v) => localStorage.setItem(k, JSON.stringify(v));
const stateSnapshot = () => ({ q: state.q, venue: state.venue, year: state.year, track: state.track, topic: state.topic, presentation: state.presentation, author: state.author, sort: state.sort });
function addRecent() {
  const snap = stateSnapshot();
  const list = readJSON(RECENT_KEY).filter((s) => JSON.stringify(s) !== JSON.stringify(snap));
  list.unshift(snap);
  writeJSON(RECENT_KEY, list.slice(0, 7));
}
function describeState(s) {
  return [s.q ? `“${s.q}”` : "", s.venue, s.year, s.track, s.topic, s.presentation, s.author ? `作者 ${s.author}` : ""].filter(Boolean).join(" · ") || "全部论文";
}
function renderDropdown() {
  const dd = $("#search-dropdown");
  const recent = readJSON(RECENT_KEY), saved = readJSON(SAVED_KEY);
  if (!recent.length && !saved.length) { dd.hidden = true; return; }
  const item = (s, i, kind) => `<li data-kind="${kind}" data-i="${i}"><span class="q">${esc(describeState(s))}</span><button class="x" aria-label="删除">×</button></li>`;
  dd.innerHTML = `${saved.length ? `<h4>已保存的搜索</h4><ul>${saved.map((s, i) => item(s.state, i, "saved")).join("")}</ul>` : ""}
    ${recent.length ? `<h4>最近搜索</h4><ul>${recent.map((s, i) => item(s, i, "recent")).join("")}</ul>` : ""}
    ${recent.length ? `<div class="dd-foot"><button id="clear-recent">清除最近搜索</button></div>` : ""}`;
  dd.hidden = false;
  dd.querySelectorAll("li").forEach((li) => {
    li.addEventListener("click", (e) => {
      if (e.target.classList.contains("x")) {
        const kind = li.dataset.kind, i = +li.dataset.i;
        const key = kind === "saved" ? SAVED_KEY : RECENT_KEY;
        const list = readJSON(key); list.splice(i, 1); writeJSON(key, list);
        renderDropdown(); return;
      }
      const s = kindOf(li) === "saved" ? readJSON(SAVED_KEY)[+li.dataset.i].state : readJSON(RECENT_KEY)[+li.dataset.i];
      applyState(s); dd.hidden = true;
    });
  });
  const cr = $("#clear-recent");
  if (cr) cr.onclick = () => { writeJSON(RECENT_KEY, []); renderDropdown(); };
  function kindOf(li) { return li.dataset.kind; }
}
function applyState(s) {
  Object.assign(state, { q: s.q || "", venue: s.venue || "", year: s.year || "", track: s.track || "", topic: s.topic || "", presentation: s.presentation || "", author: s.author || "", sort: s.sort || "relevance" });
  $("#top-search").value = state.q;
  syncFacetUI();
  maybeLoadForState().then(() => doSearch({ push: true }));
}
async function maybeLoadForState() {
  if (!manifest) return;
  if (state.venue && state.year) await loadShard(SLUG[state.venue], state.year);
  else if (state.venue) for (const y of [2023, 2024, 2025, 2026]) { if (state.venue === "ICCV" && ![2023, 2025].includes(y)) continue; await loadShard(SLUG[state.venue], y); }
}
$("#save-search-btn").onclick = () => {
  const snap = stateSnapshot();
  const saved = readJSON(SAVED_KEY);
  if (saved.some((s) => JSON.stringify(s.state) === JSON.stringify(snap))) { $("#save-search-btn").textContent = "已保存 ✓"; setTimeout(() => { $("#save-search-btn").textContent = "☆ 保存搜索"; }, 1200); return; }
  saved.unshift({ name: describeState(snap), state: snap });
  writeJSON(SAVED_KEY, saved);
  $("#save-search-btn").textContent = "已保存 ✓";
  setTimeout(() => { $("#save-search-btn").textContent = "☆ 保存搜索"; }, 1200);
};

/* ---- drawer (mobile/tablet filters, M3 bottom sheet: staged + apply) ---- */
function openDrawer() {
  lastFocused = document.activeElement;
  staged = snapshotFilters();
  document.body.classList.add("drawer-open"); $("#scrim").hidden = false;
  syncFacetUI(); updateDrawerBar();
  $("#sidebar").classList.remove("expanded");
}
function closeDrawer() {
  document.body.classList.remove("drawer-open"); $("#scrim").hidden = true;
  $("#sidebar").classList.remove("expanded");
  $("#sidebar").style.maxHeight = "";
  staged = null;
  syncFacetUI();
  if (lastFocused && lastFocused.focus) lastFocused.focus();
}
function updateDrawerBar() {
  const n = filterPapers(staged || state, state.q.trim()).length;
  $("#drawer-apply").textContent = `查看 ${fmt(n)} 个结果`;
}
$("#filter-fab").onclick = openDrawer;
$("#drawer-close").onclick = closeDrawer;
$("#scrim").onclick = closeDrawer;
$("#drawer-apply").onclick = () => {
  if (staged) Object.assign(state, staged);
  staged = null;
  closeDrawer();
  doSearch({ push: true });
  $("#results-col").scrollIntoView({ behavior: "smooth", block: "start" });
};
$("#drawer-clear").onclick = () => {
  staged = { venue: "", year: "", track: "", topic: "", presentation: "", author: "", any: false };
  syncFacetUI(); updateDrawerBar();
};
/* drag the handle: up expands to full screen, down collapses or closes */
(function () {
  const handle = $("#drawer-handle"), sheet = $("#sidebar");
  let startY = 0, startH = 0, dragging = false;
  handle.addEventListener("pointerdown", (e) => {
    dragging = true; startY = e.clientY; startH = sheet.offsetHeight;
    handle.setPointerCapture(e.pointerId);
  });
  handle.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    const vh = window.innerHeight;
    const h = Math.min(Math.max(startH - (e.clientY - startY), vh * 0.3), vh * 0.92);
    sheet.style.maxHeight = h + "px";
    sheet.classList.remove("expanded");
  });
  handle.addEventListener("pointerup", (e) => {
    if (!dragging) return;
    dragging = false;
    const vh = window.innerHeight, moved = startY - e.clientY;
    sheet.style.maxHeight = "";
    if (Math.abs(moved) < 5) { sheet.classList.toggle("expanded"); return; }  // tap = toggle full screen
    if (moved < -vh * 0.15) closeDrawer();                    // dragged down hard → close
    else if (moved > 30 || sheet.offsetHeight > vh * 0.7) sheet.classList.add("expanded");
    else sheet.classList.remove("expanded");
  });
  handle.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); sheet.classList.toggle("expanded"); }
  });
})();

/* ---- URL sync ---- */
function buildParams() {
  const p = new URLSearchParams();
  if (state.q) p.set("q", state.q);
  for (const k of ["venue", "year", "track", "topic", "presentation", "author"]) if (state[k]) p.set(k, state[k]);
  if (state.any) p.set("any", "1");
  if (state.sort !== "relevance") p.set("sort", state.sort);
  if (state.page > 1) p.set("page", String(state.page));
  if (state.per !== 20) p.set("per", String(state.per));
  return p;
}
function syncUrl(push) {
  const qs = buildParams().toString();
  const url = location.pathname + (qs ? "?" + qs : "") + location.hash;
  try { if (push) history.pushState(null, "", url); else history.replaceState(null, "", url); } catch { /* ignore */ }
}
function parseUrl() {
  const p = new URLSearchParams(location.search);
  state.q = p.get("q") || "";
  for (const k of ["venue", "year", "track", "topic", "presentation", "author"]) state[k] = p.get(k) || "";
  state.any = p.get("any") === "1";
  state.sort = p.get("sort") || "relevance";
  state.page = Math.max(1, parseInt(p.get("page") || "1", 10) || 1);
  const perRaw = parseInt(p.get("per") || "20", 10);
  state.per = [20, 50].includes(perRaw) ? perRaw : 20;
  $("#top-search").value = state.q;
  syncFacetUI();
}
window.addEventListener("popstate", () => { parseUrl(); maybeLoadForState().then(() => doSearch({ resetPage: false })); });
window.addEventListener("hashchange", () => {
  const m = location.hash.match(/^#paper=(.+)$/);
  if (m && m[1] !== detailId) openDetail(decodeURIComponent(m[1]));
  else if (!m && detailId) { $("#modal").hidden = true; detailId = null; }
});

/* ---- search wiring ---- */
const doDebounced = debounce(() => { state.q = $("#top-search").value.trim(); doSearch({}); }, 250);
$("#top-search").addEventListener("input", () => { $("#search-dropdown").hidden = true; doDebounced(); });
$("#top-search").addEventListener("focus", () => { if (!$("#top-search").value.trim()) renderDropdown(); });
$("#top-search").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { state.q = $("#top-search").value.trim(); $("#search-dropdown").hidden = true; doSearch({ push: true, saveRecent: true }); }
  if (e.key === "Escape") { $("#search-dropdown").hidden = true; $("#top-search").blur(); }
});
$("#top-search-btn").onclick = () => { state.q = $("#top-search").value.trim(); $("#search-dropdown").hidden = true; doSearch({ push: true, saveRecent: true }); };
document.addEventListener("click", (e) => { if (!e.target.closest(".top-search-wrap")) $("#search-dropdown").hidden = true; });
$$(".chip").forEach((c) => c.addEventListener("click", () => { state.q = c.dataset.q; $("#top-search").value = state.q; doSearch({ push: true, saveRecent: true }); }));
$("#f-sort").addEventListener("change", () => { state.sort = $("#f-sort").value; doSearch({ push: true }); });
$("#f-per").addEventListener("change", () => { state.per = parseInt($("#f-per").value, 10); doSearch({ push: true }); });
$("#export-results-btn").onclick = () => exportPapers(lastResults, $("#export-kind").value, `results.${$("#export-kind").value === "bib" ? "bib" : $("#export-kind").value}`);
$("#list-btn").onclick = () => { const p = $("#reading-list-panel"); p.hidden = !p.hidden; if (!p.hidden) { updateListUI(); p.scrollIntoView({ behavior: "smooth" }); } };
$("#clear-list-btn").onclick = () => {
  const b = $("#clear-list-btn");
  if (!b.classList.contains("armed")) {
    // first click arms it; second click within 3s clears
    b.classList.add("armed"); b.textContent = "确认清空？";
    clearTimeout(b._armTimer);
    b._armTimer = setTimeout(() => { b.classList.remove("armed"); b.textContent = "清空清单"; }, 3000);
    return;
  }
  clearTimeout(b._armTimer); b.classList.remove("armed"); b.textContent = "清空清单";
  setList([]); renderResults(); // re-render results too, so their ★ buttons reset
};
$$("[data-export]").forEach((b) => b.addEventListener("click", () => exportPapers(getList(), b.dataset.export, `reading-list.${b.dataset.export === "bib" ? "bib" : b.dataset.export}`)));

/* ---- keyboard ---- */
$("#help-close").onclick = () => { $("#help-modal").hidden = true; };
$("#help-modal").addEventListener("click", (e) => { if (e.target.id === "help-modal") $("#help-modal").hidden = true; });
document.addEventListener("keydown", (e) => {
  const t = e.target, typing = t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT");
  /* focus trap: keep Tab inside the open modal */
  if (e.key === "Tab") {
    const open = ["#modal", "#compare-modal", "#help-modal"].map((s) => $(s)).find((m) => m && !m.hidden);
    if (open) {
      const items = [...open.querySelectorAll("button, a[href], input, select, [tabindex]")].filter((el) => !el.disabled && el.offsetParent !== null);
      if (items.length) {
        const first = items[0], last = items[items.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    }
    return;
  }
  if (e.key === "Escape") {
    if (!$("#help-modal").hidden) { $("#help-modal").hidden = true; return; }
    if (!$("#compare-modal").hidden) { $("#compare-modal").hidden = true; return; }
    if (detailId) { closeModal(); return; }
    if (!$("#search-dropdown").hidden) { $("#search-dropdown").hidden = true; return; }
    if (document.body.classList.contains("drawer-open")) { closeDrawer(); return; }
    if (typing) t.blur();
    return;
  }
  if (typing) return;
  if (e.key === "/" || ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k")) { e.preventDefault(); $("#top-search").focus(); $("#top-search").select(); return; }
  if (e.key === "?") { $("#help-modal").hidden = false; return; }
  if (detailId) {
    const idx = lastResults.findIndex((x) => x.id === detailId);
    if (e.key === "ArrowLeft" && idx > 0) openDetail(lastResults[idx - 1].id);
    if (e.key === "ArrowRight" && idx >= 0 && idx < lastResults.length - 1) openDetail(lastResults[idx + 1].id);
    return;
  }
  if (e.key === "j" || e.key === "k") {
    const pageItems = lastResults.slice((state.page - 1) * state.per, state.page * state.per);
    if (!pageItems.length) return;
    kbIndex = e.key === "j" ? Math.min(kbIndex + 1, pageItems.length - 1) : Math.max(kbIndex - 1, 0);
    $$("#results .card").forEach((c, i) => c.classList.toggle("kb-focus", i === kbIndex));
    const card = $$("#results .card")[kbIndex];
    if (card) card.scrollIntoView({ block: "nearest", behavior: "smooth" });
    return;
  }
  if (e.key === "Enter" && kbIndex >= 0) {
    const pageItems = lastResults.slice((state.page - 1) * state.per, state.page * state.per);
    if (pageItems[kbIndex]) openDetail(pageItems[kbIndex].id);
    return;
  }
  if ((e.key === "s" || e.key === "S") && kbIndex >= 0) {
    const pageItems = lastResults.slice((state.page - 1) * state.per, state.page * state.per);
    if (pageItems[kbIndex]) { toggleList(pageItems[kbIndex]); }
  }
});

/* ---- init ---- */
if (window.innerWidth > 1023) $("#browse-details").open = true;
updateScope();
parseUrl();
loadManifest()
  .then(async () => {
    await restoreLoadedShards();
    await maybeLoadForState();
    doSearch({ resetPage: false });
    const m = location.hash.match(/^#paper=(.+)$/);
    if (m) openDetail(decodeURIComponent(m[1]));
  })
  .catch((e) => { $("#load-error").hidden = false; $("#load-error").textContent = "统计加载失败：" + e.message; });
updateListUI();
updateCompareTray();
updateRestoreNote();
applyTheme(readTheme());

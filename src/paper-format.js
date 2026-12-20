/* Display formatting for raw LaTeX. Citation and data exports use the
   original paper fields, including LaTeX commands. */
import { parseSearchQuery, searchTokens, stemSearchWord } from "./corpus.js";

const LATEX_SYM = { alpha: "α", beta: "β", gamma: "γ", delta: "δ", epsilon: "ε", varepsilon: "ε", zeta: "ζ", eta: "η", theta: "θ", vartheta: "θ", iota: "ι", kappa: "κ", lambda: "λ", mu: "μ", nu: "ν", xi: "ξ", pi: "π", rho: "ρ", sigma: "σ", varsigma: "ς", tau: "τ", upsilon: "υ", phi: "φ", varphi: "φ", chi: "χ", psi: "ψ", omega: "ω", Gamma: "Γ", Delta: "Δ", Theta: "Θ", Lambda: "Λ", Xi: "Ξ", Pi: "Π", Sigma: "Σ", Upsilon: "Υ", Phi: "Φ", Psi: "Ψ", Omega: "Ω", infty: "∞", ell: "ℓ", times: "×", pm: "±", mp: "∓", leq: "≤", geq: "≥", neq: "≠", approx: "≈", cdot: "·", ldots: "…", rightarrow: "→", leftarrow: "←", Rightarrow: "⇒", in: "∈", subset: "⊂", cup: "∪", cap: "∩", partial: "∂", nabla: "∇", ne: "≠", notin: "∉", not: "¬", neg: "¬", to: "→", ge: "≥", le: "≤", ll: "≪", gg: "≫", sim: "∼", simeq: "≃", equiv: "≡", cong: "≅", propto: "∝", subseteq: "⊆", supset: "⊃", supseteq: "⊇", ni: "∋", forall: "∀", exists: "∃", land: "∧", lor: "∨", perp: "⊥", parallel: "∥", mid: "∣", angle: "∠", triangle: "△", top: "⊤", bot: "⊥", emptyset: "∅", varnothing: "∅", aleph: "ℵ", hbar: "ℏ", Re: "ℜ", Im: "ℑ", prime: "′", dagger: "†", ddagger: "‡", prod: "∏", sum: "∑", int: "∫", oint: "∮", bigcup: "⋃", bigcap: "⋂", vdots: "⋮", ddots: "⋱", cdots: "⋯", Leftarrow: "⇐", Leftrightarrow: "⇔", leftrightarrow: "↔", mapsto: "↦", hookrightarrow: "↪", updownarrow: "↕", uparrow: "↑", downarrow: "↓", nearrow: "↗", searrow: "↘", swarrow: "↙", nwarrow: "↖", vdash: "⊢", models: "⊨", oplus: "⊕", otimes: "⊗", odot: "⊙", div: "÷", circ: "∘", star: "⋆", ast: "∗", bullet: "•", surd: "√", amalg: "⨿", flat: "♭", sharp: "♯", natural: "♮", oslash: "ø", L: "Ł", S: "§", P: "¶", copyright: "©", pounds: "£", dag: "†", ddag: "‡", textdegree: "°", iff: "⟺", smile: "⌣", frown: "⌢", wr: "≀", diamondsuit: "♢", heartsuit: "♡", clubsuit: "♣", spadesuit: "♠", maltese: "✠", log: "log", ln: "ln", sin: "sin", cos: "cos", tan: "tan", sec: "sec", csc: "csc", cot: "cot", sinh: "sinh", cosh: "cosh", tanh: "tanh", coth: "coth", lim: "lim", limsup: "lim sup", liminf: "lim inf", sup: "sup", inf: "inf", max: "max", min: "min", arg: "arg", deg: "deg", det: "det", dim: "dim", exp: "exp", gcd: "gcd", hom: "hom", ker: "ker", Pr: "Pr", arcsin: "arcsin", arccos: "arccos", arctan: "arctan", lg: "lg" };
const LATEX_SUP = { "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴", "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹", "-": "⁻", n: "ⁿ", a: "ᵃ", b: "ᵇ", c: "ᶜ", d: "ᵈ", e: "ᵉ", f: "ᶠ", g: "ᵍ", h: "ʰ", i: "ⁱ", j: "ʲ", k: "ᵏ", l: "ˡ", m: "ᵐ", o: "ᵒ", p: "ᵖ", r: "ʳ", s: "ˢ", t: "ᵗ", u: "ᵘ", v: "ᵛ", w: "ʷ", x: "ˣ", y: "ʸ", z: "ᶻ", A: "ᴬ", B: "ᴮ", D: "ᴰ", E: "ᴱ", G: "ᴳ", H: "ᴴ", I: "ᴵ", J: "ᴶ", K: "ᴷ", L: "ᴸ", M: "ᴹ", N: "ᴺ", O: "ᴼ", P: "ᴾ", R: "ᴿ", T: "ᵀ", U: "ᵁ", V: "ⱽ", W: "ᵂ", "+": "⁺", "=": "⁼", "(": "⁽", ")": "⁾", "α": "ᵅ", "β": "ᵝ", "γ": "ᵞ", "δ": "ᵟ", "ε": "ᵋ", "θ": "ᶿ", "ι": "ᶥ", "φ": "ᵠ", "χ": "ᵡ", "ə": "ᵊ" };
const LATEX_SUB = { "0": "₀", "1": "₁", "2": "₂", "3": "₃", "4": "₄", "5": "₅", "6": "₆", "7": "₇", "8": "₈", "9": "₉", n: "ₙ", a: "ₐ", e: "ₑ", o: "ₒ", x: "ₓ", h: "ₕ", k: "ₖ", l: "ₗ", m: "ₘ", p: "ₚ", s: "ₛ", t: "ₜ", i: "ᵢ", j: "ⱼ", r: "ᵣ", u: "ᵤ", v: "ᵥ", "+": "₊", "-": "₋", "=": "₌", "(": "₍", ")": "₎", "α": "ᵅ", "β": "ᵦ", "γ": "ᵧ", "δ": "ᵟ", "ε": "ᵋ", "θ": "ᶿ", "ι": "ᶥ", "ρ": "ᵨ", "φ": "ᵩ", "χ": "ᵪ" };
const LATEX_ESC = { "$": "", "%": "", "&": "", _: "", "{": "", "}": "", "#": "" };
/* ---- Rich LaTeX display (vendored KaTeX, offline-safe) ----
   Titles/abstracts carry real LaTeX (\texttt{FEROM}, $\ell_2$, \mathcal{A}^3, \begin{aligned}...).
   splitLatex() cuts text into plain runs and math fragments; math fragments render with KaTeX
   (throwOnError, so an unsupported fragment never shows KaTeX's red error — it falls back to
   cleanLatex plain text). KaTeX itself is lazy-loaded; see ensureMathRenderer below. */
const KATEX_BRACE = new Set("texttt textbf textit emph text mathrm mathbf mathcal mathbb mathit textrm textsf textsc underline operatorname boldsymbol mathscr mathfrak mathtt mathsf tilde acute grave breve bar hat check dot ddot vec sqrt frac tfrac dfrac binom dbinom log ln sin cos tan sec csc cot sinh cosh tanh coth lim limsup liminf sup inf max min arg deg det dim exp gcd hom ker Pr arcsin arccos arctan lg rm bf it sf tt cal Bbb widetilde widehat overline overleftarrow overrightarrow underbrace overbrace".split(" "));
const KATEX_BARE = new Set([...Object.keys(LATEX_SYM), "log", "ln", "sin", "cos", "tan", "sec", "csc", "cot", "sinh", "cosh", "tanh", "coth", "lim", "limsup", "liminf", "sup", "inf", "max", "min", "arg", "deg", "det", "dim", "exp", "gcd", "hom", "ker", "Pr", "arcsin", "arccos", "arctan", "lg", "oslash", "natural", "exists", "circ", "sharp", "star", "not", "textdegree", "L", "notin", "sim", "to", "sum", "top", "ge", "le", "ll", "ast", "mid", "uparrow", "downarrow", "Leftrightarrow", "iff", "ni", "propto", "equiv", "cong", "simeq", "perp", "parallel", "angle", "forall", "neg", "land", "lor", "oplus", "otimes", "odot", "div", "subseteq", "supset", "supseteq", "emptyset", "varnothing", "aleph", "hbar", "Re", "Im", "prime", "dagger", "ddagger", "prod", "int", "oint", "bigcup", "bigcap", "vdots", "ddots", "ne", "Leftarrow", "leftrightarrow", "mapsto", "hookrightarrow", "updownarrow", "nearrow", "searrow", "swarrow", "nwarrow", "triangle", "bot", "vdash", "models", "smile", "frown", "wr", "diamondsuit", "heartsuit", "clubsuit", "spadesuit", "surd", "amalg", "bullet", "cdots", "flat", "maltese", "S", "P", "copyright", "pounds", "dag", "ddag"]);
const KATEX_UNARY = new Set("tilde acute grave breve bar hat check dot ddot vec sqrt mathcal mathbb mathfrak mathscr mathrm mathbf mathit mathsf mathtt textrm textit textbf textsf texttt textsc rm bf it sf tt cal Bbb widetilde widehat overline overleftarrow overrightarrow".split(" "));
const TEXT_CMD_WRAP = { emph: "em", textit: "em", textbf: "strong", texttt: "code", underline: "u" };
// Longest-prefix command lookup, shared by the three LaTeX paths that resolve
// a run of letters to the longest known command name: the doubled-backslash
// collapse and the command resolution inside splitLatex, and the symbol
// fallback in cleanLatex. One rule, one place — never three near-identical loops.
const isKatexCommand = (name) => KATEX_BRACE.has(name) || KATEX_BARE.has(name);
function longestKnownPrefix(word, known) {
  for (let k = word.length; k > 0; k--) {
    const pre = word.slice(0, k);
    if (known(pre)) return [pre, k];
  }
  return [null, 0];
}
export const escapeHTML = (value) => String(value ?? "").replace(/[&<>"']/g, (character) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[character]);
export function safeHref(value) {
  if (typeof value !== "string" || !/^https?:\/\//i.test(value)) return "";
  try {
    const url = new URL(String(value));
    return url.hostname && !url.username && !url.password ? url.href : "";
  } catch { return ""; }
}
function splitLatex(s) {
  // The data double-escapes LaTeX in 184 abstracts + 2 titles (\\mathcal instead of \mathcal):
  // collapse a doubled backslash back to one when it introduces a known command, so the
  // $...$ capture below does not hand KaTeX a line break (\\) followed by math variables.
  s = s.replace(/\\\\([a-zA-Z]+)/g, (m, word) => {
    const [pre] = longestKnownPrefix(word, isKatexCommand);
    return pre ? "\\" + word : m;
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
        const [cmd, klen] = longestKnownPrefix(word, isKatexCommand);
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
          if (Object.hasOwn(TEXT_CMD_WRAP, cmd) || cmd === "text" || cmd === "textrm" || cmd === "textsf" || cmd === "textsc") {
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
          const [cmd2, k2] = longestKnownPrefix(s.slice(end + 1, j2), isKatexCommand);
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
    // Plain-text tildes may carry scientific meaning; keep them in the text buffer.
    buf += ch; i++;
  }
  flush();
  return out;
}
let lastHighlightQuery;
let highlightParts = [];
export function highlight(text, query, field = null) {
  if (!text || !query) return escapeHTML(text);
  if (query !== lastHighlightQuery) {
    lastHighlightQuery = query;
    highlightParts = parseSearchQuery(query);
  }
  const ranges = [];
  const tokens = searchTokens(text, true);
  const words = tokens.map((token) => token.text);
  for (const part of highlightParts) {
    if (part.exclude) continue;
    // A field-qualified part highlights only in its own field:
    // "author:vaswani" must not mark the name inside an abstract.
    if (part.field && part.field !== field) continue;
    if (part.phrase) {
      for (let i = 0; i < tokens.length; i++) {
        if (part.words.every((word, offset) => words[i + offset] === word)) {
          ranges.push([tokens[i].start, tokens[i + part.words.length - 1].end]);
        }
      }
    } else {
      for (const token of tokens) {
        const matches = part.prefix ? token.text.startsWith(part.text) : stemSearchWord(token.text) === part.text;
        if (matches) ranges.push([token.start, token.end]);
      }
      // A paper matched through the expansion ("large language model" for
      // an "LLM" query) highlights the expansion where it actually stands,
      // so the reason it is in the results is visible, not mysterious.
      if (part.expansion) {
        const stems = words.map(stemSearchWord);
        for (let i = 0; i < tokens.length; i++) {
          if (part.expansion.every((stem, offset) => stems[i + offset] === stem)) {
            ranges.push([tokens[i].start, tokens[i + part.expansion.length - 1].end]);
          }
        }
      }
    }
  }
  ranges.sort((a, b) => a[0] - b[0]);
  let output = "", cursor = 0;
  for (let i = 0; i < ranges.length; i++) {
    let [start, end] = ranges[i];
    while (ranges[i + 1]?.[0] < end) end = Math.max(end, ranges[++i][1]);
    output += escapeHTML(text.slice(cursor, start)) + "<mark>" + escapeHTML(text.slice(start, end)) + "</mark>";
    cursor = end;
  }
  return output + escapeHTML(text.slice(cursor));
}

const renderedMath = new Map();
/* KaTeX is lazy: ~76 KB gz of JS plus a render-blocking stylesheet, needed
   only by the ~17% of papers whose title/abstract carry math. It loads when
   the user first loads data (catalog startBatch calls ensureMathRenderer, so
   it arrives alongside the far larger shard download) or, as a safety net,
   when math first renders. Math rendered before it arrives shows the
   readable cleanLatex fallback inside a [data-math] placeholder and upgrades
   in place when KaTeX and its stylesheet are both ready — no re-render, so
   scroll, focus and expanded state survive. If the load fails, placeholders
   unwrap to the same plain text and later math renders plain: exactly the
   old blocked-KaTeX behavior. */
let mathRendererState = "idle"; // idle | loading | ready | failed
function renderMathFragment(source) {
  if (renderedMath.has(source)) return renderedMath.get(source);
  try {
    const html = globalThis.katex.renderToString(source, { displayMode: false, throwOnError: true, strict: false, trust: false, maxSize: 20, maxExpand: 250 });
    // KaTeX renders some unsupported input (e.g. \url without trust) as red error text
    // instead of throwing — never show that; fall back to plain text.
    if (html.includes("katex-error") || html.includes('mathcolor="#cc0000"')) return null;
    if (renderedMath.size >= 256) renderedMath.delete(renderedMath.keys().next().value);
    renderedMath.set(source, html);
    return html;
  } catch { return null; }
}
function settleMathPlaceholders() {
  for (const placeholder of document.querySelectorAll("[data-math]")) {
    const html = mathRendererState === "ready" ? renderMathFragment(placeholder.dataset.math) : null;
    if (html) {
      const template = document.createElement("template");
      template.innerHTML = html;
      placeholder.replaceWith(template.content);
    } else {
      placeholder.replaceWith(...placeholder.childNodes);
    }
  }
}
export function ensureMathRenderer() {
  if (mathRendererState !== "idle" || typeof document === "undefined") return;
  if (globalThis.katex) { mathRendererState = "ready"; return; }
  mathRendererState = "loading";
  let pending = 2;
  const done = (ok) => {
    if (!ok) {
      if (mathRendererState === "loading") {
        mathRendererState = "failed";
        settleMathPlaceholders();
      }
      return;
    }
    if (--pending === 0 && mathRendererState === "loading") {
      mathRendererState = globalThis.katex ? "ready" : "failed";
      settleMathPlaceholders();
    }
  };
  const stylesheet = document.createElement("link");
  stylesheet.rel = "stylesheet";
  stylesheet.href = new URL("../vendor/katex/katex.min.css", import.meta.url);
  stylesheet.onload = () => done(true);
  stylesheet.onerror = () => done(false);
  const script = document.createElement("script");
  script.src = new URL("../vendor/katex/katex.min.js", import.meta.url);
  script.onload = () => done(true);
  script.onerror = () => done(false);
  document.head.append(stylesheet, script);
}
export function renderRichText(text, q, linked = true, depth = 0, field = null) {
  if (!text || !/[\\$~]/.test(text)) return highlight(text, q, field);
  if (depth >= 16) return highlight(cleanLatex(text), q, field);
  return splitLatex(text).map((seg) => {
    if (seg.t === "text") return highlight(seg.s, q, field);
    if (seg.t === "rich") {
      const inner = renderRichText(seg.s, q, linked, depth + 1, field);
      return seg.wrap ? `<${seg.wrap}>${inner}</${seg.wrap}>` : inner;
    }
    if (seg.t === "link") {
      const href = linked && safeHref(seg.href);
      const content = renderRichText(seg.s, q, false, depth + 1, field);
      return href ? `<a href="${escapeHTML(href)}" target="_blank" rel="noopener noreferrer">${content}</a>` : content;
    }
    if (mathRendererState === "ready" || (mathRendererState === "idle" && globalThis.katex)) {
      const html = renderMathFragment(seg.s);
      if (html) return html;
    } else if (mathRendererState !== "failed" && typeof document !== "undefined") {
      ensureMathRenderer();
      return `<span data-math="${escapeHTML(seg.s)}">${highlight(cleanLatex(seg.s, true), q, field)}</span>`;
    }
    return highlight(cleanLatex(seg.s, true), q, field);
  }).join("");
}
/* KaTeX htmlAndMathml carries each formula twice in the DOM (MathML +
   glyph spans), so native copy pastes it twice with zero-width spaces
   and reversed fraction parts (measured: "Align & & Invert"). 651
   titles / 10,398 abstracts carry math. Intercept copy only when the
   selection contains rendered math: clone it, swap each formula for
   cleanLatex plain text from its annotation source, read the clone's
   innerText so block breaks match a native copy. Other copies —
   including multi-range — stay native. */
export function installMathCopy() {
  document.addEventListener("copy", (event) => {
    const selection = document.getSelection();
    if (!selection || selection.isCollapsed || selection.rangeCount !== 1
      || !event.clipboardData) return;
    const range = selection.getRangeAt(0);
    const root = range.commonAncestorContainer;
    const host = root.nodeType === Node.ELEMENT_NODE ? root : root.parentElement;
    const enclosing = host?.closest(".katex");
    if (!enclosing && !host?.querySelector?.(".katex")) return;
    const fragment = range.cloneContents();
    const formulas = fragment.querySelectorAll(".katex");
    if (formulas.length) {
      for (const math of formulas) {
        const source = math.querySelector("annotation")?.textContent ?? "";
        math.replaceWith(document.createTextNode(cleanLatex(source, true)));
      }
    } else if (enclosing) {
      // Selection wholly inside one formula clones only its innards;
      // the formula as readable text is the useful copy.
      const source = enclosing.querySelector("annotation")?.textContent ?? "";
      fragment.replaceChildren(document.createTextNode(cleanLatex(source, true)));
    }
    const staging = document.createElement("div");
    staging.style.cssText = "position:absolute;left:-9999px;top:0;width:800px";
    staging.appendChild(fragment);
    document.body.appendChild(staging);
    const text = staging.innerText;
    staging.remove();
    event.clipboardData.setData("text/plain", text);
    event.preventDefault();
  });
}
export function cleanLatex(s, inMath = false) {
  if (!s) return s;
  let out = String(s);
  out = out.replace(/\\(?:cite[a-z]*|footnote)\{[^{}]*\}/g, "");
  // Environment tags carry no readable text — drop the whole tag, never its name.
  out = out.replace(/\\(?:begin|end)\{[^{}]*\}/g, "");
  // Fractions and roots keep their structure as plain text.
  out = out.replace(/\\(?:d?frac|tfrac)\{([^{}]*)\}\{([^{}]*)\}/g, "$1/$2");
  out = out.replace(/\\sqrt(?:\[[^\]]*\])?\{([^{}]*)\}/g, "√$1");
  out = out.replace(/\\href\{[^{}]*\}\{([^{}]*)\}/g, "$1");
  out = out.replace(/\\url\{([^{}]*)\}/g, "$1");
  out = out.replace(/\\(?:texttt|textbf|textit|emph|text|mathrm|mathbf|mathcal|mathbb|mathit|textrm|textsc|textsf|underline|operatorname|boldsymbol)\{([^{}]*)\}/g, "$1");
  out = out.replace(/\\([a-zA-Z]+)/g, (m, name) => {
    if (name === "eg") return "e.g.";
    if (name === "ie") return "i.e.";
    if (name === "etal") return "et al.";
    const [pre, k] = longestKnownPrefix(name, (candidate) => Object.hasOwn(LATEX_SYM, candidate));
    return pre ? LATEX_SYM[pre] + name.slice(k) : "";
  });
  out = out.replace(/\\([%$&#_{}])/g, (_, c) => LATEX_ESC[c]);
  out = out.replace(/\$/g, "");
  // A braced script renders as true super/subscripts when every character has
  // one; otherwise keep the ^/_ marker so the structure is never silently lost.
  const mapScript = (c, table, mark) => {
    const mapped = [...c].map((ch) => table[ch]);
    return mapped.every(Boolean) ? mapped.join("") : mark + c;
  };
  out = out.replace(/\^\{([^{}]*)\}/g, (_, c) => mapScript(c, LATEX_SUP, "^"));
  out = out.replace(/\^([0-9n-])/g, (_, c) => LATEX_SUP[c] ?? c);
  out = out.replace(/_\{([^{}]*)\}/g, (_, c) => mapScript(c, LATEX_SUB, "_"));
  out = out.replace(/_([0-9n])/g, (_, c) => LATEX_SUB[c] ?? c);
  out = out.replace(/[{}]/g, "").replace(/\\/g, "");
  if (inMath) out = out.replace(/~/g, "\u00a0");
  for (const [c, ph] of Object.entries(LATEX_ESC)) out = out.split(ph).join(c);
  // Collapse ASCII layout whitespace without flattening the math nonbreaking space.
  return out.replace(/[ \t\r\n\f\v]+/g, " ").trim();
}
function bibtexText(value) {
  const text = String(value);
  let output = "", slashes = 0, math = false, environments = 0, index = 0;
  for (const character of text) {
    const escaped = slashes % 2 === 1;
    if (character === "\\" && !escaped) {
      const environment = /^\\(begin|end)\{(?:aligned|align|equation|gather|multline|matrix|pmatrix|bmatrix|cases)\*?\}/.exec(text.slice(index));
      if (environment) environments = Math.max(0, environments + (environment[1] === "begin" ? 1 : -1));
    }
    if (character === "$" && !escaped) math = !math;
    if (escaped && (character === "(" || character === "[")) math = true;
    if (escaped && (character === ")" || character === "]")) math = false;
    if (!escaped && ("%#".includes(character) || (!math && !environments && "&_".includes(character)))) output += "\\";
    output += character;
    slashes = character === "\\" ? slashes + 1 : 0;
    index += character.length;
  }
  return output;
}
const BOOKTITLES = {
  ACL: "Proceedings of the Annual Meeting of the Association for Computational Linguistics (ACL)",
  AAAI: "Proceedings of the AAAI Conference on Artificial Intelligence",
  ICML: "Proceedings of the International Conference on Machine Learning (ICML)",
  NeurIPS: "Advances in Neural Information Processing Systems (NeurIPS)",
  ICLR: "International Conference on Learning Representations (ICLR)",
  CVPR: "Proceedings of the IEEE/CVF Conference on Computer Vision and Pattern Recognition",
  ICCV: "Proceedings of the IEEE/CVF International Conference on Computer Vision",
  KDD: "Proceedings of the ACM SIGKDD Conference on Knowledge Discovery and Data Mining",
  "ACM MM": "Proceedings of the ACM International Conference on Multimedia",
  WWW: "Proceedings of the ACM Web Conference",
  SIGIR: "Proceedings of the International ACM SIGIR Conference on Research and Development in Information Retrieval",
};
export function bibtex(p) {
  // UTF-8 bytes encoded as lowercase hex retain every byte and case distinction.
  const key = "p" + [...new TextEncoder().encode(p.id)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
  const lines = [`@inproceedings{${key},`, `  title = {${bibtexText(p.title)}},`, `  author = {${p.authors.map(bibtexText).join(" and ")}},`, `  booktitle = {${BOOKTITLES[p.venue] || p.venue}},`, `  year = {${p.year}},`];
  if (p.url) lines.push(`  url = {${p.url}},`);
  if (p.doi) lines.push(`  doi = {${p.doi}},`);
  if (p.pdf_url) lines.push(`  pdf = {${p.pdf_url}},`);
  lines[lines.length - 1] = lines.at(-1).replace(/,$/, "");
  lines.push("}");
  return lines.join("\n");
}
export function ris(p) {
  // Reference managers display plain text, so titles and abstracts go
  // through the same LaTeX cleanup the reader shows — raw `$...$` would
  // otherwise land verbatim in Zotero. AB and L1 are what Zotero maps to
  // the abstract note and the PDF attachment link (RIS.js fieldMap).
  const lines = ["TY  - CONF", `TI  - ${cleanLatex(p.title)}`];
  for (const a of p.authors) lines.push(`AU  - ${a}`);
  if (p.abstract) lines.push(`AB  - ${cleanLatex(p.abstract)}`);
  lines.push(`PY  - ${p.year}`, `T2  - ${BOOKTITLES[p.venue] || p.venue}`);
  if (p.doi) lines.push(`DO  - ${p.doi}`);
  if (p.url) lines.push(`UR  - ${p.url}`);
  if (p.pdf_url) lines.push(`L1  - ${p.pdf_url}`);
  lines.push(`ID  - ${p.id}`, "ER  - ");
  return lines.join("\n");
}

// Sentence splitting for the comparison export's 摘要首句. Keep common
// abbreviations, dotted initials, decimals and math spans intact; Chinese
// terminators (。！？) need no following space.
const SENTENCE_ABBREVIATIONS = new Set("al approx cf dr eq fig figs ie eg etc jan feb mar apr jun jul aug sep sept oct nov dec no nos prof sec secs tab vs".split(" "));
function splitSentences(text) {
  const value = String(text ?? "").trim(), sentences = [];
  // Open math delimiter ("$", "$$", "\\(", "\\[") or null; display
  // math is one span, else periods inside $$…$$ would split.
  let start = 0, math = null;
  const push = (end) => { const s = value.slice(start, end).trim(); if (s) sentences.push(s); start = end; };
  for (let i = 0; i < value.length; i++) {
    const mark = value[i], next = value[i + 1] || "";
    if (mark === "\\" && "()[]".includes(next)) {
      const delimiter = "\\" + next;
      if (!math && (next === "(" || next === "[")) math = delimiter;
      else if (math === "\\(" && next === ")" || math === "\\[" && next === "]") math = null;
      i++; continue;
    }
    if (mark === "$" && value[i - 1] !== "\\") {
      if (next === "$" && math !== "$") { math = math === "$$" ? null : "$$"; i++; }
      else if (!math) math = "$";
      else if (math === "$") math = null;
      continue;
    }
    if (math || !".!?。！？\n".includes(mark)) continue;
    if (mark === "\n") { if (/^\n\s*\n/.test(value.slice(i))) push(i); continue; }
    if (mark === "." && next === ".") continue; // ellipsis: judge its last dot
    let end = i + 1;
    while (end < value.length && "\"'”’)]}`」』】".includes(value[end])) end++;
    if ("。！？".includes(mark)) { push(end); i = end - 1; continue; }
    if (end < value.length && !/\s/.test(value[end])) continue;
    const after = value.slice(end).match(/^\s+(\S)/)?.[1] || "";
    if (!after) break;
    if (mark === ".") {
      const raw = value.slice(start, i).match(/([A-Za-z]+(?:\.[A-Za-z]+)*)$/)?.[1] || "";
      const word = raw.toLowerCase();
      if (SENTENCE_ABBREVIATIONS.has(word.replace(/\./g, "")) || word.includes(".")) continue;
      // Lone capital = initial (J. Smith); AI. at sentence end is real.
      if (/^[A-Z]$/.test(raw) || /[a-z]/.test(after)) continue;
    }
    push(end); i = end - 1;
  }
  push(value.length);
  return sentences;
}
export const firstSentence = (text) => splitSentences(text)[0] || "";

// Provenance header for export files: when exported, from which query,
// against which index, how many papers — in each format's comment syntax
// so parsers keep working. Formats without one (csv/json) return "";
// missing facts are omitted, never "undefined".
export function provenanceHeader(kind, meta = {}) {
  const index = [meta.indexRevision, meta.indexUpdated ? `(updated ${meta.indexUpdated})` : ""].filter(Boolean).join(" ");
  const facts = [
    meta.exportedAt && `Exported at: ${meta.exportedAt}`,
    meta.queryUrl && `Source: ${meta.queryUrl}`,
    index && `Index: ${index}`,
    Number.isInteger(meta.count) && `Papers: ${meta.count}`,
  ].filter(Boolean);
  if (!facts.length) return "";
  const rows = ["Exported from AI Conference Papers", ...facts];
  if (kind === "bib") return rows.map((row) => `% ${row}`).join("\n") + "\n";
  if (kind === "ris") {
    // Zotero's detectImport tolerates only four non-empty lines before the
    // first TY; all facts share three `#` lines, never more (test-pinned).
    return [rows[0], facts.slice(0, 2).join(" · "), facts.slice(2).join(" · ")]
      .filter(Boolean).map((row) => `# ${row}`).join("\n") + "\n";
  }
  if (kind === "md") return `<!--\n${rows.join("\n")}\n-->\n`;
  return "";
}

// How old the index may be before the results header says newer papers may
// be missing. The sync runs daily when it runs at all, so a week without an
// update means the pipeline is broken, not just slow.
const INDEX_STALE_DAYS = 7;
export function indexFreshnessText(updated, now = Date.now()) {
  if (!updated) return "";
  const date = String(updated).match(/^\d{4}-\d{2}-\d{2}/)?.[0];
  const stamp = date ? Date.parse(date) : NaN;
  if (Number.isNaN(stamp)) return "";
  const days = Math.floor((now - stamp) / 86400000);
  const age = days <= 0 ? "今天" : days === 1 ? "昨天" : `${days} 天前`;
  const stale = days > INDEX_STALE_DAYS ? " · 可能缺新论文" : "";
  return `索引 ${date} · ${age}${stale}`;
}

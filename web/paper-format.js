/* Display formatting for raw LaTeX. Citation and data exports use the
   original paper fields, including LaTeX commands. */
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
let lastHighlightQuery;
let highlightParts = [];
function highlight(text, query) {
  if (!text || !query) return esc(text);
  if (query !== lastHighlightQuery) {
    lastHighlightQuery = query;
    highlightParts = parseSearchQuery(query);
  }
  const ranges = [];
  const tokens = searchTokens(text, true);
  const words = tokens.map((token) => token.text);
  for (const part of highlightParts) {
    if (part.phrase) {
      for (let i = 0; i < tokens.length; i++) {
        if (part.words.every((word, offset) => words[i + offset] === word)) {
          ranges.push([tokens[i].start, tokens[i + part.words.length - 1].end]);
        }
      }
    } else {
      for (const token of tokens) {
        if (matchTokenPart([token.text], part)) ranges.push([token.start, token.end]);
      }
    }
  }
  ranges.sort((a, b) => a[0] - b[0]);
  let output = "", cursor = 0;
  for (let i = 0; i < ranges.length; i++) {
    let [start, end] = ranges[i];
    while (ranges[i + 1]?.[0] < end) end = Math.max(end, ranges[++i][1]);
    output += esc(text.slice(cursor, start)) + "<mark>" + esc(text.slice(start, end)) + "</mark>";
    cursor = end;
  }
  return output + esc(text.slice(cursor));
}

const renderedMath = new Map();
function renderRichText(text, q, linked = true, depth = 0) {
  if (!text || !/[\\$~]/.test(text)) return highlight(text, q);
  if (depth >= 16) return highlight(cleanLatex(text), q);
  return splitLatex(text).map((seg) => {
    if (seg.t === "text") return highlight(seg.s, q);
    if (seg.t === "rich") {
      const inner = renderRichText(seg.s, q, linked, depth + 1);
      return seg.wrap ? `<${seg.wrap}>${inner}</${seg.wrap}>` : inner;
    }
    if (seg.t === "link") {
      const href = linked && safeHref(seg.href);
      const content = renderRichText(seg.s, q, false, depth + 1);
      return href ? `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer">${content}</a>` : content;
    }
    if (typeof katex !== "undefined") {
      if (renderedMath.has(seg.s)) return renderedMath.get(seg.s);
      try {
        const html = katex.renderToString(seg.s, { displayMode: false, throwOnError: true, strict: false, trust: false, maxSize: 20, maxExpand: 250 });
        // KaTeX renders some unsupported input (e.g. \url without trust) as red error text
        // instead of throwing — never show that; fall back to plain text.
        if (!html.includes("katex-error") && !html.includes('mathcolor="#cc0000"')) {
          if (renderedMath.size >= 256) renderedMath.delete(renderedMath.keys().next().value);
          renderedMath.set(seg.s, html);
          return html;
        }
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
      if (Object.hasOwn(LATEX_SYM, pre)) return LATEX_SYM[pre] + name.slice(i);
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
function bibtex(p) {
  // UTF-8 bytes encoded as lowercase hex retain every byte and case distinction.
  const key = "p" + [...new TextEncoder().encode(p.id)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
  const lines = [`@inproceedings{${key},`, `  title = {${bibtexText(p.title)}},`, `  author = {${p.authors.map(bibtexText).join(" and ")}},`, `  booktitle = {Proceedings of ${bibtexText(p.venue)} ${p.year}},`, `  year = {${p.year}},`];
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

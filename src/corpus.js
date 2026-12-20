export function stemSearchWord(word) {
  if (word.length > 4 && word.endsWith("ies")) return word.slice(0, -3) + "y";
  if (word.length > 5 && word.endsWith("ing")) return word.slice(0, -3);
  if (word.length > 4 && word.endsWith("ed")) return word.slice(0, -2);
  if (word.length > 4 && word.endsWith("es")) return word.slice(0, -2);
  if (word.length > 3 && word.endsWith("s")) return word.slice(0, -1);
  return word;
}

// One tokenizer serves indexing, query parsing and highlighting, so the
// three can never disagree about what a term is. Two notations researchers
// copy from papers used to break that agreement in spirit: a Greek letter
// is one term however it is written — "β", "$\beta$" and "beta" all
// tokenize to "beta" (likewise the LaTeX variant commands "\varepsilon",
// "\varphi" …, which tokenize as their command name) — and a single
// letter carrying "++" or "#" is a language name, not the bare letter:
// "C++" and "C#" tokenize to themselves instead of collapsing to "c" and
// matching every paper with a standalone c. A longer stem keeps its plain
// form ("NeRF++" is "nerf": the "++" there is a version marker, and
// searching the family name should still find it).
const GREEK_SYMBOL_NAMES = {
  "α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta",
  "ε": "epsilon", "ζ": "zeta", "η": "eta", "θ": "theta",
  "ι": "iota", "κ": "kappa", "λ": "lambda", "μ": "mu",
  "ν": "nu", "ξ": "xi", "ο": "omicron", "π": "pi",
  "ρ": "rho", "σ": "sigma", "ς": "sigma", "τ": "tau",
  "υ": "upsilon", "φ": "phi", "χ": "chi", "ψ": "psi",
  "ω": "omega", "ϝ": "digamma", "ϟ": "koppa", "ϡ": "sampi",
};
const GREEK_NAME_VARIANTS = {
  varepsilon: "epsilon", varphi: "phi", vartheta: "theta",
  varsigma: "sigma", varrho: "rho", varkappa: "kappa", varpi: "pi",
};
const TOKEN_PATTERN = /[A-Za-z](?:\+\+|#)|[\p{L}\p{M}\p{N}]+/gu;
const NON_ASCII = /[^\x00-\x7F]/;
const GREEK_LETTER = /\p{Script=Greek}/u;
const COMBINING_MARK = /\p{M}/u;

function asciiTokenText(match) {
  const lower = match.toLowerCase();
  // Every variant name starts with "v"; the guard keeps the table
  // lookup off the indexing hot path for ordinary words.
  return (lower.charCodeAt(0) === 118 && GREEK_NAME_VARIANTS[lower]) || lower;
}

// Emits the token(s) one regex match stands for. Almost every match is a
// single ASCII word; the slow path splits a match at Greek/Latin glue
// ("αDepth" is alpha + depth, as "$\alpha$Depth" already was) and reads
// each Greek symbol by name. A run of one or two Greek letters is a symbol
// or symbol pair (the corpus's only such runs are δδ, δφ and kin); a
// longer run is a Greek word and stays whole, final sigma and all.
function emitMatch(match, start, emit) {
  if (!NON_ASCII.test(match)) {
    emit(asciiTokenText(match), start, start + match.length);
    return;
  }
  let runStart = 0;
  let runGreek = null;
  const flush = (end) => {
    const piece = match.slice(runStart, end);
    if (!runGreek) {
      emit(asciiTokenText(piece), start + runStart, start + end);
      return;
    }
    // Group each letter with its combining marks (θ̄ is theta), then name
    // the letters only when every one is a known symbol.
    const letters = [];
    for (let i = 0; i < piece.length;) {
      const width = piece.codePointAt(i) > 0xFFFF ? 2 : 1;
      const ch = piece.slice(i, i + width);
      if (COMBINING_MARK.test(ch) && letters.length) letters[letters.length - 1].end = i + width;
      else letters.push({ ch, begin: i, end: i + width });
      i += width;
    }
    if (letters.length <= 2
        && letters.every(({ ch }) => GREEK_SYMBOL_NAMES[ch.toLowerCase()])) {
      for (const { ch, begin, end: letterEnd } of letters) {
        emit(GREEK_SYMBOL_NAMES[ch.toLowerCase()],
          start + runStart + begin, start + runStart + letterEnd);
      }
    } else {
      emit(piece.toLowerCase(), start + runStart, start + end);
    }
  };
  for (let i = 0; i < match.length;) {
    const width = match.codePointAt(i) > 0xFFFF ? 2 : 1;
    const ch = match.slice(i, i + width);
    // A combining mark belongs to the run it follows, whichever script.
    const greek = COMBINING_MARK.test(ch) ? runGreek : GREEK_LETTER.test(ch);
    if (runGreek === null) runGreek = Boolean(greek);
    else if (greek !== null && greek !== runGreek) {
      flush(i);
      runStart = i;
      runGreek = greek;
    }
    i += width;
  }
  flush(match.length);
}

function eachToken(normalized, emit) {
  for (const match of normalized.matchAll(TOKEN_PATTERN)) {
    emitMatch(match[0], match.index, emit);
  }
}

// Indexing a shard tokenizes every title, abstract and topic; building a
// {text, start, end} object per token only to keep the text measurably
// slows that down, so the load path uses this strings-only form. It must
// stay token-for-token identical to searchTokens(text).map(t => t.text):
// same NFKC normalization, same boundaries, and lowercasing per token —
// lowercasing the whole string first would change final-sigma handling
// at token boundaries. Pure-ASCII text (95% of the corpus) cannot contain
// a Greek symbol, so it skips the per-token script checks entirely and
// only the shared asciiTokenText reading applies; anything else runs the
// same emitMatch core searchTokens uses.
export function tokenTexts(text) {
  const normalized = String(text || "").normalize("NFKC");
  if (!NON_ASCII.test(normalized)) {
    return (normalized.match(TOKEN_PATTERN) || []).map(asciiTokenText);
  }
  const out = [];
  const emit = (token) => out.push(token);
  for (const match of normalized.match(TOKEN_PATTERN) || []) {
    // Most tokens in a non-ASCII text are still plain ASCII words; a
    // charCode scan spots them cheaper than a regex test per token.
    let ascii = true;
    for (let i = 0; i < match.length; i++) {
      if (match.charCodeAt(i) > 127) { ascii = false; break; }
    }
    if (ascii) out.push(asciiTokenText(match));
    else emitMatch(match, 0, emit);
  }
  return out;
}

// NFKC and Unicode letter/number boundaries are shared by search and highlighting.
export function searchTokens(text, withPositions = false) {
  const original = String(text || "");
  const normalized = original.normalize("NFKC");
  let positions;
  if (withPositions && normalized !== original) {
    positions = [];
    const segments = new Intl.Segmenter(undefined, { granularity: "grapheme" }).segment(original);
    for (const part of segments) {
      const length = part.segment.normalize("NFKC").length;
      for (let i = 0; i < length; i++) positions.push([part.index, part.index + part.segment.length]);
    }
  }
  const out = [];
  eachToken(normalized, (token, start, end) => out.push({
    text: token,
    start: positions ? positions[start][0] : start,
    end: positions ? positions[end - 1][1] : end,
  }));
  return out;
}
// Acronym expansions mined from the corpus itself: every entry is its
// acronym's dominant expansion by a wide margin, and ambiguous ones
// (SAM, CL, SD, SSL, ASR…) are excluded rather than guessed. Without
// this, "LLM" and "large language model" retrieve largely disjoint
// sets, splitting one topic by which form a paper chose. Matching is
// symmetric and disclosed in the results header; quoted queries stay
// exact-only.
export const ACRONYM_EXPANSIONS = {
  rl: "reinforcement learning", llm: "large language model",
  rag: "retrieval augmented generation", fl: "federated learning",
  grpo: "group relative policy optimization", dpo: "direct preference optimization",
  sft: "supervised fine tuning", mcts: "monte carlo tree search",
  vqa: "visual question answering", peft: "parameter efficient fine tuning",
  nlp: "natural language processing", gnn: "graph neural network",
  mdp: "markov decision process", ppo: "proximal policy optimization",
  vln: "vision language navigation", vlm: "vision language model",
  mllm: "multimodal large language model", marl: "multi agent reinforcement learning",
  ntk: "neural tangent kernel", tta: "test time adaptation",
  svd: "singular value decomposition", sgd: "stochastic gradient descent",
  nas: "neural architecture search", clip: "contrastive language image pretraining",
  gui: "graphical user interface", cfg: "classifier free guidance",
  gcl: "graph contrastive learning", cir: "composed image retrieval",
  cil: "class incremental learning", gcd: "generalized category discovery",
  hoi: "human object interaction", mil: "multiple instance learning",
  mcp: "model context protocol", dag: "directed acyclic graph",
  ptq: "post training quantization", drl: "deep reinforcement learning",
  ssm: "state space model", mim: "masked image modeling",
  tsp: "traveling salesman problem", ffn: "feed forward network",
  pca: "principal component analysis", gan: "generative adversarial network",
  rlhf: "reinforcement learning human feedback", gcn: "graph convolutional network",
  inr: "implicit neural representation", irl: "inverse reinforcement learning",
  mlp: "multi layer perceptron", gmm: "gaussian mixture model",
  ner: "named entity recognition", jepa: "joint embedding predictive architecture",
  mtl: "multi task learning", mle: "maximum likelihood estimation",
  uav: "unmanned aerial vehicle", ldm: "latent diffusion model",
  mha: "multi head attention", agi: "artificial general intelligence",
  pomdp: "partially observable markov decision process",
  dnn: "deep neural network", ttt: "test time training",
  vit: "vision transformer", cnn: "convolutional neural network",
  rnn: "recurrent neural network", vae: "variational autoencoder",
  lora: "low rank adaptation", moe: "mixture of experts",
  cot: "chain of thought", icl: "in context learning", ood: "out of distribution",
};
const EXPANSION_STEMS = new Map(Object.entries(ACRONYM_EXPANSIONS)
  .map(([acronym, phrase]) => [acronym, phrase.split(" ").map(stemSearchWord)]));
// Longest expansion first, so "reinforcement learning human feedback"
// groups as RLHF rather than RL + two loose terms.
const EXPANSIONS_BY_LENGTH = [...EXPANSION_STEMS.entries()]
  .sort((a, b) => b[1].length - a[1].length);

// "field:" restricts to the same bibliographic fields unqualified
// search covers; personal notes are not a search field and never
// change matching or ranking. Field qualifiers and uppercase OR are
// syntax researchers bring from other scholarly search boxes, so both
// are honoured rather than silently inverted.
const QUERY_FIELDS = new Set(["title", "abstract", "topic", "author"]);

export function parseSearchQuery(query) {
  const parts = [];
  // A leading "-" excludes (fullwidth － from a Chinese IME counts; a
  // hyphen inside a word does not). Uppercase OR separates alternative
  // groups with AND binding tighter; lowercase "or" stays a word, and
  // exclusions veto globally whichever group they are typed in.
  let group = 0;
  // A qualifier typed apart from its value ('title: "flow matching"',
  // or the 'title:' token the regex splits from a quoted phrase) applies
  // to the next part instead of being dropped.
  let pending = null;
  for (const item of query.matchAll(/([-－])?"([^"]+)"|([^\s"]+)/g)) {
    const phrase = item[2] !== undefined;
    if (phrase) {
      const words = searchTokens(item[2]).map((token) => token.text);
      const field = pending?.field || null;
      const exclude = item[1] !== undefined || Boolean(pending?.exclude);
      pending = null;
      if (!words.length) continue;
      parts.push({ phrase: true, words, stems: words.map(stemSearchWord), exclude, field, group, raw: words.join(" ") });
      continue;
    }
    const raw = item[3];
    if (raw === "OR" && !pending) { group++; continue; }
    let exclude = false;
    let body = raw;
    if (/^[-－]./.test(body)) { exclude = true; body = body.slice(1); }
    let field = null;
    const qualified = /^([A-Za-z]+):(.*)$/.exec(body);
    if (qualified && QUERY_FIELDS.has(qualified[1].toLowerCase())) {
      field = qualified[1].toLowerCase();
      body = qualified[2];
      if (!body) { pending = { field, exclude: exclude || Boolean(pending?.exclude) }; continue; }
    } else if (pending) {
      field = pending.field;
      exclude = exclude || pending.exclude;
      pending = null;
    }
    const words = searchTokens(body).map((token) => token.text);
    if (!words.length) continue;
    if (exclude && words.length > 1) {
      parts.push({ phrase: true, words, stems: words.map(stemSearchWord), exclude, field, group, raw: words.join(" ") });
    } else words.forEach((word, index) => {
      const prefix = body.endsWith("*") && index === words.length - 1;
      // raw: the typed word, so recovery rebuilds the typed query.
      parts.push({ phrase: false, text: prefix ? word : stemSearchWord(word), prefix, exclude, field, group, raw: word });
    });
  }
  // Group a typed expansion ("large language models diffusion") into one
  // synonym part, then attach expansions to typed acronyms. Quoted phrases
  // and prefix terms are exact intent and never expand.
  const grouped = [];
  for (let i = 0; i < parts.length;) {
    const part = parts[i];
    let merged = null;
    if (!part.phrase && !part.prefix && !part.exclude) {
      for (const [acronym, stems] of EXPANSIONS_BY_LENGTH) {
        // Stopwords inside a typed expansion ("chain of thought",
        // "in context learning") are consumed with it; the stored
        // expansion omits them so field matching does not hinge on "of".
        let cursor = i, matched = true;
        for (const stem of stems) {
          while (cursor < parts.length && parts[cursor].text !== stem
              && ["of", "in", "the", "for", "and", "to", "from", "with", "on"].includes(parts[cursor].text)
              && !parts[cursor].phrase && parts[cursor].group === part.group
              && parts[cursor].field === part.field && cursor > i) cursor++;
          const next = parts[cursor];
          // An expansion never merges across an OR boundary or a field
          // change: "large OR language model" is not the LLM concept.
          if (!next || next.phrase || next.prefix || next.exclude || next.text !== stem
              || next.group !== part.group || next.field !== part.field) { matched = false; break; }
          cursor++;
        }
        if (matched) { merged = { acronym, stems, end: cursor }; break; }
      }
    }
    if (merged) {
      grouped.push({ phrase: false, text: merged.acronym, prefix: false, exclude: false, expansion: merged.stems, field: part.field, group: part.group, raw: parts.slice(i, merged.end).map((item) => item.raw).join(" ") });
      i = merged.end;
    } else {
      if (!part.phrase && !part.prefix && EXPANSION_STEMS.has(part.text)) {
        part.expansion = EXPANSION_STEMS.get(part.text);
      }
      grouped.push(part);
      i++;
    }
  }
  return grouped;
}
// The synonym expansions a query actually triggers, for the results-header
// disclosure: [{ acronym: "llm", phrase: "large language model" }].
const ACRONYM_DISPLAY = { vit: "ViT", lora: "LoRA" };
export function queryExpansions(query) {
  const seen = new Map();
  for (const part of parseSearchQuery(String(query || ""))) {
    if (part.expansion && !part.exclude && !seen.has(part.text)) {
      seen.set(part.text, { acronym: ACRONYM_DISPLAY[part.text] || part.text.toUpperCase(), phrase: ACRONYM_EXPANSIONS[part.text] });
    }
  }
  return [...seen.values()];
}
// The excluded terms a query carries, for the results-header disclosure:
// excluding changes what the count means just as expansion does, and a
// saved or shared query must not hide that part of its intent.
export function queryExclusions(query) {
  const seen = new Set();
  for (const part of parseSearchQuery(String(query || ""))) {
    if (!part.exclude) continue;
    seen.add((part.field ? part.field + ":" : "")
      + (part.phrase ? `"${part.words.join(" ")}"` : part.text + (part.prefix ? "*" : "")));
  }
  return [...seen];
}
export function queryHasNoSearchTerms(query) {
  return String(query || "").trim().length > 0 && parseSearchQuery(query).length === 0;
}
// Zero-result recovery: a misspelled term ("diffussion") used to be a
// dead end; the corpus now names it and offers the near term that
// matches, verified under current filters.
// Bounded Damerau distance (transposition counts once).
export function editDistance(a, b, max) {
  if (Math.abs(a.length - b.length) > max) return max + 1;
  let prev2 = null, prev = Array.from({ length: b.length + 1 }, (_, i) => i);
  for (let i = 1; i <= a.length; i++) {
    const row = [i];
    let best = i;
    for (let j = 1; j <= b.length; j++) {
      let value = Math.min(prev[j] + 1, row[j - 1] + 1, prev[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
      if (prev2 && i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) {
        value = Math.min(value, prev2[j - 2] + 1);
      }
      row.push(value);
      if (value < best) best = value;
    }
    if (best > max) return max + 1;
    prev2 = prev; prev = row;
  }
  return prev[b.length];
}
// Nearest vocabulary stem, or null. Short terms are never corrected;
// two edits need a long word and a neighbour the corpus really uses.
export function suggestCorrection(term, vocabulary) {
  if (!term || term.length < 4) return null;
  const max = term.length >= 8 ? 2 : 1;
  let best = null;
  for (const [stem, count] of vocabulary) {
    if (Math.abs(stem.length - term.length) > max || stem === term) continue;
    const distance = editDistance(term, stem, max);
    if (distance > max) continue;
    if (distance === 2 && count < 3) continue;
    if (!best || distance < best.distance || (distance === best.distance && count > best.count)) {
      best = { stem, distance, count };
    }
  }
  return best?.stem || null;
}
export function serializeQueryParts(parts) {
  const out = [];
  let group = null;
  for (const part of parts) {
    if (group !== null && part.group !== group) out.push("OR");
    group = part.group;
    out.push((part.exclude ? "-" : "") + (part.field ? part.field + ":" : "")
      + (part.phrase ? `"${part.raw}"` : part.raw + (part.prefix ? "*" : "")));
  }
  return out.join(" ");
}
// A failed shard is only a stale-directory problem when the fresh directory
// no longer lists it, or lists it under a different content hash. When the
// fresh directory is identical for the failed editions, the file is simply
// missing from the current deployment, and re-fetching the same
// content-addressed URL cannot help. Lives here (not catalog.js) so the node
// regression test can import it without a DOM.
export function failedEntriesChanged(freshEntries, currentByKey, failedKeys) {
  const freshByKey = new Map(freshEntries.map((entry) => [entry.key, entry]));
  return failedKeys.some((key) => {
    const fresh = freshByKey.get(key);
    const current = currentByKey.get(key);
    return !fresh || !current || fresh.hash !== current.hash;
  });
}
// A fresh directory differs from the current one when an edition was added
// or removed, or when any edition's content hash moved. The revision alone
// does not catch a rebuild that kept it, and a revision bump with identical
// entries needs no reload. Lives here (not catalog.js) so the node
// regression test can import it without a DOM, like failedEntriesChanged.
export function manifestEntriesChanged(freshEntries, currentByKey) {
  const freshByKey = new Map(freshEntries.map((entry) => [entry.key, entry]));
  if (freshByKey.size !== currentByKey.size) return true;
  for (const [key, fresh] of freshByKey) {
    const current = currentByKey.get(key);
    if (!current || fresh.hash !== current.hash) return true;
  }
  return false;
}
// Which already-loaded editions does a fresh directory invalidate: an
// edition whose entry vanished, or whose content hash moved. Unchanged
// editions keep their in-memory papers; only these must be evicted before
// any new load, or results would mix two index revisions under one
// freshness line and one export stamp. Lives here (not catalog.js) so the
// node regression test can import it without a DOM, like
// manifestEntriesChanged.
export function staleLoadedKeys(loadedKeys, freshEntries, currentByKey) {
  const freshByKey = new Map(freshEntries.map((entry) => [entry.key, entry]));
  return [...loadedKeys].filter((key) => {
    const fresh = freshByKey.get(key);
    const current = currentByKey.get(key);
    return !fresh || !current || fresh.hash !== current.hash;
  });
}
function matchTokenPart(tokens, stems, part) {
  if (part.phrase) {
    // A phrase can only match a field containing every phrase word, and
    // the stem set answers that in O(words): the positional scan below
    // runs only for records that can actually match. The scan stays
    // authoritative — stemming is lossy, so a stem hit never proves a
    // phrase match (e.g. singular "sphere" stems like plural "spheres").
    // Without this, a quoted phrase scanned every token of all 97k
    // records (~1.4 s in Firefox) while ordinary terms are Set lookups.
    if (!part.stems.every((word) => stems.has(word))) return false;
    return tokens.some((_, i) => part.words.every((word, offset) => tokens[i + offset] === word));
  }
  return part.prefix && tokens.some((word) => word.startsWith(part.text));
}
function matchStem(stems, part) {
  return stems.has(part.text);
}
// Query matching and cold-start range inference share this ID grammar.
// The venue slug is lowercase by construction (manifest paths are
// [a-z0-9]+), so only it is case-folded: a pasted "NEURIPS-2026-..." is the
// same paper. The trailing segment keeps its case — OpenReview-style
// suffixes are case-sensitive, so lowercasing it would merge distinct IDs.
export function parsePaperId(value) {
  const match = /^([a-z0-9]+)-(\d{4})-([A-Za-z0-9_-][A-Za-z0-9._-]*)$/i.exec(String(value || "").trim());
  if (!match) return null;
  const slug = match[1].toLowerCase();
  return { slug, year: match[2], id: slug + "-" + match[2] + "-" + match[3] };
}
function exactIdentifier(query, records) {
  const value = String(query || "").trim();
  if (!value) return null;
  const parsed = parsePaperId(value);
  if (parsed) return { kind: "id", value: parsed.id };
  const doi = value.match(/^(?:https?:\/\/doi\.org\/)?(10\.\d{4,9}\/\S+)$/i);
  if (doi) {
    try { return { kind: "doi", value: decodeURIComponent(doi[1]).toLowerCase() }; }
    catch { return { kind: "doi", value: doi[1].toLowerCase() }; }
  }
  try {
    const url = new URL(value);
    if (url.hostname.toLowerCase() === "doi.org") return { kind: "doi", value: decodeURIComponent(url.pathname.slice(1)).toLowerCase() };
    if (url.hostname.toLowerCase() === "openreview.net" &&
        ["/forum", "/pdf"].some((path) => url.pathname.startsWith(path))) {
      const id = url.searchParams.get("id");
      if (id) return { kind: "openreview", value: id };
    }
  } catch { /* plain search terms are parsed below */ }
  for (const { paper } of records) if (paper.openreview_id === value) return { kind: "openreview", value };
  return null;
}
function matchesIdentifier(paper, identity) {
  if (!identity) return false;
  if (identity.kind === "id") return paper.id === identity.value;
  if (identity.kind === "doi") return String(paper.doi || "").toLowerCase() === identity.value;
  return paper.openreview_id === identity.value;
}

// Relevance weights: how much one query-term match in each field is worth.
// A title match outweighs a topic match, which outweighs an abstract match;
// an author match counts as much as a topic match. load() builds each
// record's `fields` array from SEARCH_FIELDS in this order, so the two stay
// in step — no positional array of bare numbers. Lives here (not inside
// createCorpus) so the node regression test can import it without a DOM,
// like failedEntriesChanged.
export const SEARCH_FIELDS = ["title", "abstract", "topic"];
export const FIELD_WEIGHTS = { title: 6, abstract: 1, topic: 2 };
export const AUTHOR_WEIGHT = 2;

// Scores one record against the parsed query parts: each part contributes
// its field weight (or the author weight) once per field it matches in,
// however often the term occurs there. Every part of at least one OR
// group must match, or the record scores -1 (no match).
function partScores(record, parts) {
  const scores = new Array(parts.length).fill(0);
  const fields = record.fields;
  for (let field = 0; field < SEARCH_FIELDS.length; field++) {
    const fieldTokens = fields[field];
    for (let i = 0; i < parts.length; i++) {
      const part = parts[i];
      // A field-qualified part ("title:diffusion") matches only there;
      // an "author:" part matches no bibliographic field at all.
      if (part.field && part.field !== SEARCH_FIELDS[field]) continue;
      // A synonym part matches a field by its acronym, or by every
      // expansion word appearing in that same field — scattered across
      // fields ("large" in the title, "language model" in the abstract)
      // is not the concept. Either way it earns the field weight once.
      const matches = part.phrase || part.prefix ? matchTokenPart(fieldTokens, record.stems[field], part)
        : matchStem(record.stems[field], part)
          || (part.expansion && part.expansion.every((stem) => record.stems[field].has(stem)));
      if (matches) scores[i] += FIELD_WEIGHTS[SEARCH_FIELDS[field]];
    }
  }
  const authorMatches = (part) => part.phrase || part.prefix
    ? record.authorTokens.some((tokens) => matchTokenPart(tokens, record.authorStems, part))
    : record.authorStems.has(part.text);
  for (let i = 0; i < parts.length; i++) {
    if (parts[i].field && parts[i].field !== "author") continue;
    if (authorMatches(parts[i])) scores[i] += AUTHOR_WEIGHT;
  }
  return scores;
}

function combineScores(scores, parts) {
  // An excluded part that matches anywhere vetoes the paper; it never
  // contributes score. A query of only exclusions
  // ("-survey") browses everything else.
  const positive = [];
  for (let i = 0; i < parts.length; i++) {
    if (parts[i].exclude) { if (scores[i] > 0) return -1; }
    else positive.push(i);
  }
  if (!positive.length) return 0;
  // OR groups: a paper qualifies when every part of at least one group
  // matches, and scores by every group it fully satisfies — matching
  // both sides of "diffusion OR flow" is a stronger signal than one.
  const groups = new Map();
  for (const i of positive) {
    const key = parts[i].group || 0;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(scores[i]);
  }
  let total = 0, satisfied = false;
  for (const groupScores of groups.values()) {
    if (groupScores.includes(0)) continue;
    satisfied = true;
    total += groupScores.reduce((sum, score) => sum + score, 0);
  }
  return satisfied ? total : -1;
}

// Paper search covers the original metadata only. Personal notes and
// cached translations are reading content: neither enters matching,
// filtering by text, counts, or ranking. Notes are found again through
// the reading list (its own filter matches note text) and the
// noted-only filter, which is an explicit collection filter, not a
// relevance signal.
export function scorePaper(record, parts) {
  return combineScores(partScores(record, parts), parts);
}

// Within one field-weight tier, scorePaper cannot tell papers apart:
// every title match for one term scores 6, so relevance fell through
// to year, then title A–Z — "vision transformer" led with a title
// containing both words far apart, and an author search buried the
// paper that author led under newer co-authored ones. This bounded
// refinement (under 1, never overturning a field weight) orders inside
// the tier by title coverage/adjacency/position, abstract centrality,
// and byline position.
export function relevanceRefinement(record, parts) {
  const positive = parts.filter((part) => !part.exclude);
  if (!positive.length) return 0;
  const stemsFor = (part) => part.phrase ? part.stems
    : [part.text, ...(part.expansion || [])];
  const wantedFor = (field) => {
    const wanted = new Set();
    const prefixes = [];
    for (const part of positive) {
      if (part.field && part.field !== field) continue;
      if (part.prefix) prefixes.push(part.text);
      else for (const stem of stemsFor(part)) wanted.add(stem);
    }
    return (token) => wanted.has(stemSearchWord(token))
      || prefixes.some((prefix) => token.startsWith(prefix));
  };
  let refine = 0;
  const titleTokens = record.fields[0];
  if (titleTokens.length) {
    const matches = wantedFor("title");
    let matched = 0, first = -1;
    titleTokens.forEach((token, index) => {
      if (!matches(token)) return;
      matched++;
      if (first < 0) first = index;
    });
    refine += 0.35 * matched / titleTokens.length;
    if (first >= 0) refine += 0.15 / (1 + first);
    // Adjacency of the typed sequence; an acronym part reads as its
    // expansion, so "ViT" ranks like "vision transformer".
    const sequence = positive
      .filter((part) => !part.field || part.field === "title")
      .flatMap((part) => part.phrase ? part.stems
        : part.expansion ? part.expansion : [part.text]);
    if (sequence.length > 1) {
      const titleStems = titleTokens.map(stemSearchWord);
      const adjacent = new Set();
      for (let i = 0; i + 1 < titleStems.length; i++) {
        adjacent.add(titleStems[i] + " " + titleStems[i + 1]);
      }
      let pairs = 0;
      for (let i = 0; i + 1 < sequence.length; i++) {
        if (adjacent.has(sequence[i] + " " + sequence[i + 1])) pairs++;
      }
      refine += 0.3 * pairs / (sequence.length - 1);
    }
  }
  const abstractMatches = wantedFor("abstract");
  let hits = 0;
  for (const token of record.fields[1]) {
    if (abstractMatches(token) && ++hits >= 10) break;
  }
  refine += 0.1 * Math.min(1, Math.log1p(hits) / Math.log1p(10));
  const authorMatches = wantedFor("author");
  const authorIndex = record.authorTokens
    .findIndex((tokens) => tokens.some(authorMatches));
  if (authorIndex >= 0) refine += 0.2 / (1 + authorIndex);
  return Math.min(0.95, refine);
}

// The key title A–Z sorts by: the title's own words, in order. Sorting by
// the raw title sorted by its markup instead — 540 of 97,155 titles start
// with a non-letter and 156 with LaTeX ("\texttt{FEROM}: …", "$k$-Means …",
// quoted titles), so those papers clustered ahead of "A" under a sort
// labelled A–Z, ordered among themselves by backslash and brace. The same
// tokens search matches on are the words a reader sees, so they are the
// honest alphabetical key; digits stay in place ("3D …" before "A …").
// The Greek command names the tokenizer reads as letters; every other
// command name is markup. Derived from the tokenizer's own tables so
// sorting and searching can never file a letter differently.
const GREEK_COMMANDS = new Set([
  ...Object.values(GREEK_SYMBOL_NAMES), ...Object.keys(GREEK_NAME_VARIANTS),
]);
export function titleSortKey(title) {
  // Drop command names ("\texttt{FEROM}" sorts as FEROM, not texttt);
  // Greek letters sort by their name, the way a reader would file ε —
  // the tokenizer already reads the symbol itself that way.
  const words = String(title || "").replace(/\\([a-zA-Z]+)/g,
    (_, name) => ` ${GREEK_COMMANDS.has(name.toLowerCase()) ? name : ""} `);
  return searchTokens(words).map((token) => token.text).join(" ");
}

// Related papers for the reader, ranked by actual similarity within the
// loaded corpus. The previous lists were the first five papers in corpus
// order sharing a venue/track or topic — labelled "related" but unrelated
// to the paper being read, and duplicated across groups. Title stems are
// weighted by rarity in the loaded corpus (a shared "masked" says more
// than a shared "learning"), a shared author is a strong signal on its
// own, and abstract overlap only re-orders the title/author shortlist so
// opening a paper stays cheap at full-corpus scale. A candidate needs a
// shared author, two shared title stems of real weight, or one rare
// shared stem (a shared method acronym) — one common word never qualifies.
const RELATED_STOPWORDS = new Set((
  "a an the of for and with via to in on by from at as is are be or not into " +
  "over under between through toward towards using use used based per each " +
  "other more most such also however while where when which have has been " +
  "were was will would should may might must we our this that these those " +
  "it its can than then if but so no yes"
).split(" "));
export function relatedPapers(paper, records, limit = 8) {
  const stemsOf = (text) => new Set(tokenTexts(text || "")
    .map((token) => stemSearchWord(token))
    .filter((stem) => !RELATED_STOPWORDS.has(stem)));
  const titleStems = stemsOf(paper.title);
  const authors = new Set(paper.authors || []);
  const candidates = [];
  for (const record of records) {
    if (record.paper.id !== paper.id) candidates.push(record);
  }
  const total = candidates.length + 1;
  // One pass collects shared title stems and their document frequencies;
  // weights need the finished frequencies, so scoring follows the pass.
  const df = new Map([...titleStems].map((stem) => [stem, 0]));
  const entries = [];
  for (const record of candidates) {
    const sharedStems = [];
    for (const stem of titleStems) {
      if (record.stems[0].has(stem)) { df.set(stem, df.get(stem) + 1); sharedStems.push(stem); }
    }
    const sameAuthor = (record.paper.authors || []).some((author) => authors.has(author));
    if (sharedStems.length || sameAuthor) entries.push({ record, sharedStems, sameAuthor });
  }
  const scored = [];
  for (const entry of entries) {
    let score = 0;
    for (const stem of entry.sharedStems) score += Math.log(1 + total / (df.get(stem) + 1));
    if (entry.sameAuthor) score += 4;
    if (paper.topic && entry.record.paper.topic === paper.topic) score += 0.5;
    if (entry.sameAuthor || (entry.sharedStems.length >= 2 && score >= 3) || score >= 5) {
      scored.push({ record: entry.record, score, sameAuthor: entry.sameAuthor });
    }
  }
  const byScore = (a, b) => b.score - a.score
    || b.record.paper.year - a.record.paper.year
    || ((a.record.titleKey ?? titleSortKey(a.record.paper.title)) <
        (b.record.titleKey ?? titleSortKey(b.record.paper.title)) ? -1 : 1);
  scored.sort(byScore);
  const shortlist = scored.slice(0, 40);
  const abstractStems = stemsOf(paper.abstract);
  if (abstractStems.size) {
    for (const entry of shortlist) {
      let shared = 0;
      for (const stem of abstractStems) if (entry.record.stems[1].has(stem)) shared++;
      entry.score += Math.min(2.4, shared * 0.12);
    }
    shortlist.sort(byScore);
  }
  return shortlist.slice(0, limit)
    .map((entry) => ({ ...entry.record.paper, sameAuthor: entry.sameAuthor }));
}

/* Search and loading run in a worker. The same engine can run in-page if a
   browser or embedding policy disables workers. */
export function createCorpus() {
  const papers = new Map();
  const shards = new Set();
  const FACET_KEYS = ["venue", "year", "presentation", "track", "topic"];
  const facets = Object.fromEntries(FACET_KEYS.map((key) => [key, new Map()]));
  const counts = {};
  const byShard = {};
  // numeric: "3D" before "10x", "A2" before "A10" — numbers in titles
  // order by value, not by first digit.
  const collator = new Intl.Collator(undefined, { numeric: true });
  let revision = 0;
  let cached;
  const exportSnapshots = new Map();
  let exportSequence = 0;

  // One pass produces the result rows and the facet counts, so the numbers
  // beside the filters always describe the current query. A paper counts
  // toward group G when it matches the query, the author filter, and every
  // other group's filter. Selections may hold several values (OR
  // within, AND across); one value per paper per group makes each
  // count exactly what adding/removing that value changes. Scope-wide
  // totals would read as promises the click cannot keep.
  function collect(filters, keys) {
    const identity = exactIdentifier(filters.q, papers.values());
    const parts = identity ? [] : parseSearchQuery(filters.q);
    const facetCounts = Object.fromEntries(FACET_KEYS.map((key) => [key, new Map()]));
    if (!identity && queryHasNoSearchTerms(filters.q)) return { rows: [], facets: facetValues(facetCounts) };
    // The author filter matches whole name tokens within a single author,
    // in any order — never substrings. Substring matching merged distinct
    // people at scale: over the full corpus "Wei Li" matched 1,586 papers,
    // most of them by Ziwei Liu, Jiawei Li, Wei Liang and other namesakes
    // (208 are actually by a Wei Li); token matching returns 234, the
    // remainder being genuine token namesakes (Ting Wei Li, LI WEI).
    // Clicking an author therefore lists that author's papers, and a typed
    // surname still works on its own.
    const authorTokens = tokenTexts(filters.author);
    // "Unread only" is the reader's own state, passed in as the ids read
    // so far; the corpus itself knows nothing about reading. An exact
    // identifier lookup bypasses it — asking for that paper by ID, DOI or
    // link must find it even when it has been read.
    const read = filters.unread && Array.isArray(filters.readIds) ? new Set(filters.readIds) : null;
    // The noted-only filter is the one place notes touch search: the
    // ids that have a note, frozen with the capture like the read set.
    // Note text itself never travels to the corpus.
    const noted = filters.noted && Array.isArray(filters.notedIds)
      ? new Set(filters.notedIds.filter((id) => typeof id === "string"))
      : null;
    const scope = keys ? new Set(keys) : null;
    const rows = [];
    for (const record of papers.values()) {
      const { paper, key } = record;
      if (scope && !scope.has(key)) continue;
      // Which facet groups does this paper fail? Failing two or more means
      // it can neither appear in the results nor contribute to any group's
      // counts, so the query match below never runs for it.
      let failed = null;
      for (const field of FACET_KEYS) {
        const selected = filters[field];
        const value = String(paper[field] ?? "");
        if (!selected || (Array.isArray(selected)
          ? !selected.length || selected.includes(value)
          : selected === value)) continue;
        if (failed) { failed = undefined; break; }
        failed = field;
      }
      if (failed === undefined) continue;
      if (filters.author && !(authorTokens.length
        && record.authorTokens.some((tokens) => authorTokens.every((token) => tokens.includes(token))))) continue;
      if (identity && !matchesIdentifier(paper, identity)) continue;
      if (read && !identity && read.has(paper.id)) continue;
      if (filters.noted && !identity && !noted?.has(paper.id)) continue;
      const score = identity ? 1000000 : parts.length ? scorePaper(record, parts) : 0;
      if (score < 0) continue;
      for (const field of FACET_KEYS) {
        if (failed && failed !== field) continue;
        const value = paper[field];
        if (!value) continue;
        const counts = facetCounts[field];
        const text = String(value);
        counts.set(text, (counts.get(text) || 0) + 1);
      }
      if (!failed) rows.push({ paper, score, titleKey: record.titleKey,
        refine: parts.length ? relevanceRefinement(record, parts) : 0 });
    }
    return { rows, facets: facetValues(facetCounts) };
  }

  function findResults(filters, keys) {
    const key = JSON.stringify([revision, keys, filters]);
    if (cached?.key === key) return cached.result;
    const { rows, facets } = collect(filters, keys);
    const title = (a, b) => collator.compare(a.titleKey, b.titleKey) ||
      (a.paper.id < b.paper.id ? -1 : a.paper.id > b.paper.id ? 1 : 0);
    const newest = (a, b) => b.paper.year - a.paper.year || title(a, b);
    switch (filters.sort) {
      case "title": rows.sort(title); break;
      case "year-desc": rows.sort(newest); break;
      case "year-asc": rows.sort((a, b) => a.paper.year - b.paper.year || title(a, b)); break;
      default: rows.sort((a, b) => b.score - a.score
        || b.refine - a.refine || newest(a, b));
    }
    const result = { rows, facets };
    cached = { key, result };
    return result;
  }

  // Scope vocabulary, built lazily on the first zero result and cached.
  // Title/topic/author stems only; abstract stems cost ~5x to index at
  // full corpus (0.6 s vs 3 s), so abstract-only terms get no correction.
  let vocabularyCache = null;
  function vocabulary(records, keys) {
    const signature = revision + "|" + (keys ? keys.join(",") : "");
    if (vocabularyCache?.signature === signature) return vocabularyCache.maps;
    const counts = { all: new Map(), author: new Map() };
    const bump = (map, stem) => map.set(stem, (map.get(stem) || 0) + 1);
    for (const record of records) {
      for (const stem of record.stems[0]) bump(counts.all, stem);
      for (const stem of record.stems[2]) bump(counts.all, stem);
      for (const stem of record.authorStems) { bump(counts.all, stem); bump(counts.author, stem); }
    }
    const maps = {
      has: (stem, authorOnly) => (authorOnly ? counts.author : counts.all).has(stem),
      suggest: (term, authorOnly) =>
        suggestCorrection(term, authorOnly ? counts.author : counts.all),
    };
    vocabularyCache = { signature, maps };
    return maps;
  }
  function partMatchesAny(part, records) {
    return records.some((record) => partScores(record, [part])[0] > 0);
  }
  // Offers instead of a dead end, each verified under current filters.
  function zeroRecovery(filters, keys) {
    if (exactIdentifier(filters.q, papers.values())) return null;
    const parts = parseSearchQuery(filters.q);
    const positive = parts.filter((part) => !part.exclude);
    if (!positive.length) return null;
    const scope = keys ? new Set(keys) : null;
    const records = [...papers.values()].filter((record) => !scope || scope.has(record.key));
    if (!records.length) return null;
    const dead = positive.filter((part) => !partMatchesAny(part, records));
    const offers = [];
    const verify = (kind, query, extra = {}) => {
      if (offers.length >= 2) return;
      if (!query || query === filters.q || offers.some((offer) => offer.query === query)) return;
      const count = collect({ ...filters, q: query }, keys).rows.length;
      if (count > 0) offers.push({ kind, query, count, ...extra });
    };
    if (dead.length && dead.length <= 3) {
      // Correct dead terms; prefixes and expansions are exact intent.
      const maps = vocabulary(records, keys);
      const corrections = [];
      let correctable = true;
      const fix = (word, part) => {
        const suggestion = maps.suggest(stemSearchWord(word), part.field === "author");
        if (!suggestion) { correctable = false; return word; }
        corrections.push([word, suggestion]);
        return suggestion;
      };
      const corrected = parts.map((part) => {
        if (!dead.includes(part)) return part;
        if (part.prefix || part.expansion) { correctable = false; return part; }
        if (part.phrase) {
          const words = part.words.map((word) =>
            maps.has(stemSearchWord(word), part.field === "author") ? word : fix(word, part));
          return { ...part, raw: words.join(" ") };
        }
        return { ...part, raw: fix(part.raw, part) };
      });
      if (correctable && corrections.length) {
        verify("corrected", serializeQueryParts(corrected), { corrections });
      }
      if (dead.some((part) => part.phrase)) {
        verify("unquoted", serializeQueryParts(parts.flatMap((part) => dead.includes(part) && part.phrase
          ? part.words.map((word) => ({ phrase: false, raw: word, prefix: false, exclude: false, field: part.field, group: part.group }))
          : [part])));
      }
      if (dead.length < positive.length) {
        verify("drop", serializeQueryParts(parts.filter((part) => !dead.includes(part))),
          { dead: dead.map((part) => part.raw) });
      }
    }
    if (parts.some((part) => part.exclude)) {
      verify("no-exclusions", serializeQueryParts(positive));
    }
    if (offers.length) return { offers };
    if (!dead.length) {
      const cleared = { ...filters, venue: "", year: "", presentation: [], track: [], topic: [], author: "", unread: false, noted: false };
      const count = collect(cleared, keys).rows.length;
      if (count > 0) return { offers: [], filtered: count };
    }
    return dead.length ? { offers: [], dead: dead.map((part) => part.raw) } : null;
  }

  async function load({ key, hash, count, venue, year }) {
    if (shards.has(key)) return getStats();
    let response;
    try { response = await fetch(new URL("../assets/data/" + key + "." + hash + ".json.gz", import.meta.url), { cache: "default" }); }
    catch { throw new Error("网络连接中断，论文下载失败"); }
    if (!response.ok) {
      // Carry the HTTP status on the error so callers can tell a removed
      // shard (404) from any other failure without guessing from the wording.
      const error = new Error("下载失败（HTTP " + response.status + "）");
      error.status = response.status;
      throw error;
    }
    let buffer;
    try { buffer = await response.arrayBuffer(); }
    catch { throw new Error("下载中断，未收到完整论文数据"); }
    const bytes = new Uint8Array(buffer);
    let text;
    if (bytes[0] === 0x1f && bytes[1] === 0x8b) {
      if (typeof DecompressionStream === "undefined") throw new Error("当前浏览器无法解压 gzip，请更新浏览器后重试");
      try {
        text = await new Response(new Blob([buffer]).stream().pipeThrough(new DecompressionStream("gzip"))).text();
      } catch {
        throw new Error("论文数据解压失败");
      }
    } else {
      text = new TextDecoder().decode(bytes);
    }
    let rows;
    try { rows = JSON.parse(text); } catch { throw new Error("无法解析论文数据"); }
    if (!Array.isArray(rows) || rows.length !== count) throw new Error("论文篇数与目录不一致");
    const records = [];
    for (let i = 0; i < rows.length; i++) {
      if (i && i % 1000 === 0 && typeof document !== "undefined") await new Promise((resolve) => setTimeout(resolve, 0));
      const row = rows[i];
      if (!Array.isArray(row) || row.length !== 13) throw new Error("论文记录格式不完整");
      const [id, rowVenue, rowYear, title, authors, abstract, track, topic, presentation, url, pdf_url, doi, openreview_id] = row;
      const idPrefix = key.replace("/", "-") + "-";
      if (typeof id !== "string" || !id.startsWith(idPrefix) || rowVenue !== venue || rowYear !== year ||
          typeof title !== "string" || !title.trim() || !Array.isArray(authors) || authors.some((name) => typeof name !== "string") ||
          row.slice(5).some((value) => value !== null && typeof value !== "string")) {
        throw new Error("论文记录与目录不一致");
      }
      const paper = { id, venue, year, title, authors, abstract, track, topic, presentation, url, pdf_url, doi, openreview_id };
      // Keep author phrase boundaries while sharing one ordinary-term stem
      // set, so matching stays bounded by fields rather than author count.
      const fields = SEARCH_FIELDS.map((field) => tokenTexts(paper[field] || ""));
      const authorTokens = authors.map((author) => tokenTexts(author));
      const authorStems = new Set(authorTokens.flat().map(stemSearchWord));
      records.push({ key, paper, fields, stems: fields.map((field) => new Set(field.map(stemSearchWord))), authorTokens, authorStems, titleKey: titleSortKey(paper.title) });
    }
    if (shards.has(key)) return getStats();
    const ids = new Set();
    for (const record of records) {
      if (ids.has(record.paper.id) || papers.has(record.paper.id)) {
        throw new Error("论文 ID 重复，未载入该届数据");
      }
      ids.add(record.paper.id);
    }
    const shardFacets = Object.fromEntries(Object.keys(facets).map((field) => [field, new Map()]));
    counts[key] = 0;
    for (const record of records) {
      const paper = record.paper;
      if (papers.has(paper.id)) continue;
      papers.set(paper.id, record);
      counts[key]++;
      for (const [field, counts] of Object.entries(facets)) {
        if (!paper[field]) continue;
        const value = String(paper[field]);
        counts.set(value, (counts.get(value) || 0) + 1);
        const local = shardFacets[field];
        local.set(value, (local.get(value) || 0) + 1);
      }
    }
    byShard[key] = facetValues(shardFacets);
    shards.add(key);
    revision++;
    cached = null;
    return getStats();
  }

  // Drop one loaded edition: its papers, facet counts and per-shard stats
  // all go, and the search cache is invalidated. Loading the same key again
  // afterwards fetches the current content-addressed file, so this is the
  // only way to move a loaded edition to a new directory revision — load()
  // is a no-op for a key already in shards. A key that is not loaded is a
  // no-op, not an error.
  function unload(key) {
    if (!shards.has(key)) return getStats();
    for (const [id, record] of papers) {
      if (record.key !== key) continue;
      papers.delete(id);
      for (const [field, facetCounts] of Object.entries(facets)) {
        const value = record.paper[field];
        if (!value) continue;
        const text = String(value);
        const next = (facetCounts.get(text) || 0) - 1;
        if (next <= 0) facetCounts.delete(text);
        else facetCounts.set(text, next);
      }
    }
    delete counts[key];
    delete byShard[key];
    shards.delete(key);
    revision++;
    cached = null;
    return getStats();
  }

  function getStats() {
    return { total: papers.size, facets: facetValues(facets), counts, byShard };
  }
  function facetValues(source) {
    return Object.fromEntries(Object.entries(source).map(([key, values]) => [key, [...values]]));
  }

  function detail(id, filters, keys, adjacent, savedPaper) {
    // A deep link or pasted ID may carry an uppercase venue slug; the
    // canonical form is what the corpus keys on, so fold it here and every
    // caller — reader, hash sync, fixture bridge — gets the same paper.
    id = parsePaperId(id)?.id || id;
    const paper = papers.get(id)?.paper || savedPaper;
    if (!paper) return {};
    let position = -1;
    let length = 0;
    let previous, next;
    if (adjacent) {
      position = adjacent.indexOf(id);
      length = adjacent.length;
      if (position >= 0) {
        previous = adjacent[position - 1];
        next = adjacent[position + 1];
      }
    } else {
      const { rows } = findResults(filters, keys);
      position = rows.findIndex((row) => row.paper.id === id);
      length = rows.length;
      if (position >= 0) {
        previous = rows[position - 1]?.paper.id;
        next = rows[position + 1]?.paper.id;
      }
    }
    const related = relatedPapers(paper, papers.values());
    return { paper, position, length, previous, next, related };
  }

  return async function run(action, payload) {
    switch (action) {
      case "load": return load(payload);
      case "unload": return unload(payload.key);
      case "search": {
        const { filters, keys, page, per } = payload;
        const { rows, facets } = findResults(filters, keys);
        const current = Math.max(1, Math.min(page, Math.ceil(rows.length / per)));
        const start = (current - 1) * per;
        const result = { page: current, total: rows.length, papers: rows.slice(start, start + per).map((row) => row.paper), facets };
        if (!rows.length) result.recovery = zeroRecovery(filters, keys);
        return result;
      }
      case "count": {
        const { rows, facets } = collect(payload.filters, payload.keys);
        return { count: rows.length, facets };
      }
      case "paper": return papers.get(parsePaperId(payload.id)?.id || payload.id)?.paper || null;
      case "detail": return detail(payload.id, payload.filters, payload.keys, payload.adjacent, payload.savedPaper);
      case "export-start":
      {
        const id = ++exportSequence;
        const papers = findResults(payload.filters, payload.keys).rows.map((row) => row.paper);
        exportSnapshots.set(id, papers);
        return { id, count: papers.length };
      }
      case "export-batch":
      {
        const papers = exportSnapshots.get(payload.id);
        if (!papers) throw new Error("导出已取消，请重新开始");
        return papers.slice(payload.offset, payload.offset + payload.size);
      }
      case "export-end":
        exportSnapshots.delete(payload.id);
        return null;
      default: throw new Error("无法完成论文请求");
    }
  };
}

if (typeof WorkerGlobalScope !== "undefined" && self instanceof WorkerGlobalScope) {
  const run = createCorpus();
  self.addEventListener("message", async ({ data: { id, action, payload } }) => {
    try { self.postMessage({ id, value: await run(action, payload) }); }
    catch (error) { self.postMessage({ id, error: { message: error.message, status: error.status ?? null } }); }
  });
  self.postMessage({ ready: true });
}

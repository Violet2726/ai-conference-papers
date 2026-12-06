function stemSearchWord(word) {
  if (word.length > 4 && word.endsWith("ies")) return word.slice(0, -3) + "y";
  if (word.length > 5 && word.endsWith("ing")) return word.slice(0, -3);
  if (word.length > 4 && word.endsWith("ed")) return word.slice(0, -2);
  if (word.length > 4 && word.endsWith("es")) return word.slice(0, -2);
  if (word.length > 3 && word.endsWith("s")) return word.slice(0, -1);
  return word;
}

// NFKC and Unicode letter/number boundaries are shared by search and highlighting.
function searchTokens(text, withPositions = false) {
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
  return [...normalized.matchAll(/[\p{L}\p{M}\p{N}]+/gu)].map((match) => ({
    text: match[0].toLowerCase(),
    start: positions ? positions[match.index][0] : match.index,
    end: positions ? positions[match.index + match[0].length - 1][1] : match.index + match[0].length,
  }));
}
function parseSearchQuery(query) {
  const parts = [];
  for (const item of query.matchAll(/"([^"]+)"|([^\s"]+)/g)) {
    const phrase = item[1] !== undefined;
    const raw = phrase ? item[1] : item[2];
    const words = searchTokens(raw).map((token) => token.text);
    if (!words.length) continue;
    if (phrase) parts.push({ phrase: true, words });
    else words.forEach((word, index) => parts.push({
      phrase: false, text: stemSearchWord(word),
      prefix: raw.endsWith("*") && index === words.length - 1,
    }));
  }
  return parts;
}
function queryHasNoSearchTerms(query) {
  return String(query || "").trim().length > 0 && parseSearchQuery(query).length === 0;
}
function matchTokenPart(tokens, part) {
  if (part.phrase) {
    return tokens.some((_, i) => part.words.every((word, offset) => tokens[i + offset] === word));
  }
  return tokens.some((word) => {
    const stem = stemSearchWord(word);
    return part.prefix ? stem.startsWith(part.text) : stem === part.text;
  });
}
function matchStem(stems, part) {
  if (!part.prefix) return stems.has(part.text);
  for (const word of stems) if (word.startsWith(part.text)) return true;
  return false;
}

/* Search and loading run in a worker. The same engine can run in-page if a
   browser or embedding policy disables workers. */
function createCorpus() {
  const papers = new Map();
  const shards = new Set();
  const facets = Object.fromEntries(["venue", "year", "presentation", "track", "topic"].map((key) => [key, new Map()]));
  const counts = {};
  const byShard = {};
  const weights = [6, 1, 2, 2];
  const collator = new Intl.Collator();
  let revision = 0;
  let cached;
  const exportSnapshots = new Map();
  let exportSequence = 0;

  function scorePaper(paper, parts, any) {
    const scores = new Array(parts.length).fill(0);
    const fields = paper.fields;
    for (let field = 0; field < fields.length; field++) {
      const fieldTokens = fields[field];
      for (let i = 0; i < parts.length; i++) {
        const part = parts[i];
        const matches = part.phrase ? matchTokenPart(fieldTokens, part) : matchStem(paper.stems[field], part);
        if (matches) scores[i] += weights[field];
      }
    }
    if (any) {
      const best = scores.reduce((max, score) => Math.max(max, score), 0);
      return best || -1;
    }
    return scores.includes(0) ? -1 : scores.reduce((total, score) => total + score, 0);
  }

  function collect(filters, keys) {
    const parts = parseSearchQuery(filters.q);
    if (queryHasNoSearchTerms(filters.q)) return [];
    const author = filters.author.normalize("NFKC").toLowerCase();
    const scope = keys ? new Set(keys) : null;
    const rows = [];
    for (const record of papers.values()) {
      const { paper, fields, key } = record;
      if (scope && !scope.has(key)) continue;
      if (filters.venue && filters.venue !== paper.venue) continue;
      if (filters.year && filters.year !== String(paper.year)) continue;
      if (filters.track && filters.track !== paper.track) continue;
      if (filters.topic && filters.topic !== paper.topic) continue;
      if (filters.presentation && filters.presentation !== paper.presentation) continue;
      if (author && !paper.authors.join(" ").normalize("NFKC").toLowerCase().includes(author)) continue;
      const score = parts.length ? scorePaper(record, parts, filters.any) : 0;
      if (score >= 0) rows.push({ paper, score });
    }
    return rows;
  }

  function findResults(filters, keys) {
    const key = JSON.stringify([revision, keys, filters]);
    if (cached?.key === key) return cached.rows;
    const rows = collect(filters, keys);
    const title = (a, b) => collator.compare(a.paper.title, b.paper.title);
    const newest = (a, b) => b.paper.year - a.paper.year || title(a, b);
    switch (filters.sort) {
      case "title": rows.sort(title); break;
      case "year-desc": rows.sort(newest); break;
      case "year-asc": rows.sort((a, b) => a.paper.year - b.paper.year || title(a, b)); break;
      default: rows.sort((a, b) => b.score - a.score || newest(a, b));
    }
    cached = { key, rows };
    return rows;
  }

  async function load({ key, hash, count, venue, year }) {
    if (shards.has(key)) return getStats();
    let response;
    try { response = await fetch("assets/data/" + key + "." + hash + ".json.gz", { cache: "default" }); }
    catch { throw new Error("网络连接中断，论文下载失败"); }
    if (!response.ok) throw new Error("下载失败（HTTP " + response.status + "）");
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
      const fields = [title, abstract || "", topic || "", authors.join(" ")].map((value) => searchTokens(value).map((token) => token.text));
      records.push({ key, paper, fields, stems: fields.map((field) => new Set(field.map(stemSearchWord))) });
    }
    if (shards.has(key)) return getStats();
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

  function getStats() {
    return { total: papers.size, facets: facetValues(facets), counts, byShard };
  }
  function facetValues(source) {
    return Object.fromEntries(Object.entries(source).map(([key, values]) => [key, [...values]]));
  }

  function detail(id, filters, keys, adjacent, savedPaper) {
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
      const rows = findResults(filters, keys);
      position = rows.findIndex((row) => row.paper.id === id);
      length = rows.length;
      if (position >= 0) {
        previous = rows[position - 1]?.paper.id;
        next = rows[position + 1]?.paper.id;
      }
    }
    const related = { venueTrack: [], author: [], topic: [] };
    const authors = new Set(paper.authors);
    for (const { paper: candidate } of papers.values()) {
      if (candidate.id === id) continue;
      if (related.venueTrack.length < 5 && candidate.venue === paper.venue && candidate.track && candidate.track === paper.track) related.venueTrack.push(candidate);
      if (related.author.length < 5 && candidate.authors.some((author) => authors.has(author))) related.author.push(candidate);
      if (related.topic.length < 5 && candidate.topic && candidate.topic === paper.topic) related.topic.push(candidate);
      if (Object.values(related).every((list) => list.length >= 5)) break;
    }
    return { paper, position, length, previous, next, related };
  }

  return async function run(action, payload) {
    switch (action) {
      case "load": return load(payload);
      case "search": {
        const { filters, keys, page, per } = payload;
        const rows = findResults(filters, keys);
        const current = Math.max(1, Math.min(page, Math.ceil(rows.length / per)));
        const start = (current - 1) * per;
        return { page: current, total: rows.length, papers: rows.slice(start, start + per).map((row) => row.paper) };
      }
      case "count": return collect(payload.filters, payload.keys).length;
      case "paper": return papers.get(payload.id)?.paper || null;
      case "detail": return detail(payload.id, payload.filters, payload.keys, payload.adjacent, payload.savedPaper);
      case "export-start":
      {
        const id = ++exportSequence;
        const papers = findResults(payload.filters, payload.keys).map((row) => row.paper);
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
    catch (error) { self.postMessage({ id, error: error.message }); }
  });
  self.postMessage({ ready: true });
}

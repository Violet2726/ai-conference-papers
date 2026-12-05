/* AI Conference Papers — final logic only.
   Data: same-origin assets/data/<slug>/<year>.json.gz, one compact
   JSON array per shard. No other data source. */
const $ = (s) => document.querySelector(s);
const TOTAL = 97155, SHARDS = 42;
const VENUES = ["NeurIPS", "ICML", "ICLR", "CVPR", "ICCV", "ACL", "AAAI", "KDD", "ACM MM", "WWW", "SIGIR"];
const SLUG = { "NeurIPS": "neurips", "ICML": "icml", "ICLR": "iclr", "CVPR": "cvpr", "ICCV": "iccv", "ACL": "acl", "AAAI": "aaai", "KDD": "kdd", "ACM MM": "acmmm", "WWW": "www", "SIGIR": "sigir" };
/* Compact record order: id, venue, year, title, authors, abstract,
   track, topic, presentation, url, pdf_url, doi, openreview_id */
const fmt = (n) => Number(n).toLocaleString("en-US");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const yieldUI = () => new Promise((r) => setTimeout(r, 0));

const papers = new Map();          // id -> paper object
const loaded = new Set();          // "slug/year"
let loadingAll = false, paused = false, loading = false;
let lastResults = [], shown = 0, lastMs = 0, lastQuery = "";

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
function bibtex(p) {
  const first = (p.authors[0] || "Unknown").trim().split(/\s+/).pop().replace(/[^A-Za-z]/g, "") || "unknown";
  const word = (p.title || "paper").split(/[^A-Za-z0-9]+/).filter(Boolean)[0] || "paper";
  const lines = [`@inproceedings{${(first + p.year + word).toLowerCase()},`, `  title = {${p.title}},`, `  author = {${p.authors.join(" and ")}},`, `  booktitle = {Proceedings of ${p.venue} ${p.year}},`, `  year = {${p.year}},`];
  if (p.url) lines.push(`  url = {${p.url}},`);
  if (p.doi) lines.push(`  doi = {${p.doi}},`);
  lines.push("}");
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
  if (kind === "bib") download(name, list.map(bibtex).join("\n\n"));
  else if (kind === "md") download(name, list.map((p) => `## ${p.title}\n\n- ${p.venue} ${p.year} · ${p.track || ""} · ${p.presentation || ""}\n- 作者：${p.authors.join(", ")}\n- 链接：${p.url || ""}${p.pdf_url ? " · PDF：" + p.pdf_url : ""}\n\n${p.abstract || ""}\n`).join("\n"));
  else if (kind === "csv") download(name, ["id,venue,year,title,authors,track,topic,presentation,url,pdf_url,doi", ...list.map((p) => [p.id, p.venue, p.year, p.title, p.authors.join("; "), p.track, p.topic, p.presentation, p.url, p.pdf_url, p.doi].map(csvCell).join(","))].join("\n"), "text/csv");
  else download(name, JSON.stringify(list, null, 2), "application/json");
}

/* ---- scope / dashboard (manifest only) ---- */
let manifest = null;
function updateScope() {
  $("#scope").textContent = `已加载 ${fmt(papers.size)} / ${fmt(TOTAL)} 篇 · ${loaded.size} / ${SHARDS} 分片`;
  $("#search-scope").textContent = `当前检索范围：已加载 ${fmt(papers.size)} 篇（${loaded.size} / ${SHARDS} 分片）`;
  $("#progress-fill").style.width = (loaded.size / SHARDS * 100).toFixed(1) + "%";
}
async function loadManifest() {
  const r = await fetch("assets/manifest.json");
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
  for (const sel of ["#load-venue", "#f-venue"]) {
    const el = $(sel);
    for (const v of VENUES) { const o = document.createElement("option"); o.value = v; o.textContent = v; el.appendChild(o); }
  }
  refreshLoadYears();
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
        $("#load-venue").value = v; refreshLoadYears(); $("#load-year").value = String(y);
        await loadShard(SLUG[v], y);
        $("#f-venue").value = v; $("#f-year").value = String(y);
        doSearch();
        $("#search-panel").scrollIntoView({ behavior: "smooth" });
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
async function loadShard(slug, year) {
  const key = `${slug}/${year}`;
  if (loaded.has(key)) { $("#load-status").textContent = `${key} 已加载`; return true; }
  if (typeof DecompressionStream === "undefined") throw new Error("浏览器不支持 gzip 解压，请用新版 Chrome / Edge / Firefox");
  const err = $("#load-error"); err.hidden = true;
  $("#load-status").textContent = `正在加载 ${key} …`;
  try {
    const r = await fetch(`assets/data/${slug}/${year}.json.gz`);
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
    updateScope(); refreshFacets();
    $("#load-status").textContent = `${key} 已加载：${fmt(added)} 篇`;
    return true;
  } catch (e) {
    err.hidden = false; err.textContent = `加载 ${key} 失败：${e.message}`;
    $("#load-status").textContent = `加载 ${key} 失败`;
    return false;
  }
}
async function loadAll() {
  if (loadingAll) return;
  loadingAll = true; paused = false;
  $("#pause-btn").hidden = false; $("#pause-btn").textContent = "暂停";
  $("#load-all-btn").disabled = true;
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
  doSearch();
}
$("#pause-btn").onclick = () => { paused = true; $("#pause-btn").textContent = "已暂停"; };
$("#load-one-btn").onclick = async () => {
  if (loading) return; loading = true;
  await loadShard(SLUG[$("#load-venue").value], $("#load-year").value);
  loading = false; doSearch();
};
$("#load-all-btn").onclick = loadAll;
$("#load-venue").addEventListener("change", refreshLoadYears);

/* ---- facets (from loaded papers only) ---- */
function refreshFacets() {
  const tracks = new Map(), topics = new Map();
  for (const p of papers.values()) {
    if (p.track) tracks.set(p.track, (tracks.get(p.track) || 0) + 1);
    if (p.topic) topics.set(p.topic, (topics.get(p.topic) || 0) + 1);
  }
  for (const [map, sel, label] of [[tracks, "#f-track", "轨道"], [topics, "#f-topic", "方向"]]) {
    const el = $(sel), cur = el.value;
    el.innerHTML = `<option value="">全部${label}</option>`;
    for (const [v, n] of [...map.entries()].sort((a, b) => b[1] - a[1]).slice(0, 120)) {
      const o = document.createElement("option"); o.value = v; o.textContent = `${v} (${fmt(n)})`; el.appendChild(o);
    }
    el.value = [...map.keys()].includes(cur) ? cur : "";
  }
}

/* ---- search (loaded papers only) ---- */
function parseQuery(q) {
  const phrases = [], terms = [];
  let rest = q.replace(/"([^"]+)"/g, (_, p) => { phrases.push(p.toLowerCase()); return " "; });
  for (const t of rest.split(/\s+/).filter(Boolean)) terms.push(t);
  return { phrases, terms };
}
function matchPaper(p, { phrases, terms }, any) {
  const title = (p.title || "").toLowerCase(), abs = (p.abstract || "").toLowerCase(), top = (p.topic || "").toLowerCase(), auth = p.authors.join(" ").toLowerCase();
  const hay = { title, abs, top, auth };
  let score = 0;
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
  if (any) { score = Math.max(...parts); return score > 0 ? score : -1; }
  if (parts.some((s) => s === 0)) return -1;
  return parts.reduce((a, b) => a + b, 0);
}
function doSearch() {
  const t0 = performance.now();
  const q = $("#search-input").value.trim(), any = $("#f-any").checked;
  const venue = $("#f-venue").value, year = $("#f-year").value, track = $("#f-track").value, topic = $("#f-topic").value, pres = $("#f-presentation").value, author = $("#f-author").value.trim().toLowerCase();
  const parsed = parseQuery(q);
  const out = [];
  for (const p of papers.values()) {
    if (venue && p.venue !== venue) continue;
    if (year && String(p.year) !== year) continue;
    if (track && p.track !== track) continue;
    if (topic && p.topic !== topic) continue;
    if (pres && p.presentation !== pres) continue;
    if (author && !p.authors.join(" ").toLowerCase().includes(author)) continue;
    const score = q ? matchPaper(p, parsed, any) : 0;
    if (q && score < 0) continue;
    out.push({ ...p, score });
  }
  const sort = $("#f-sort").value;
  out.sort((a, b) => sort === "title" ? a.title.localeCompare(b.title) : sort === "year" ? b.year - a.year || a.title.localeCompare(b.title) : (b.score - a.score) || b.year - a.year || a.title.localeCompare(b.title));
  lastResults = out; shown = 0; lastQuery = q; lastMs = Math.round(performance.now() - t0);
  $("#result-count").textContent = `共 ${fmt(out.length)} 篇（在已加载的 ${fmt(papers.size)} 篇中）`;
  $("#result-ms").textContent = `用时 ${lastMs} ms`;
  renderResults();
}
function renderResults() {
  const box = $("#results"); box.innerHTML = "";
  if (!lastResults.length) { box.innerHTML = '<p class="muted">没有找到符合条件的论文。先加载更多分片，或换个关键词、放宽筛选试试。</p>'; $("#more-btn").hidden = true; return; }
  shown = Math.min(shown + 100, lastResults.length);
  for (const p of lastResults.slice(0, shown)) box.appendChild(paperCard(p));
  $("#more-btn").hidden = shown >= lastResults.length;
  $("#more-btn").textContent = `显示更多（已显示 ${fmt(shown)} / ${fmt(lastResults.length)} 篇）`;
}
$("#more-btn").onclick = renderResults;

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
  const box = $("#reading-list");
  box.innerHTML = l.length ? "" : '<p class="muted">清单还是空的。在结果里点「＋ 加入清单」收藏论文。</p>';
  for (const p of l) box.appendChild(paperCard(p));
}
function paperCard(p) {
  const el = document.createElement("article"); el.className = "card";
  const pres = p.presentation ? `<span class="badge">${esc(p.presentation)}</span>` : "";
  const links = [
    p.url ? `<a class="linkbtn" href="${esc(p.url)}" target="_blank" rel="noopener">论文页 ↗</a>` : "",
    p.pdf_url ? `<a class="linkbtn" href="${esc(p.pdf_url)}" target="_blank" rel="noopener">PDF ↗</a>` : "",
    p.doi ? `<a class="linkbtn" href="https://doi.org/${esc(p.doi)}" target="_blank" rel="noopener">DOI ↗</a>` : "",
    p.openreview_id ? `<a class="linkbtn" href="https://openreview.net/forum?id=${esc(p.openreview_id)}" target="_blank" rel="noopener">OpenReview ↗</a>` : "",
  ].filter(Boolean).join("");
  el.innerHTML = `
    <h4><a href="#" data-detail="${esc(p.id)}">${highlight(p.title, lastQuery)}</a></h4>
    <div class="meta"><span><strong>${esc(p.venue)}</strong> ${p.year}</span><span>${esc(p.track || "")}</span>${pres}<span>${esc(p.topic || "")}</span>${p.score ? `<span>相关度 ${p.score}</span>` : ""}</div>
    <div class="meta">${esc(p.authors.join(", "))}</div>
    <p class="abs">${highlight(p.abstract || "（无摘要）", lastQuery)}</p>
    <div class="card-actions">${links}
      <button class="btn small" data-detail="${esc(p.id)}">详情</button>
      <button class="btn small" data-list="${esc(p.id)}">${inList(p.id) ? "✓ 已在清单" : "＋ 加入清单"}</button>
      <button class="btn small" data-bib="${esc(p.id)}">复制 BibTeX</button>
    </div>`;
  el.querySelectorAll("[data-detail]").forEach((b) => b.addEventListener("click", (e) => { e.preventDefault(); openDetail(p.id); }));
  el.querySelectorAll("[data-list]").forEach((b) => b.addEventListener("click", () => toggleList(p)));
  el.querySelectorAll("[data-bib]").forEach((b) => b.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(bibtex(p)); b.textContent = "已复制 ✓"; setTimeout(() => { b.textContent = "复制 BibTeX"; }, 1200); }
    catch { alert(bibtex(p)); }
  }));
  return el;
}
function openDetail(id) {
  const p = papers.get(id) || getList().find((x) => x.id === id);
  if (!p) return;
  const body = $("#modal-body");
  body.innerHTML = `
    <h3>${esc(p.title)}</h3>
    <div class="meta"><span><strong>${esc(p.venue)}</strong> ${p.year}</span><span>${esc(p.track || "")}</span><span>${esc(p.presentation || "")}</span><span>${esc(p.topic || "")}</span></div>
    <dl class="kv">
      <dt>作者</dt><dd>${esc(p.authors.join(", "))}</dd>
      <dt>论文 ID</dt><dd><code>${esc(p.id)}</code></dd>
      ${p.doi ? `<dt>DOI</dt><dd><a href="https://doi.org/${esc(p.doi)}" target="_blank" rel="noopener">${esc(p.doi)}</a></dd>` : ""}
      ${p.openreview_id ? `<dt>OpenReview</dt><dd><a href="https://openreview.net/forum?id=${esc(p.openreview_id)}" target="_blank" rel="noopener">${esc(p.openreview_id)}</a></dd>` : ""}
    </dl>
    <h4>摘要</h4><p class="full-abs">${esc(p.abstract || "（无摘要）")}</p>
    <div class="card-actions" style="margin:12px 0">
      ${p.url ? `<a class="linkbtn" href="${esc(p.url)}" target="_blank" rel="noopener">论文页 ↗</a>` : ""}
      ${p.pdf_url ? `<a class="linkbtn" href="${esc(p.pdf_url)}" target="_blank" rel="noopener">PDF ↗</a>` : ""}
      <button class="btn small" id="modal-list">${inList(p.id) ? "✓ 已在清单" : "＋ 加入清单"}</button>
    </div>
    <h4>BibTeX</h4><pre>${esc(bibtex(p))}</pre>
    <button class="btn small" id="modal-copy-bib">复制 BibTeX</button>`;
  $("#modal").hidden = false;
  $("#modal-list").onclick = () => { toggleList(p); $("#modal-list").textContent = inList(p.id) ? "✓ 已在清单" : "＋ 加入清单"; };
  $("#modal-copy-bib").onclick = async () => { try { await navigator.clipboard.writeText(bibtex(p)); } catch { alert(bibtex(p)); } };
}

/* ---- wiring ---- */
$("#search-btn").onclick = doSearch;
$("#search-input").addEventListener("keydown", (e) => { if (e.key === "Enter") doSearch(); });
$("#clear-btn").onclick = () => {
  for (const id of ["search-input", "f-author"]) $("#" + id).value = "";
  for (const id of ["f-venue", "f-year", "f-track", "f-topic", "f-presentation"]) $("#" + id).value = "";
  $("#f-any").checked = false; $("#f-sort").value = "relevance";
  doSearch();
};
for (const id of ["f-venue", "f-year", "f-track", "f-topic", "f-presentation", "f-sort"]) document.getElementById(id).addEventListener("change", doSearch);
$("#f-author").addEventListener("change", doSearch);
$("#f-any").addEventListener("change", doSearch);
document.querySelectorAll(".chip").forEach((c) => c.addEventListener("click", () => { $("#search-input").value = c.dataset.q; doSearch(); $("#search-panel").scrollIntoView({ behavior: "smooth" }); }));
$("#reading-list-btn").onclick = () => { const p = $("#reading-list-panel"); p.hidden = !p.hidden; if (!p.hidden) p.scrollIntoView({ behavior: "smooth" }); };
$("#clear-list-btn").onclick = () => { if (confirm("清空阅读清单？")) setList([]); };
document.querySelectorAll("[data-export]").forEach((b) => b.addEventListener("click", () => exportPapers(getList(), b.dataset.export, `reading-list.${b.dataset.export === "bib" ? "bib" : b.dataset.export}`)));
$("#export-results-btn").onclick = () => exportPapers(lastResults.slice(0, shown), $("#export-kind").value, `results.${$("#export-kind").value === "bib" ? "bib" : $("#export-kind").value}`);
$("#modal-close").onclick = () => { $("#modal").hidden = true; };
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal") $("#modal").hidden = true; });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("#modal").hidden = true; });

updateScope();
loadManifest().catch((e) => { $("#load-error").hidden = false; $("#load-error").textContent = "统计加载失败：" + e.message; });
updateListUI();

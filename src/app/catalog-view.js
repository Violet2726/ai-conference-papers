import { queryHasNoSearchTerms } from "../corpus.js";
import { escapeHTML as esc, safeHref } from "../paper-format.js";
import { $, $$, fmt, formatBytes, icon, makeButton, narrow } from "./ui.js";

export function createCatalogView({ catalog, state, getSearch, filtersUI }) {
function renderLoadState() {
  const available = !!catalog.manifest;
  let startEntry = null;
  for (const container of $$(".range-fields")) {
    for (const select of $$("select", container)) select.disabled = !available || !!catalog.batch;
    const entry = catalog.selectRange(container);
    if (container.id === "start-range") startEntry = entry;
  }
  const status = $("#load-status");
  if (catalog.batch) {
    const active = catalog.batch.current ? `正在加载 ${catalog.shardLabel(catalog.batch.current)}。` : "";
    const downloaded = catalog.batchDownloadedBytes();
    const downloadedText = downloaded === null ? "" : ` · 已下载约 ${formatBytes(downloaded)}`;
    status.textContent = catalog.batch.paused
      ? `${active ? "当前下载结束后暂停。" : "已暂停。"} 已完成 ${catalog.batch.completed} / ${catalog.batch.keys.length} 个分片${downloadedText}。`
      : `${catalog.batch.label}。${active} 已完成 ${catalog.batch.completed} / ${catalog.batch.keys.length} 个分片${downloadedText}。`;
  } else if (catalog.loading) status.textContent = "正在读取论文目录…";
  else status.textContent = catalog.loadMessage || (available ? "请选择一个会议年份开始。" : "无法读取论文目录。");
  const progress = $("#load-progress");
  progress.hidden = !catalog.batch;
  if (catalog.batch) {
    progress.max = catalog.batch.keys.length;
    progress.value = catalog.batch.completed;
  }
  $("#pause-btn").hidden = !catalog.batch;
  $("#pause-btn").textContent = catalog.batch?.paused ? "继续加载" : "暂停";
  $("#load-all-btn").disabled = !available || !!catalog.batch || catalog.loaded.size === catalog.entries.length;
  const totalBytes = catalog.totalDownloadBytes();
  $("#load-all-btn").textContent = available ? `加载全库（${catalog.entries.length} 个分片${totalBytes === null ? "" : ` · 约 ${formatBytes(totalBytes)}`}）` : "加载全库";
  $("#manifest-retry").hidden = !catalog.error && !catalog.stale;
  $("#retry-load-btn").hidden = catalog.failedLoads.size === 0;
  $("#retry-load-btn").textContent = [...catalog.failedLoads.values()].some((failure) => failure.status === 404)
    ? "更新目录并恢复" : "重试失败项";
  $("#retry-load-btn").disabled = !!catalog.batch;
  const error = $("#load-error");
  const messages = [...catalog.failedLoads].slice(0, 3).map(([key, failure]) => `${catalog.shardLabel(catalog.byKey.get(key))}：${failure.message}`);
  if (catalog.failedLoads.size > 3) messages.push(`另有 ${catalog.failedLoads.size - 3} 项失败`);
  error.textContent = catalog.error ? `论文目录读取失败：${catalog.error}。请重试。`
    : catalog.stale ? `正在使用本地缓存的论文目录（更新于 ${catalog.manifest.updated || "未知日期"}），可能不是最新版本。联网后点击重试可获取最新目录。`
    : messages.join(" · ");
  error.hidden = !error.textContent;
  const browseStatus = $("#browse-status");
  browseStatus.hidden = available;
  browseStatus.replaceChildren(document.createTextNode(catalog.error ? "无法读取论文目录。 " : "正在读取论文目录…"));
  if (catalog.error) browseStatus.append(makeButton("重试", catalog.loadManifest));
  const startDescription = $("#start-description");
  // The starter edition is named against the whole library: a first
  // search from the top bar loads exactly this edition, so the panel
  // must not let "9,002 篇" read as the corpus size.
  const startScope = startEntry
    ? `${catalog.shardLabel(startEntry)} · ${fmt(startEntry.count)} 篇${catalog.manifest && catalog.manifest.totals.papers > startEntry.count ? `（全库 ${fmt(catalog.manifest.totals.papers)} 篇）` : ""}${Number.isSafeInteger(startEntry.bytes_gz) ? ` · 下载约 ${formatBytes(startEntry.bytes_gz)}` : ""}`
    : "";
  // A failed edition is a persistent state of the start panel, not only
  // a toast: when nothing loaded, the panel is the whole surface, and
  // returning to it after the toast expires must still say what failed
  // and that the button retries it (the scope dialog's error line is
  // behind a closed dialog here).
  const startFailure = startEntry && !catalog.batch ? catalog.failedLoads.get(startEntry.key) : null;
  startDescription.textContent = !available && catalog.loading
    ? "正在读取论文目录…"
    : catalog.batch
    ? status.textContent
    : catalog.error ? "无法读取论文目录。请在管理数据中重试。"
    : startFailure ? `${catalog.shardLabel(startEntry)} 加载失败：${startFailure.message}。可重试，或换一个会议年份。`
    : !catalog.loaded.size && queryHasNoSearchTerms(state.q)
    ? "请输入可检索的文字或数字。"
      : state.q
        ? startScope ? `将检索“${state.q}” · ${startScope}。` : `加载后将检索“${state.q}”。`
        : startScope ? `${startScope}。` : "选择一个会议年份，加载其中的论文。";
  $("#start-load").setAttribute("aria-busy", String(!!catalog.batch || (!available && catalog.loading)));
  $("#scope-data-details").textContent = available
    ? `目录更新于 ${catalog.manifest.updated || "未知日期"}${catalog.stale ? "（本地缓存，可能不是最新）" : ""}。全库 ${fmt(catalog.manifest.totals.papers)} 篇，分为 ${catalog.entries.length} 个会议年份${totalBytes === null ? "" : `；下载约 ${formatBytes(totalBytes)}（已缓存的分片不再重复下载）`}；当前已加载 ${catalog.loaded.size} 届。`
    : "目录就绪后可查看各会议年份的数据。";
  if ($("#scope-dialog").open) catalog.renderScopeIntent();
  if ($("#scope-dialog").open) renderLoadedEntries();
}
const seenVenueGroupKeys = new Set();
function renderLoadedEntries() {
  const list = $("#loaded-entries");
  const openKeys = new Set($$("details[open]", list).map((details) => details.dataset.stateKey).filter(Boolean));
  const groupDefaultOpen = new Map();
  const editionMarkup = (entry) => {
    const status = catalog.loaded.has(entry.key) ? "已加载" : catalog.failedLoads.has(entry.key) ? "加载失败" : catalog.batch?.current?.key === entry.key ? "正在加载" : "待加载";
    const count = catalog.stats.counts[entry.key] ?? entry.count;
    const coverageLabels = { abstract: "摘要", topic: "方向", presentation: "报告形式", pdf_url: "PDF", doi: "DOI", openreview_id: "OpenReview" };
    const coverage = Object.entries(coverageLabels).filter(([field]) => Number.isSafeInteger(entry.coverage[field]))
      .map(([field, label]) => `${label} ${fmt(entry.coverage[field])}/${fmt(entry.count)}`).join(" · ");
    const sources = entry.sources.map((source) => safeHref(source)).filter(Boolean);
    const sourceGroups = new Map();
    for (const source of sources) {
      const parsed = new URL(source);
      const kind = classifyEditionSource(parsed);
      if (!sourceGroups.has(kind)) sourceGroups.set(kind, []);
      sourceGroups.get(kind).push({ source, parsed });
    }
    const sourceNote = [...sourceGroups.keys()].join(" · ") || "来源 URL 未记录";
    const sourceMarkup = [...sourceGroups].map(([kind, items]) => {
      const links = items.map(({ source, parsed }, index) => {
        const label = editionSourceLabel(parsed, index, items.length);
        return `<li><a data-focus-key="source-link:${esc(entry.key)}:${esc(source)}" href="${esc(source)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a></li>`;
      }).join("");
      return items.length === 1 ? `<ul>${links}</ul>` : `<details class="source-group" data-state-key="source:${esc(entry.key)}:${esc(kind)}"><summary data-focus-key="source:${esc(entry.key)}:${esc(kind)}">${esc(kind)} · ${items.length} 个来源</summary><ul>${links}</ul></details>`;
    }).join("");
    return `<li><details class="edition-detail" data-state-key="edition:${esc(entry.key)}"><summary data-focus-key="edition:${esc(entry.key)}"><span>${esc(catalog.shardLabel(entry))}</span><span>${status} · ${fmt(count)} 篇${Number.isSafeInteger(entry.bytes_gz) ? ` · 下载约 ${formatBytes(entry.bytes_gz)}` : ""}</span></summary><div class="edition-provenance"><p>来源数据采集于 ${esc(entry.retrieved || "未知日期")} · ${coverage || `${fmt(count)} 篇`}</p><p>${esc(sourceNote)}</p>${sourceMarkup || "<p>来源 URL 未记录。</p>"}</div></details></li>`;
  };
  const markup = catalog.venues.map((venue) => {
    const editions = catalog.entries.filter((entry) => entry.venue === venue).sort((a, b) => b.year - a.year);
    if (!editions.length) return "";
    const totalPapers = editions.reduce((sum, entry) => sum + (catalog.stats.counts[entry.key] ?? entry.count), 0);
    const loadedCount = editions.filter((entry) => catalog.loaded.has(entry.key)).length;
    const failedCount = editions.filter((entry) => catalog.failedLoads.has(entry.key)).length;
    const key = `venue-group:${venue}`;
    if (!seenVenueGroupKeys.has(key)) {
      seenVenueGroupKeys.add(key);
      if (loadedCount > 0 || failedCount > 0) groupDefaultOpen.set(key, true);
    }
    return `<li><details class="venue-group" data-state-key="${esc(key)}"><summary data-focus-key="${esc(key)}"><span>${esc(venue)}</span><span>${fmt(totalPapers)} 篇 · 已加载 ${loadedCount}/${editions.length} 届</span></summary><ul class="venue-editions">${editions.map(editionMarkup).join("")}</ul></details></li>`;
  }).join("");
  const missing = [...new Set([...catalog.unavailableScopeKeys(), catalog.unavailableRangeFilter()?.key].filter(Boolean))];
  const missingMarkup = missing.map((key) => `<li class="missing-edition"><span>${esc(catalog.rangeKeyLabel(key))}</span><span>此目录未收录</span></li>`).join("");
  const combined = missingMarkup + markup;
  if (list.innerHTML !== combined) {
    const dialog = list.closest("dialog");
    const dialogScrollTop = dialog?.scrollTop || 0;
    const listScrollTop = list.scrollTop;
    const hadFocus = list.contains(document.activeElement);
    const focusKey = hadFocus ? document.activeElement.dataset.focusKey : "";
    list.innerHTML = combined;
    for (const details of $$(".edition-detail[data-state-key], .source-group[data-state-key], .venue-group[data-state-key]", list)) {
      details.open = openKeys.has(details.dataset.stateKey) || groupDefaultOpen.has(details.dataset.stateKey);
    }
    if (focusKey) $$(".edition-detail [data-focus-key], .source-group [data-focus-key], .venue-group [data-focus-key]", list)
      .find((element) => element.dataset.focusKey === focusKey)?.focus({ preventScroll: true });
    list.scrollTop = listScrollTop;
    if (dialog) dialog.scrollTop = dialogScrollTop;
  }
}
function classifyEditionSource(url) {
  const host = url.hostname.toLowerCase();
  const path = url.pathname.toLowerCase();
  if (/\/static\/virtual\/data\//.test(path) || /acceptedpapers|orals-posters|programme|program/.test(path)) return "会议录用日程";
  if (["openaccess.thecvf.com", "proceedings.neurips.cc", "aclanthology.org", "www.aclanthology.org", "proceedings.mlr.press", "dl.acm.org"].includes(host)) return "论文开放档案";
  if (host === "api.crossref.org" || host === "api.openalex.org" || host === "dblp.org") return "元数据补全";
  if (host === "sparql.dblp.org") return "元数据补全";
  if (host === "raw.githubusercontent.com" && path.startsWith("/acl-org/acl-anthology/")) return "论文开放档案";
  if (host === "ojs.aaai.org" && path.startsWith("/index.php/aaai/")) return "论文开放档案";
  if ((host === "aaai.org" || host === "www.aaai.org") && path.startsWith("/proceeding/aaai-")) return "论文开放档案";
  if (host === "www.sigweb.hosting.acm.org" && path.startsWith("/toc/")) return "论文开放档案";
  if (host === "kdd.org" || host === "www.kdd.org" || /^kdd20\d{2}\.kdd\.org$/.test(host)) return "论文开放档案";
  if (/^(?:www\.)?(?:acmmm\d{4}|20\d{2}\.acmmm)\.org$/.test(host) || host === "www.acmmm.org") {
    if (/accepted|program|programme|schedule|bni/.test(path)) return "会议录用日程";
    return /paper|proceed|toc|list/.test(path) ? "论文开放档案" : "会议录用日程";
  }
  if (host === "sigir-2024.github.io" || host === "sigir2025.dei.unipd.it") {
    return /accepted/.test(path) ? "会议录用日程" : "论文开放档案";
  }
  if (host === "openreview.net") return "OpenReview 论文与评审页面";
  return "其他来源";
}
function editionSourceLabel(url, index, total) {
  const host = url.hostname.toLowerCase();
  if (host === "api.openalex.org") return `OpenAlex 元数据批次 ${index + 1}/${total}`;
  if (host === "api.crossref.org") {
    const offset = url.searchParams.get("offset");
    return offset !== null ? `Crossref 元数据 · offset ${offset}` : `Crossref 元数据批次 ${index + 1}/${total}`;
  }
  return `${url.hostname}${url.pathname}${url.search ? " · 查询参数" : ""}`;
}
function updateScope() {
  const total = catalog.scopedCount();
  const rangeTotal = catalog.scopeCorpusCount();
  const rangeUnavailable = !!catalog.manifest && (catalog.unavailableScopeKeys().length > 0 || !!catalog.unavailableRangeFilter());
  const focusStart = total > 0 && $("#start-panel").contains(document.activeElement);
  $("#scope").textContent = !catalog.manifest || !catalog.loaded.size ? "尚未加载论文" : catalog.loaded.size === catalog.entries.length
    ? `全库 ${catalog.entries.length} 届` : `已载入 ${catalog.loaded.size}/${catalog.entries.length} 届`;
  $("#rail-scope-note").textContent = catalog.manifest ? `全库 ${fmt(catalog.manifest.totals.papers)} 篇 · ${catalog.loaded.size}/${catalog.entries.length} 个会议年份` : "按会议和年份加载";
  const names = catalog.scope ? [...catalog.scope].map(catalog.rangeKeyLabel) : [];
  const rangeName = catalog.scope ? names.length <= 2 ? names.join("、") : `${names.length} 个会议年份` : "全部已加载";
  // Three scope states, kept distinct wherever the scope is named:
  // what is being searched now, what this browser already holds, and
  // what is still loading toward a switch.
  const loadingCount = catalog.batch ? [...catalog.batch.keys].filter((key) => !catalog.loaded.has(key)).length : 0;
  const scopeStates = [
    `此刻在搜 ${rangeName} · ${fmt(rangeTotal)} 篇`,
    catalog.manifest && `本机已有 ${catalog.loaded.size}/${catalog.entries.length} 届`,
    loadingCount && `准备切换：载入中 ${loadingCount} 届`,
  ].filter(Boolean);
  const rangeLong = scopeStates.join(" · ");
  const loadedStat = $("#stat-loaded");
  if (loadedStat && catalog.manifest) {
    loadedStat.hidden = false;
    loadedStat.innerHTML = `本机已载入 <strong>${catalog.loaded.size}/${catalog.entries.length}</strong> 届`;
  }
  $("#result-scope").textContent = narrow.matches ? scopeStates[0] : rangeLong;
  $("#result-scope").parentElement.setAttribute("aria-label", rangeLong);
  if (catalog.batch && getSearch().successfulSearch && getSearch().lastPage.total) {
    const pendingKeys = new Set(catalog.scope || [...catalog.loaded, ...catalog.batch.keys]);
    const sameView = JSON.stringify([getSearch().successfulSearch.filters, getSearch().successfulSearch.page, getSearch().successfulSearch.per]) ===
      JSON.stringify([getSearch().queryState(), getSearch().lastPage.page, state.per]);
    const expands = getSearch().successfulSearch.keys.length < pendingKeys.size && getSearch().successfulSearch.keys.every((key) => pendingKeys.has(key));
    if (sameView && expands) {
      getSearch().staleSearch = { filters: getSearch().successfulSearch.filters, readIds: getSearch().successfulSearch.readIds || [], keys: getSearch().successfulSearch.keys, scopeKeys: getSearch().successfulSearch.scopeKeys, page: getSearch().successfulSearch.page, per: getSearch().successfulSearch.per };
      const pendingCount = [...pendingKeys].filter((key) => !catalog.loaded.has(key)).length;
      $("#result-stale").textContent = `当前显示已检索 ${getSearch().staleSearch.keys.length}/${getSearch().staleSearch.scopeKeys.length} 届的 ${fmt(getSearch().lastPage.total)} 篇结果；正在载入其余 ${pendingCount} 届。`;
      $("#result-stale").hidden = false;
      $("#export-results-btn").disabled = true;
      $$("#pager-top button, #pager-bottom button").forEach((button) => { button.disabled = true; });
    }
  }
  // The range action names the one step that widens what is searched.
  // While editions remain unloaded that step is loading the rest of the
  // library — with its remaining cost, disclosed before the click like
  // every other load — not "search all loaded", which in the common
  // first-visit state (loaded == scope) would change nothing. Only once
  // the whole library is on this machine does clearing the scope become
  // the widening step. It stays in the navigation row at every width:
  // burying the expand path in the overflow menu is what let a partial
  // scope pass for the whole library on phones.
  const rangeAction = $("#search-all-loaded");
  rangeAction.hidden = !catalog.scope;
  if (catalog.scope && catalog.manifest && catalog.loaded.size < catalog.entries.length) {
    const remaining = catalog.entries.filter((entry) => !catalog.loaded.has(entry.key));
    const remainingBytes = remaining.every((entry) => Number.isSafeInteger(entry.bytes_gz))
      ? remaining.reduce((sum, entry) => sum + entry.bytes_gz, 0) : null;
    rangeAction.textContent = `扩大到全库检索（再载入 ${remaining.length} 届${remainingBytes === null ? "" : ` · 约 ${formatBytes(remainingBytes)}`}）`;
  } else {
    rangeAction.textContent = "在全部已加载论文中检索";
  }
  $("#search-view").classList.toggle("has-results", total > 0);
  $("#start-panel").hidden = total > 0 || rangeUnavailable;
  $("#topics").hidden = total > 0 || rangeUnavailable;
  $("#query-workspace").hidden = total === 0 && !rangeUnavailable;
  if (focusStart) $("#search-title").focus({ preventScroll: true });
  $("#browse-content").hidden = !catalog.manifest;
  filtersUI.updateFiltersVisibility();
  for (const cell of $$(".matrix-cell[data-key]")) {
    const isLoaded = catalog.loaded.has(cell.dataset.key);
    const isSelected = !!catalog.scope?.has(cell.dataset.key);
    cell.classList.toggle("is-loaded", isLoaded);
    cell.classList.toggle("is-selected", isSelected);
    cell.setAttribute("aria-label", cell.dataset.label + (isSelected ? "，当前范围" : "") + (isLoaded ? "，已加载" : "，加载并查看"));
  }
  filtersUI.syncFacetGroups();
}
function renderBrowse() {
  const matrix = new Map(catalog.entries.map((entry) => [`${entry.venue}/${entry.year}`, entry]));
  const max = catalog.entries.reduce((highest, entry) => Math.max(highest, entry.count), 1);
  $("#matrix").innerHTML = `<table class="matrix-table"><thead><tr><th scope="col">会议</th>${catalog.years.map((year) => `<th scope="col">${year}</th>`).join("")}<th scope="col" class="matrix-total">总计</th></tr></thead><tbody>${catalog.venues.map((venue) => {
    let total = 0;
    const cells = catalog.years.map((year) => {
      const entry = matrix.get(`${venue}/${year}`);
      if (!entry) return '<td><span aria-label="该届无收录">—</span></td>';
      total += entry.count;
      const label = `${catalog.shardLabel(entry)}，${fmt(entry.count)} 篇`;
      const band = Math.min(4, Math.max(1, Math.ceil(entry.count / max * 4)));
      return `<td><button class="matrix-cell heat-${band}" type="button" data-key="${entry.key}" data-label="${esc(label)}" aria-label="${esc(label)}，加载并查看">${fmt(entry.count)}${icon("check", true)}</button></td>`;
    }).join("");
    return `<tr><th scope="row">${esc(venue)}</th>${cells}<td class="matrix-total">${fmt(total)}</td></tr>`;
  }).join("")}</tbody></table>`;
  const abstractCount = catalog.manifest.totals.coverage?.abstract;
  $("#browse-coverage").textContent = Number.isSafeInteger(abstractCount)
    ? `${fmt(abstractCount)} / ${fmt(catalog.manifest.totals.papers)} 篇含摘要 · ${fmt(catalog.manifest.totals.papers - abstractCount)} 篇未提供摘要。目录更新于 ${catalog.manifest.updated || "未知日期"}。`
    : "";
}
$("#matrix").onclick = (event) => {
  const key = event.target.closest("button[data-key]")?.dataset.key;
  if (key) catalog.activateRange(catalog.byKey.get(key), false, true);
};

  return Object.freeze({
    renderLoadState,
    renderLoadedEntries,
    classifyEditionSource,
    editionSourceLabel,
    updateScope,
    renderBrowse,
  });
}

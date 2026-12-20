import { queryExclusions, queryExpansions, queryHasNoSearchTerms } from "../corpus.js";
import { cleanLatex, escapeHTML as esc, indexFreshnessText } from "../paper-format.js";
import { displayCategoryValue } from "./paper-sources.js";
import { $, $$, announce, enableLocalScroll, fmt, icon, makeButton, narrow, scrollToView } from "./ui.js";

export const state = { q: "", venue: "", year: "", track: [], topic: [], presentation: [], author: "", unread: false, noted: false, sort: "relevance", page: 1, per: 20 };
export const sortOptions = Object.freeze(["relevance", "year-desc", "year-asc", "title"]);

export function createSearch({
  catalog, corpus, filters, filterKeys, multiFilterKeys, sortOptions, queryField,
  getView, setView, getPreview, setPreview, stateUrl, syncUrl, takeFilters,
  syncFilterControls, updateFilter, toggleFacetValue, clearFilters, store, renderCard, isCorpusInstanceFailed,
  closeResultsMenu, renderLoadState, updateCatalogView, applyFacetCounts, openPaper, getSummaryTranslations, getNotedIds, getLibrary,
  onSearchApplied,
}) {
  const { keys, readArray, updateArray, updateArraySync } = store;
  let pendingRecent = "";
  function queryState() { return { q: state.q, ...takeFilters(), sort: state.sort }; }
  // Read ids attach only at the corpus boundary, frozen per search:
  // reading a paper afterwards must not change that search's results,
  // reader neighbours, or export count.
  function corpusFilters(filters, readIds = loadReadIds(), notedIds = null) {
    const attached = { ...filters };
    if (filters.unread) attached.readIds = [...readIds];
    // Only the noted-only filter needs note state, and only the ids:
    // note text never enters ordinary search matching or ranking.
    if (filters.noted) attached.notedIds = notedIds ?? getNotedIds?.() ?? [];
    return attached;
  }
  let notesStale = false;
  document.addEventListener("acp:notes-changed", () => { notesStale = true; });
let searchVersion = 0, keyboardIndex = -1;
// Down pressed in the field while the first results are still loading:
// the intent to enter them, honoured when they render if focus is
// still in the field. Cleared by typing, leaving the field, or the
// render it was waiting for (including an empty one).
let enterResultsWhenReady = false;
let lastPage = { page: 1, total: 0, papers: [], q: "" };
let successfulSearch = null;
let shownSearch = null;
let lastRendered = "";
let pendingPage, requestingPage = false;
function queueSearch(capture) {
  return new Promise((resolve, reject) => {
    pendingPage?.resolve(null);
    pendingPage = { capture, resolve, reject };
    runLatestSearch();
  });
}
async function runLatestSearch() {
  if (requestingPage) return;
  requestingPage = true;
  while (pendingPage) {
    const { capture, resolve, reject } = pendingPage;
    pendingPage = null;
    try { resolve(await corpus("search", { ...capture, filters: corpusFilters(capture.filters, capture.readIds, capture.notedIds) })); }
    catch (error) { reject(error); }
  }
  requestingPage = false;
}
function renderFilterTokens() {
  const root = $("#active-chips");
  const queryChip = queryField.value === state.q ? "" : state.q;
  // One chip per selected value; removing it removes only that value.
  const conditions = [
    ...(queryChip ? [["q", queryChip, "关键词"]] : []),
    ...filterKeys.flatMap((key) => [state[key]].flat().filter(Boolean)
      .map((value) => [key, value, filters[key]])),
    ...(state.unread ? [["unread", "只看未读", "筛选"]] : []),
    ...(state.noted ? [["noted", "只看有笔记", "筛选"]] : []),
  ];
  $("#filter-count").textContent = conditions.filter(([key]) => key !== "q").length;
  $("#filter-count").hidden = !Number($("#filter-count").textContent);
  root.hidden = !conditions.length;
  root.innerHTML = conditions.map(([key, value, label]) => `<button class="filter-token" type="button" data-remove-filter="${key}" data-remove-value="${esc(value)}" aria-label="移除${label}：${esc(displayCategoryValue(value))}"><span>${label} · ${esc(displayCategoryValue(value))}</span>${icon("close", true)}</button>`).join("");
}
$("#active-chips").onclick = (event) => {
  const button = event.target.closest("[data-remove-filter]");
  if (!button) return;
  const key = button.dataset.removeFilter;
  const index = [...$("#active-chips").querySelectorAll("button")].indexOf(button);
  if (key === "q") {
    selectQuery("");
    submitQuery("");
  } else if (key === "unread" || key === "noted") {
    updateFilter(key, false);
  } else {
    toggleFacetValue(key, button.dataset.removeValue);
  }
  const chips = $("#active-chips").querySelectorAll("button");
  (chips[Math.min(index, chips.length - 1)] || queryField).focus({ preventScroll: true });
};
function clearSearchSnapshot(message) {
  successfulSearch = null;
  applyFacetCounts(null);
  failedSearchCapture = null;
  staleSearch = null;
  lastPage = { page: 1, total: 0, papers: [], q: state.q };
  lastRendered = "";
  $("#results").replaceChildren();
  $("#results").removeAttribute("aria-busy");
  $("#result-count").textContent = message;
  $("#result-count").removeAttribute("aria-label");
  $("#result-stale").hidden = true;
  $("#result-freshness").hidden = true;
  $("#result-expansion").hidden = true;
  $("#retry-search").hidden = true;
  $("#search-skeleton").hidden = true;
  $("#pager-top").hidden = $("#pager-bottom").hidden = true;
  $("#export-results-btn").disabled = true;
}
// Each phase of a search request owns one helper, so requestSearch itself
// only sequences them: guards -> capture -> pending -> result/failure -> finish.
function passesSearchGuards() {
  if (queryHasNoSearchTerms(state.q)) {
    clearSearchSnapshot("请输入可检索的文字或数字。");
    if (!catalog.scopedCount()) $("#start-description").textContent = "请输入可检索的文字或数字。";
    return false;
  }
  const invalidFilter = catalog.manifest ? catalog.unavailableRangeFilter() : null;
  if (invalidFilter) {
    clearSearchSnapshot(`${invalidFilter.label} 未收录于当前目录。请在检索范围中选择可用会议年份。`);
    return false;
  }
  if (!catalog.scopedCount()) {
    renderLoadState();
    successfulSearch = null;
    applyFacetCounts(null);
    lastPage = { page: 1, total: 0, papers: [], q: state.q };
    lastRendered = "";
    staleSearch = null;
    $("#result-stale").hidden = true;
    $("#result-freshness").hidden = true;
    $("#result-expansion").hidden = true;
    $("#results").replaceChildren();
    $("#results").removeAttribute("aria-busy");
    $("#export-results-btn").disabled = true;
    $("#search-skeleton").hidden = true;
    $("#result-count").removeAttribute("aria-label");
    const missing = catalog.unavailableScopeKeys();
    if (missing.length) {
      $("#result-count").textContent = `${missing.map(catalog.rangeKeyLabel).join("、")} 未收录于当前目录。请在检索范围中选择可用会议年份。`;
    }
    return false;
  }
  return true;
}
function prepareSearchCapture() {
  const scopeKeys = catalog.searchScopeKeys();
  const filters = queryState();
  const keys = scopeKeys.filter((key) => catalog.loaded.has(key));
  // Re-running the same search keeps its starting read set, so papers
  // read during triage stay in place instead of vanishing; changing
  // query, filters or range starts a fresh unread set.
  const priorSearch = successfulSearch || staleSearch;
  const sameSearch = priorSearch && JSON.stringify([filters, keys]) === JSON.stringify([priorSearch.filters, priorSearch.keys]);
  const readIds = state.unread ? [...(sameSearch ? priorSearch.readIds || [] : loadReadIds())] : [];
  const notedIds = state.noted
    ? (sameSearch && !notesStale ? priorSearch.notedIds || [] : getNotedIds?.() || [])
    : null;
  notesStale = false;
  const capture = { filters, readIds, notedIds, keys, scopeKeys, page: state.page, per: state.per };
  const changed = !successfulSearch || JSON.stringify([capture.filters, capture.keys, capture.scopeKeys, capture.page, capture.per]) !== JSON.stringify([successfulSearch.filters, successfulSearch.keys, successfulSearch.scopeKeys, successfulSearch.page, successfulSearch.per]);
  if (changed) {
    const prior = staleSearch || successfulSearch;
    const sameView = prior && JSON.stringify([capture.filters, capture.page, capture.per]) === JSON.stringify([prior.filters, prior.page, prior.per]);
    const expandedRange = sameView && prior.keys.length < capture.keys.length && prior.keys.every((key) => capture.keys.includes(key));
    if (expandedRange) staleSearch = { filters: prior.filters, readIds: prior.readIds || [], notedIds: prior.notedIds || null, keys: prior.keys, scopeKeys: prior.scopeKeys, page: prior.page, per: prior.per };
    else staleSearch = null;
    successfulSearch = null;
    if (staleSearch) {
      $("#result-count").textContent = "正在扩大检索范围…";
      $("#result-count").removeAttribute("aria-label");
      $("#result-stale").textContent = `仍显示 ${staleSearch.keys.map((key) => catalog.shardLabel(catalog.byKey.get(key))).join("、")} 的 ${fmt(lastPage.total)} 篇结果；其余届次正在加载。`;
      $("#result-stale").hidden = false;
      $$("#pager-top button, #pager-bottom button").forEach((button) => { button.disabled = true; });
    } else {
      lastPage = { page: 1, total: 0, papers: [], q: capture.filters.q };
      lastRendered = "";
    $("#results").replaceChildren();
      $("#pager-top").hidden = $("#pager-bottom").hidden = true;
      $("#result-count").textContent = "正在检索…";
      $("#result-count").removeAttribute("aria-label");
      $("#result-stale").hidden = true;
      $("#result-expansion").hidden = true;
    }
  }
  return capture;
}
function showSearchPending(version) {
  // The freshness line is index metadata, known as soon as the manifest
  // loads — render it when the search starts, not when it succeeds.
  // Otherwise it appears with the results and wraps .result-controls onto
  // a second line, shifting the skeleton rows down by one control row.
  renderFreshness();
  $("#retry-search").hidden = true;
  $("#results").setAttribute("aria-busy", "true");
  $("#export-results-btn").disabled = true;
  return setTimeout(() => {
    if (version !== searchVersion) return;
    $("#search-skeleton").hidden = !!lastPage.papers.length || !!$("#results").childElementCount;
  }, 220);
}
function renderFreshness() {
  const element = $("#result-freshness");
  element.textContent = indexFreshnessText(catalog.manifest?.updated);
  element.hidden = !element.textContent;
}
function applySearchResult(result, capture, version, previousResult, preserveFocus) {
  if (!result || version !== searchVersion) return false;
  if (!catalog.batch && result.page !== state.page) {
    state.page = result.page;
    syncUrl("replace");
  }
  lastPage = { ...result, q: capture.filters.q };
  successfulSearch = { ...capture, page: result.page };
  // The search actually on screen, for continuity recording: typing
  // previews and facet refinements change what is shown without an
  // Enter submit, so recent searches must be able to record this
  // snapshot when the researcher leaves or uses it (recordShownSearch).
  shownSearch = capture.filters.q.trim() && !queryHasNoSearchTerms(capture.filters.q)
    ? snapshot() : null;
  applyFacetCounts(result.facets);
  failedSearchCapture = null;
  staleSearch = null;
  $("#result-stale").hidden = true;
  $("#result-count").textContent = "";
  $("#result-count").removeAttribute("aria-label");
  updateCatalogView();
  renderResults(capture.per);
  renderFreshness();
  syncSavedRailCurrent();
  // The reader beside the stream anchors its sequence to the search it
  // opened under; a completed new search is the moment that anchor
  // moves, so its position and neighbours never describe a result set
  // the list no longer shows.
  onSearchApplied?.(successfulSearch);
  if (preserveFocus && previousResult && !previousResult.isConnected &&
      (document.activeElement === document.body || document.activeElement === $("#main")) && getView() === "search") {
    const row = $$("#results .card").find((card) => card.dataset.id === previousResult.dataset.id);
    (row?.querySelector("[data-detail]") || $("#search-title")).focus({ preventScroll: true });
  }
  return true;
}
function showSearchFailure(error, capture, version) {
  if (version !== searchVersion) return;
  // Keep the reason, not just the fact that the search failed: the user
  // needs to know whether the network dropped, a shard is gone, or the
  // search process died — and the retry path needs it to pick recovery.
  const reason = error?.message || "未知错误";
  failedSearchCapture = { ...capture, error: reason };
  successfulSearch = null;
  if (staleSearch) {
    $("#result-count").textContent = `扩大范围检索失败：${reason}。`;
    $("#result-count").removeAttribute("aria-label");
    $("#result-stale").textContent += " 仍可阅读当前结果。";
  } else {
    lastPage = { page: 1, total: 0, papers: [], q: capture.filters.q };
    lastRendered = "";
    $("#results").replaceChildren();
    $("#pager-top").hidden = $("#pager-bottom").hidden = true;
    $("#result-count").textContent = `检索失败：${reason}。`;
    $("#result-count").removeAttribute("aria-label");
    $("#result-freshness").hidden = true;
    $("#result-expansion").hidden = true;
  }
  $("#retry-search").hidden = false;
  $("#retry-search").textContent = isCorpusInstanceFailed() ? "重新加载并恢复检索" : "重试检索";
  announce(`检索失败：${reason}。`, "error");
}
function finishSearchRequest(version, waiting) {
  clearTimeout(waiting);
  if (version === searchVersion) {
    $("#results").removeAttribute("aria-busy");
    $("#search-skeleton").hidden = true;
    $("#export-results-btn").disabled = !successfulSearch || !catalog.searchScopeComplete(successfulSearch) || staleSearch !== null || !lastPage.total;
  }
}
async function requestSearch({ reset = true, url = null, hash, preserveFocus = true } = {}) {
  const version = ++searchVersion;
  const previousResult = document.activeElement?.closest("#results .card");
  if (reset) state.page = 1;
  if (url === "push") setPreview(false);
  if (url) syncUrl(url, hash);
  renderFilterTokens();
  // The continue surface describes the applied state, so it updates
  // when a search is applied — not when its results land, which can
  // be a shard load later and would leave saved/recent groups sitting
  // above a filtered result stream meanwhile.
  renderContinue();
  // The rail's current mark follows the submitted search, not the last
  // completed one: changing the query clears it at once instead of
  // leaving the old saved search marked while the new search runs.
  syncSavedRailCurrent();
  if (!passesSearchGuards()) return;
  const capture = prepareSearchCapture();
  const waiting = showSearchPending(version);
  try {
    const result = await queueSearch(capture);
    if (!applySearchResult(result, capture, version, previousResult, preserveFocus)) return;
  } catch (error) {
    showSearchFailure(error, capture, version);
  } finally {
    finishSearchRequest(version, waiting);
  }
}
// Continuous reading crosses page boundaries inside the reader (its
// sequence is the whole result set), so the stream must cross with it:
// when the paper being read sits on another page, move the list there
// instead of leaving the current mark, the return anchor and the pager
// behind on the page the researcher started from. Replace, not push —
// the reader chain already owns Back. Manual paging never calls this,
// so browsing the stream beside the pane stays where it was put.
let followPage = null;
function followReaderPosition(position) {
  if (getView() !== "search" || !successfulSearch || position < 0) return null;
  const page = Math.floor(position / state.per) + 1;
  if (page === lastPage.page || page === followPage) return null;
  followPage = page;
  state.page = page;
  return requestSearch({ reset: false, url: "replace", preserveFocus: false })
    .finally(() => { if (followPage === page) followPage = null; });
}
let staleSearch = null, failedSearchCapture = null;
$("#retry-search").onclick = () => {
  if (isCorpusInstanceFailed() && failedSearchCapture) {
    const url = stateUrl("search", new Set(failedSearchCapture.scopeKeys), "");
    history.replaceState(null, "", url);
    announce("检索进程已退出，正在重新加载并恢复此范围。", "error");
    location.reload();
    return;
  }
  requestSearch({ reset: false });
};
$("#search-all-loaded").onclick = () => {
  // Matches the label updateScope gave the button: editions still
  // unloaded means widen by loading the whole library; everything
  // already here means widen by clearing the scope.
  if (catalog.manifest && catalog.loaded.size < catalog.entries.length) {
    catalog.loadAll();
    requestSearch({ reset: false });
    return;
  }
  catalog.setScope(null);
  updateCatalogView();
  requestSearch({ url: "push" });
};
function renderResults(per) {
  const { total, page, q, papers } = lastPage;
  const resultCount = $("#result-count");
  resultCount.textContent = catalog.resultCountText(total, page, per);
  // Synonym expansion changes what the count means, so it is stated next
  // to it, with the exact-only escape hatch (a quoted query).
  const expansions = queryExpansions(q);
  const exclusions = queryExclusions(q);
  const expansionNote = $("#result-expansion");
  const fields = [...q.matchAll(/\b(title|author|abstract|topic):/g)].map((m) => ({ title: "标题", author: "作者", abstract: "摘要", topic: "研究方向" })[m[1]]);
  const notes = [
    expansions.length && `含同义扩展 ${expansions.map(({ acronym, phrase }) => `${acronym} ↔ ${phrase}`).join("、")}；加引号只搜原文`,
    exclusions.length && `已排除 ${exclusions.join("、")}`,
    fields.length && `字段限定：${[...new Set(fields)].join("、")}`,
    /\bOR\b/.test(q) && "OR 两侧任一组命中即可，组内须全部命中",
    q.includes('"') && "引号内按完整短语匹配",
    /\w\*/.test(q) && "星号匹配以该词开头的词项",
  ].filter(Boolean);
  expansionNote.hidden = !notes.length;
  expansionNote.textContent = notes.join("；");
  if (narrow.matches && total) {
    const start = (page - 1) * per + 1;
    resultCount.setAttribute("aria-label", `${resultCount.textContent}；当前页显示 ${fmt(start)}–${fmt(Math.min(start + per - 1, total))} 篇`);
  } else resultCount.removeAttribute("aria-label");
  const signature = JSON.stringify([page, per, total, q, papers.map((paper) => paper.id)]);
  renderPager($("#pager-top"), per);
  renderPager($("#pager-bottom"), per);
  if (signature === lastRendered && total) return;
  lastRendered = signature;
  keyboardIndex = -1;
  if (total) {
    $("#results").replaceChildren(...papers.map((paper) => renderCard(paper, q)));
    enableLocalScroll($("#results"));
    if (enterResultsWhenReady && getView() === "search" &&
        document.activeElement === queryField && $("#search-dropdown").hidden) {
      const first = $("#results .paper-title a");
      if (first) {
        keyboardIndex = 0;
        first.focus({ preventScroll: true });
        first.scrollIntoView({ block: "nearest", behavior: "auto" });
      }
    }
  }
  else renderEmptyResults();
  // An empty render mid-load is not the render Down was waiting for:
  // keep the intent until results land or the load ends.
  if (total || !catalog.batch) enterResultsWhenReady = false;
  document.dispatchEvent(new CustomEvent("acp:results-rendered"));
}
function renderPager(element, per) {
  const page = lastPage.page;
  const pages = Math.ceil(lastPage.total / per);
  element.hidden = pages < 2;
  if (element.hidden) { element.replaceChildren(); return; }
  function switchPage(value) {
    state.page = value;
    setPreview(false);
    requestSearch({ reset: false, url: "push", preserveFocus: false }).then(() => {
      if (!successfulSearch || lastPage.page !== value) return;
      const title = $("#results .paper-title a");
      if (title) {
        title.focus({ preventScroll: true });
        title.scrollIntoView({ block: "nearest", behavior: "auto" });
      } else $("#search-title").focus({ preventScroll: true });
    });
  }
  const prev = makeButton("上一页", () => switchPage(page - 1));
  prev.disabled = page <= 1;
  const next = makeButton("下一页", () => switchPage(page + 1));
  next.disabled = page >= pages;
  const numbers = [...new Set([1, ...(pages <= 5 ? Array.from({ length: pages }, (_, i) => i + 1) : [page - 1, page, page + 1]), pages])].filter((n) => n > 0 && n <= pages).sort((a, b) => a - b);
  const middle = [];
  let last = 0;
  for (const number of numbers) {
    if (number - last > 1) {
      const dots = document.createElement("span");
      dots.className = "pager-ellipsis";
      dots.textContent = "…";
      dots.setAttribute("aria-hidden", "true");
      middle.push(dots);
    }
    const button = makeButton(String(number), () => switchPage(number), "btn page-number");
    button.setAttribute("aria-label", `第 ${number} 页`);
    if (number === page) button.setAttribute("aria-current", "page");
    middle.push(button);
    last = number;
  }
  element.replaceChildren(prev, ...middle, next);
}
function renderEmptyResults() {
  const missing = catalog.entries.filter((entry) => {
    if (catalog.loaded.has(entry.key) || (catalog.scope && !catalog.scope.has(entry.key))) return false;
    return (state.venue || state.year) && (!state.venue || entry.venue === state.venue) && (!state.year || entry.year === +state.year);
  });
  const hasFilters = filterKeys.some((key) => [state[key]].flat().filter(Boolean).length) || state.unread || state.noted;
  // Zero unread is not zero matches: say which filter emptied the list
  // and offer its own undo, not just a blanket clear.
  const unreadHint = state.unread ? `<p>「只看未读」已开启，符合条件的论文可能都已读过。</p>` : "";
  const notedHint = state.noted ? `<p>「只看有笔记」已开启，只有写过笔记的论文会出现。</p>` : "";
  const recovery = lastPage.recovery, offers = recovery?.offers || [];
  const quoted = (terms) => terms.map((term) => `“${esc(term)}”`).join("、");
  const offerLabel = ({ kind, query, count, dead }) =>
    (kind === "corrected" ? `搜索“${esc(query)}”`
      : kind === "unquoted" ? `不加引号搜索“${esc(query)}”`
      : kind === "drop" ? `去掉${quoted(dead)}后搜索` : "去掉排除词后搜索")
    + `（${fmt(count)} 篇）`;
  const corrected = offers.find((offer) => offer.kind === "corrected");
  const recoveryHint = corrected
    ? `<p>${corrected.corrections.map(([from, to]) => `“${esc(from)}”没有匹配，你是不是要找“${esc(to)}”？`).join("")}</p>`
    : recovery?.filtered ? `<p>检索词本身没有问题：去掉当前筛选后有 ${fmt(recovery.filtered)} 篇。</p>`
    : recovery?.dead?.length ? `<p>${quoted(recovery.dead)}在已加载范围内没有匹配。</p>` : "";
  const offerButtons = offers.map((offer, index) =>
    `<button class="btn${index ? "" : " primary"}" type="button" data-empty-recovery="${index}">${offerLabel(offer)}</button>`).join("");
  $("#results").innerHTML = `<div class="empty-state"><span class="feature-icon">${icon("search")}</span><h2>未找到匹配的论文</h2><p>${lastPage.q ? `“${esc(lastPage.q)}”在已加载范围内没有符合当前条件的结果。` : "已加载范围内没有符合当前条件的结果。"}</p>${recoveryHint}${unreadHint}${notedHint}<div class="row">${offerButtons}<button class="btn" type="button" data-empty-scope>${missing.length ? `加载符合条件的 ${missing.length} 个会议年份` : "调整检索范围"}</button>${hasFilters ? '<button class="btn" type="button" data-empty-clear>清除筛选</button>' : ''}${state.unread ? '<button class="btn" type="button" data-empty-unread>关闭只看未读</button>' : ''}${state.noted ? '<button class="btn" type="button" data-empty-noted>关闭只看有笔记</button>' : ''}</div></div>`;
  $$("[data-empty-recovery]").forEach((button) => {
    button.onclick = () => submitQuery(offers[button.dataset.emptyRecovery].query);
  });
  $("[data-empty-scope]").onclick = () => {
    if (!missing.length) { catalog.rangePrompt(); return; }
    catalog.startBatch(missing.map((entry) => entry.key), "加载符合筛选的范围");
    catalog.rangePrompt();
  };
  if (hasFilters) $("[data-empty-clear]").onclick = clearFilters;
  if (state.unread) $("[data-empty-unread]").onclick = () => updateFilter("unread", false);
  if (state.noted) $("[data-empty-noted]").onclick = () => updateFilter("noted", false);
}
$("#f-sort").onchange = (event) => { state.sort = event.target.value; requestSearch({ url: "push" }); };
$("#f-per").onchange = (event) => { state.per = Number(event.target.value); requestSearch({ url: "push" }); };

let queryTimer, composing = false;
const dropdown = $("#search-dropdown");
let historyOrigin;
function selectQuery(query) {
  queryField.value = query;
  $("#search-clear").hidden = !query;
}
function closeHistory(restoreFocus = false) {
  dropdown.hidden = true;
  $("#search-history").setAttribute("aria-expanded", "false");
  if (restoreFocus && historyOrigin === queryField) focusQueryField();
  else if (restoreFocus) historyOrigin?.focus({ preventScroll: true });
}
// Focusing the empty field opens history — for a researcher arriving
// there. Programmatic refocus after an explicit action (restoring a
// saved/recent search, clearing the query, Esc out of the dropdown)
// must not reopen it over the results that action just produced:
// Esc from a dropdown row used to need a second Esc, and restoring a
// filter-only saved search covered its own results with the list it
// was chosen from. The suppression is consumed by that one focus
// event and dropped on blur, so the next genuine focus still opens.
let suppressHistoryFocus = false;
function focusQueryField() {
  if (document.activeElement !== queryField) suppressHistoryFocus = true;
  queryField.focus({ preventScroll: true });
}
function cleanSnapshot(source) {
  const clean = { q: typeof source?.q === "string" ? source.q : "" };
  for (const key of filterKeys) {
    // Pre-multi-select snapshots hold one string: the one-element
    // selection it always meant (the researcher's own collection).
    clean[key] = multiFilterKeys.includes(key)
      ? [...new Set([source?.[key]].flat().filter((value) => typeof value === "string" && value))]
      : typeof source?.[key] === "string" ? source[key] : "";
  }
  clean.unread = source?.unread === true;
  clean.noted = source?.noted === true;
  clean.sort = sortOptions.includes(source?.sort) ? source.sort : "relevance";
  clean.per = source?.per === 50 ? 50 : 20;
  clean.scope = Array.isArray(source?.scope) ? source.scope.filter((key) => typeof key === "string" && /^[a-z0-9]+\/\d{4}$/.test(key)) : [];
  return clean;
}
// Continuity collections (saved / recent / viewed / read) are
// whole-value arrays shared by every tab; mutations go through
// updateArray (locked, re-reading committed value) so concurrent adds
// merge, and deletes name entries by identity, not stale row index.
const acceptRecent = (entry) => entry && typeof entry === "object";
const acceptSaved = (entry) => entry?.state && typeof entry.state === "object";
const cleanSaved = ({ name, state: saved }) => ({ name, state: cleanSnapshot(saved) });
const recentSearches = () => readArray(keys.recent, acceptRecent).map(cleanSnapshot);
const savedSearches = () => readArray(keys.saved, acceptSaved).map(cleanSaved);
// Recently viewed: a paper opened and closed needs a way back besides
// its title. Recorded when the reader renders it, newest first; stored
// title/venue/year render before shards load, and opening uses the
// reader's deep-link path, so unloaded editions offer their load action.
const VIEWED_LIMIT = 12;
const acceptViewed = (entry) => entry && typeof entry.id === "string" && entry.id && typeof entry.title === "string";
const cleanViewed = ({ id, title, venue, year }) => ({ id, title, venue: typeof venue === "string" ? venue : "", year: Number.isFinite(year) ? year : "" });
const viewedPapers = () => readArray(keys.viewed, acceptViewed).map(cleanViewed);
function recordViewed(paper) {
  if (!paper?.id || typeof paper.title !== "string") return;
  recordShownSearch();
  markRead(paper.id);
  const entry = { id: paper.id, title: paper.title, venue: paper.venue || "", year: paper.year ?? "" };
  updateArray(keys.viewed, acceptViewed, (stored) => {
    const current = stored.map(cleanViewed);
    if (JSON.stringify(current[0]) === JSON.stringify(entry)) return null;
    return [entry, ...current.filter((item) => item.id !== entry.id)].slice(0, VIEWED_LIMIT);
  }).then(() => renderContinue());
}
// Read state is a scanning aid (far more ids than the 12-entry viewed
// list, least recent evicted first). Papers viewed before this key
// existed count as read via the viewed list; clearing that list does
// not unread them, but settings clear-all removes both.
const READ_LIMIT = 1000;
const acceptRead = (entry) => typeof entry === "string" && entry;
let readIds = null;
function loadReadIds() {
  if (readIds) return readIds;
  readIds = readArray(keys.read, acceptRead);
  for (const item of viewedPapers()) if (!readIds.includes(item.id)) readIds.push(item.id);
  return readIds;
}
const isRead = (id) => loadReadIds().includes(id);
function markRead(id) {
  // Optimistic in this tab (the card paints immediately); the locked
  // write merges against the last committed value, so a paper read in
  // another tab since this tab loaded is not dropped. The completion
  // union keeps any mark made here while the lock was held.
  const current = loadReadIds();
  if (current[0] !== id) readIds = [id, ...current.filter((item) => item !== id)].slice(0, READ_LIMIT);
  updateArray(keys.read, acceptRead, (stored) =>
    stored[0] === id ? null : [id, ...stored.filter((item) => item !== id)].slice(0, READ_LIMIT)
  ).then(({ value }) => {
    const merged = [...value];
    for (const item of readIds || []) if (!merged.includes(item)) merged.push(item);
    readIds = merged.slice(0, READ_LIMIT);
  });
}
function clearRead() {
  readIds = [];
  return updateArray(keys.read, acceptRead, () => []).then(({ written }) => written);
}
function snapshot() {
  // The record is of the search as shown: with a successful (or stale)
  // search, the recorded scope is the range actually searched, not
  // editions still loading, so a saved/shared search reproduces the
  // screen instead of adopting a bigger range on restore. Editions the
  // scope names as a problem stay recorded, so the recipient sees and
  // can act on that state. Only an unsearched query records full scope.
  const shown = successfulSearch || staleSearch;
  const intended = catalog.searchScopeKeys();
  if (!shown || JSON.stringify(shown.filters) !== JSON.stringify(queryState())) {
    return cleanSnapshot({ ...state, scope: intended });
  }
  const searched = new Set(shown.keys);
  const scope = intended.filter((key) => searched.has(key) || !catalog.byKey.has(key) || catalog.failedLoads.has(key));
  for (const key of shown.keys) if (!scope.includes(key)) scope.push(key);
  return cleanSnapshot({ ...state, scope });
}
function addRecent(entry = snapshot(), sync = false) {
  const write = sync ? updateArraySync : updateArray;
  const result = write(keys.recent, acceptRecent, (stored) => {
    const distinct = stored.map(cleanSnapshot).filter((item) => {
      if (!item.scope.length) return JSON.stringify(item) !== JSON.stringify({ ...entry, scope: [] });
      return JSON.stringify(item) !== JSON.stringify(entry);
    });
    return [entry, ...distinct].slice(0, 7);
  });
  if (sync) renderContinue();
  else result.then(() => renderContinue());
}
// A shown search enters recent searches when the researcher leaves or
// uses it — switching view, opening a paper, restoring another search,
// submitting a different query, hiding or unloading the page. Recording
// only on Enter lost every typed-preview search (results shown, URL
// updated, never submitted) and every refinement made after submitting,
// so restoring from recent reproduced neither. A search already saved
// is not duplicated into recent; its continuity home is the saved list.
function recordShownSearch(sync = false) {
  if (!shownSearch) return;
  const entry = shownSearch;
  if (savedSearches().some((item) => JSON.stringify(item.state) === JSON.stringify(entry))) return;
  addRecent(entry, sync);
}
document.addEventListener("acp:view-changed", (event) => {
  if (event.detail?.view !== "search") recordShownSearch();
});
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") recordShownSearch(true);
});
window.addEventListener("pagehide", () => recordShownSearch(true));
// Saving the current search is a collection mutation like the rest:
// the duplicate check runs against the last committed value inside
// the lock, so a save in another tab is neither duplicated nor lost.
async function saveCurrentSearch() {
  const entry = snapshot();
  let duplicate = false;
  const { written } = await updateArray(keys.saved, acceptSaved, (stored) => {
    const saved = stored.map(cleanSaved);
    duplicate = saved.some((item) => JSON.stringify(item.state) === JSON.stringify(entry));
    return duplicate ? null : [{ name: describeSearch(entry), state: entry }, ...saved];
  });
  if (!duplicate && written) renderSavedRail();
  return { duplicate, written };
}
// Settings clear-all: each collection clears under its own lock, so
// entries another tab adds after survive and none resurrect.
async function clearRecentAndViewed() {
  const [recent, viewed, read] = await Promise.all([
    updateArray(keys.recent, acceptRecent, () => []),
    updateArray(keys.viewed, acceptViewed, () => []),
    clearRead(),
  ]);
  renderContinue();
  return recent.written && viewed.written && read;
}
// One description, two lengths: the short form (query and filters) is
// what the narrow rail shows; the full form adds scope, sort and page
// size. The rail falls back to the full form only when short forms
// collide, so two collections differing only by scope stay tellable
// apart without lengthening every row.
function describeSearchParts(item) {
  const range = item.scope.length ? [...new Set(item.scope.map((key) => {
    const entry = catalog.byKey.get(key);
    if (entry) return catalog.shardLabel(entry);
    const [slug, year] = key.split("/");
    return `${catalog.entries.find((candidate) => candidate.key.startsWith(slug + "/"))?.venue || slug.toUpperCase()} ${year}`;
  }))] : [];
  const sort = { "year-desc": "最新优先", "year-asc": "最旧优先", title: "标题 A–Z" }[item.sort];
  const short = [
    item.q ? `“${item.q}”` : "",
    ...filterKeys.map((key) => [item[key]].flat().filter(Boolean)
      .map((value) => displayCategoryValue(value)).join("、")),
    item.unread ? "只看未读" : "",
    item.noted ? "只看有笔记" : "",
  ].filter(Boolean);
  const extra = [
    range.length ? (range.length <= 3 ? range.join("、") : `${range.length} 个会议年份`) : "全部已载入",
    sort,
    item.per === 50 ? "每页 50 篇" : "",
  ].filter(Boolean);
  return { short, extra };
}
function describeSearch(item) {
  const { short, extra } = describeSearchParts(item);
  return [...short, ...extra].join(" · ");
}
function applySnapshot(item) {
  recordShownSearch();
  clearTimeout(queryTimer);
  setPreview(false);
  pendingRecent = "";
  const { scope, ...options } = cleanSnapshot(item);
  Object.assign(state, options);
  catalog.setScope(scope.length ? new Set(scope) : null);
  selectQuery(state.q);
  closeHistory();
  setView("search");
  syncFilterControls();
  updateCatalogView();
  requestSearch({ url: "push" });
  if (catalog.scope || state.venue) catalog.startBatch(catalog.urlRange(), "恢复搜索范围");
  else if (state.q && !catalog.scopedCount()) catalog.rangePrompt();
  if (!$("#scope-dialog").open) focusQueryField();
}
// Saved searches are the researcher's standing collections (a topic
// tracked across conferences and months), so they belong in the rail
// next to the workspace navigation — one click from anywhere — not
// only inside the history dropdown. The dropdown keeps all three
// groups for narrow screens, where the rail collapses to a top bar
// and this section is hidden. The section exists only when something
// is saved; an empty rail section would be noise.
// Deleting a standing collection is one hover-revealed click next to
// the restore target, so it must be undoable rather than confirmed:
// the toast restores the entry at its original position. Both delete
// paths (rail and history dropdown) go through here. The entry is
// named by its snapshot identity, not its row index: another tab may
// have added or removed collections since this row rendered, and an
// index would then delete a different collection than the one shown.
async function deleteSavedSearch(removed, index, after) {
  const identity = JSON.stringify(removed.state);
  let found = false;
  await updateArray(keys.saved, acceptSaved, (stored) => {
    const items = stored.map(cleanSaved);
    const at = items.findIndex((item) => JSON.stringify(item.state) === identity);
    found = at >= 0;
    if (!found) return null;
    items.splice(at, 1);
    return items;
  });
  renderSavedRail();
  after?.();
  if (!found) return;
  announce(`已删除已保存的搜索 ${removed.name || describeSearch(removed.state)}`, "", {
    label: "撤销",
    run: async () => {
      await updateArray(keys.saved, acceptSaved, (stored) => {
        const current = stored.map(cleanSaved);
        if (current.some((item) => JSON.stringify(item.state) === identity)) return null;
        current.splice(Math.min(index, current.length), 0, removed);
        return current;
      });
      renderSavedRail();
      if (!dropdown.hidden) renderHistory();
      // Focus the surface the deletion happened on: the open dropdown
      // keeps the researcher in it (saved rows come first, so the saved
      // index is the row index), a visible rail row otherwise — never
      // a rail row hidden by the narrow layout, whose focus() silently
      // fails and strands focus wherever the toast left it.
      const railItem = $$(".rail-saved-item")[index];
      const target = !dropdown.hidden
        ? ($$(".history-item", dropdown)[index] || $("#search-history"))
        : railItem?.checkVisibility() ? railItem : queryField;
      target.focus({ preventScroll: true });
    },
  });
}
function renderSavedRail() {
  const saved = savedSearches();
  const section = $("#rail-saved"), list = $("#rail-saved-list");
  section.hidden = !saved.length;
  list.replaceChildren();
  // Visible row labels: the short form, extended only where short
  // forms collide. The extension is the stored full description (the
  // name recorded at save time), so it carries the correct venue
  // labels even when the rail renders before the catalog arrives.
  const labels = saved.map((item) => {
    const described = describeSearch(item.state);
    const { short, extra } = describeSearchParts(item.state);
    return {
      label: item.name || described,
      visible: short.join(" · ") || described,
      extended: item.name || [...short, ...extra].join(" · "),
    };
  });
  const visibleCounts = new Map();
  for (const { visible } of labels) visibleCounts.set(visible, (visibleCounts.get(visible) || 0) + 1);
  for (const [index, item] of saved.entries()) {
    const { label, visible, extended } = labels[index];
    const row = document.createElement("div");
    row.className = "rail-saved-row";
    const restore = makeButton("", () => applySnapshot(item.state), "rail-saved-item");
    restore.innerHTML = icon("search", true);
    const text = document.createElement("span");
    text.textContent = visibleCounts.get(visible) > 1 && extended ? extended : visible;
    restore.append(text);
    restore.title = label;
    restore.setAttribute("aria-label", label);
    restore.dataset.savedIndex = index;
    const remove = makeButton("", () => deleteSavedSearch(item, index, () => {
      const buttons = $$(".rail-saved-item", list);
      (buttons[index] || buttons[index - 1] || queryField).focus({ preventScroll: true });
    }), "icon-btn rail-saved-remove");
    remove.innerHTML = icon("close", true);
    remove.setAttribute("aria-label", `删除已保存的搜索 ${label}`);
    row.append(restore, remove);
    list.append(row);
  }
  syncSavedRailCurrent();
}
let lastCurrentSavedIndex = -1;
function syncSavedRailCurrent() {
  const saved = savedSearches();
  const current = JSON.stringify(snapshot());
  let currentIndex = -1;
  for (const button of $$(".rail-saved-item")) {
    const item = saved[Number(button.dataset.savedIndex)];
    if (item && JSON.stringify(item.state) === current) {
      button.setAttribute("aria-current", "true");
      currentIndex = Number(button.dataset.savedIndex);
    } else button.removeAttribute("aria-current");
  }
  // The list is bounded and scrolls internally; when the current
  // collection changes, bring its row into that scrollport (only the
  // list scrolls, never the page). Re-syncs of the same collection
  // leave a manually scrolled list alone.
  if (currentIndex !== lastCurrentSavedIndex) {
    lastCurrentSavedIndex = currentIndex;
    const list = $("#rail-saved-list");
    const row = $$(".rail-saved-item")[currentIndex];
    if (row && list) {
      const top = row.offsetTop, bottom = top + row.offsetHeight;
      if (top < list.scrollTop) list.scrollTop = top;
      else if (bottom > list.scrollTop + list.clientHeight) list.scrollTop = bottom - list.clientHeight;
    }
  }
}
window.addEventListener("storage", (event) => {
  // Forget before rendering: handler order across modules is not a
  // contract, and rendering from this tab's cached copy would show
  // the collection as it was before the other tab's write.
  if (event.key === null) store.forgetAll();
  else if (!store.isTemporary(event.key)) store.forget(event.key);
  if (event.key === keys.saved) renderSavedRail();
  if ([keys.saved, keys.recent, keys.viewed, keys.list, keys.read].includes(event.key)) renderContinue();
  // Read state is cached in memory; a mark or clear in another tab
  // must invalidate it, or this tab keeps judging papers by stale
  // marks and its next mark writes the stale set back over theirs.
  // Cards repaint from the event; the reading list re-renders its
  // unread counts. An open history dropdown re-renders in place
  // (keeping focus position) instead of showing rows another tab
  // already changed.
  if ([keys.read, keys.viewed].includes(event.key) || event.key === null) {
    readIds = null;
    document.dispatchEvent(new CustomEvent("acp:read-changed"));
  }
  if (!dropdown.hidden && [keys.saved, keys.recent, keys.viewed].includes(event.key)) {
    const focused = $$(".history-item", dropdown).indexOf(document.activeElement);
    renderHistory();
    if (focused >= 0) ($$(".history-item", dropdown)[focused] || $("#search-history")).focus({ preventScroll: true });
  }
});
renderSavedRail();
// The continue surface: a bare return visit (no query, no filters, first
// page) leads with the researcher's own continuity instead of the whole
// loaded edition dumped by relevance. It renders from local records
// alone, so it works before any shard loads; opening a paper or a saved
// search goes through the same paths as the history dropdown and rail.
// Any query or filter hides it — then results are the task. Groups with
// nothing in them do not render; with no continuity at all the section
// stays hidden and first visit is unchanged.
function renderContinue() {
  const section = $("#continue"), groups = $("#continue-groups");
  if (!section || !groups) return;
  const pristine = !state.q && state.page === 1 && !state.unread &&
    !state.noted && filterKeys.every((key) => ![state[key]].flat().filter(Boolean).length);
  if (!pristine) { section.hidden = true; return; }
  const translations = getSummaryTranslations?.() || [];
  // A cached Chinese title labels the paper only while its source
  // title still matches the current one.
  const paperTitle = (id, title) => translations.find((entry) =>
    entry.id === id && entry.sourceTitle === title)?.title ||
    cleanLatex(title);
  const item = (title, meta, activate) => {
    const button = makeButton("", activate, "continue-item");
    const heading = document.createElement("span");
    heading.className = "continue-item-title";
    heading.textContent = title;
    button.append(heading);
    if (meta) {
      const detail = document.createElement("span");
      detail.className = "continue-item-meta";
      detail.textContent = meta;
      button.append(detail);
    }
    button.title = meta ? `${title} · ${meta}` : title;
    return button;
  };
  const group = (heading, items) => {
    if (!items.length) return null;
    const element = document.createElement("section");
    element.className = "continue-group";
    const title = document.createElement("h3");
    title.textContent = heading;
    element.append(title, ...items);
    return element;
  };
  const viewed = viewedPapers().slice(0, 4).map((paper) => item(
    paperTitle(paper.id, paper.title),
    [paper.venue, paper.year].filter(Boolean).join(" · "),
    () => openPaper(paper.id),
  ));
  const unread = (getLibrary?.()?.papers() || []).filter((paper) => !isRead(paper.id));
  const unreadItems = unread.slice(0, 3).map((paper) => item(
    paperTitle(paper.id, paper.title),
    [paper.venue, paper.year].filter(Boolean).join(" · "),
    () => openPaper(paper.id),
  ));
  if (unread.length) unreadItems.push(item("打开阅读清单", `共 ${fmt(getLibrary().size())} 篇 · 未读 ${fmt(unread.length)} 篇`, () => setView("list", { push: true, focus: true })));
  const saved = savedSearches().slice(0, 3).map((entry) => {
    const described = describeSearch(entry.state);
    return item(entry.name || described, entry.name && entry.name !== described ? described : "", () => applySnapshot(entry.state));
  });
  const savedKeys = new Set(savedSearches().map((entry) => JSON.stringify(entry.state)));
  const recent = recentSearches().filter((entry) => !savedKeys.has(JSON.stringify(entry))).slice(0, 3)
    .map((entry) => item(describeSearch(entry), "", () => applySnapshot(entry)));
  const rendered = [
    group("最近查看", viewed),
    group("阅读清单未读", unreadItems),
    group("已保存的搜索", saved),
    group("最近搜索", recent),
  ].filter(Boolean);
  section.hidden = !rendered.length;
  groups.replaceChildren(...rendered);
}
document.addEventListener("acp:reading-list-changed", renderContinue);
for (const event of ["acp:summary-translation-ready", "acp:summary-translations-cleared",
  "acp:summary-translations-synced"]) {
  document.addEventListener(event, renderContinue);
}
renderContinue();
function renderHistory(origin = historyOrigin || queryField) {
  historyOrigin = origin;
  const saved = savedSearches(), recent = recentSearches(), viewed = viewedPapers();
  // Deletes name their entry by identity inside the collection lock:
  // this dropdown may have rendered before another tab changed the
  // collection, and a row index would then remove the wrong entry.
  const groups = [
    [keys.saved, "已保存的搜索", saved, (item) => describeSearch(item.state), (item) => applySnapshot(item.state),
      (item, index, after) => deleteSavedSearch(item, index, after)],
    [keys.recent, "最近搜索", recent, (item) => describeSearch(item), (item) => applySnapshot(item),
      async (item, index, after) => {
        const identity = JSON.stringify(item);
        await updateArray(keys.recent, acceptRecent, (stored) =>
          stored.map(cleanSnapshot).filter((entry) => JSON.stringify(entry) !== identity));
        after();
      }],
    [keys.viewed, "最近查看的论文", viewed,
      (item) => {
        const chinese = (getSummaryTranslations?.() || []).find((entry) =>
          entry.id === item.id &&
          entry.sourceTitle === item.title)?.title;
        return [chinese || cleanLatex(item.title), item.venue && item.year ? `${item.venue} ${item.year}` : item.venue || item.year].filter(Boolean).join(" · ");
      },
      (item) => { closeHistory(); openPaper(item.id); },
      async (item, index, after) => {
        await updateArray(keys.viewed, acceptViewed, (stored) =>
          stored.map(cleanViewed).filter((entry) => entry.id !== item.id));
        after();
      }],
  ];
  dropdown.replaceChildren();
  for (const [key, heading, items, describe, activate, removeEntry] of groups) {
    const group = document.createElement("section");
    const title = document.createElement("h2");
    title.textContent = heading;
    group.append(title);
    if (!items.length) {
      const empty = document.createElement("p");
      empty.textContent = "暂无记录";
      group.append(empty);
    }
    for (const [index, item] of items.entries()) {
      const label = describe(item);
      const row = document.createElement("div");
      row.className = "history-row";
      const restore = makeButton(label, () => activate(item), "history-item");
      restore.title = label;
      const remove = makeButton("", () => {
        const position = $$(".history-item", dropdown).indexOf(restore);
        const refocus = () => ($$(".history-item", dropdown)[position]
          || $$(".history-item", dropdown)[position - 1]
          || $("#search-history")).focus();
        removeEntry(item, index, () => { renderHistory(origin); refocus(); });
      }, "icon-btn");
      remove.innerHTML = icon("close", true);
      remove.setAttribute("aria-label", `删除${heading} ${label}`);
      row.append(restore, remove);
      group.append(row);
    }
    dropdown.append(group);
  }
  if (recent.length) dropdown.append(makeButton("清除最近搜索", async () => {
    await updateArray(keys.recent, acceptRecent, () => []);
    renderHistory(origin);
    ($(".history-item", dropdown) || $("#search-history")).focus();
  }, "text-btn history-clear"));
  if (viewed.length) dropdown.append(makeButton("清除最近查看", async () => {
    await updateArray(keys.viewed, acceptViewed, () => []);
    renderHistory(origin);
    ($(".history-item", dropdown) || $("#search-history")).focus();
  }, "text-btn history-clear"));
  dropdown.hidden = false;
  $("#search-history").setAttribute("aria-expanded", "true");
}
$("#search-history").onclick = () => {
  if (dropdown.hidden) {
    renderHistory($("#search-history"));
    $(".history-item", dropdown)?.focus();
  } else closeHistory(true);
};
function previewQuery() {
  clearTimeout(queryTimer);
  if (composing) return;
  queryTimer = setTimeout(() => {
    const next = queryField.value;
    if (getView() !== "search" || next === state.q) return;
    // Replacing the shown query with an unrelated one commits the shown
    // search; editing it further (either text a prefix of the other)
    // is the same search still being typed, not a search left behind.
    if (shownSearch && shownSearch.q !== next &&
        !next.startsWith(shownSearch.q) && !shownSearch.q.startsWith(next)) recordShownSearch();
    state.q = next;
    if (pendingRecent !== next) pendingRecent = "";
    const url = getPreview() ? "replace" : "push";
    if (!catalog.scopedCount() && !catalog.batch && !queryHasNoSearchTerms(state.q)) syncUrl(url);
    else requestSearch({ url });
    setPreview(true);
  }, 250);
}
function submitQuery(value) {
  clearTimeout(queryTimer);
  if (composing) return;
  // Leaving the shown search for a different (or cleared) query commits
  // it to recent first, refinements included; resubmitting the same
  // query records the current snapshot below instead.
  if (shownSearch && shownSearch.q !== value) recordShownSearch();
  const url = getPreview() ? "replace" : "push";
  setPreview(false);
  state.q = value;
  pendingRecent = !catalog.scopedCount() && state.q.trim() && !queryHasNoSearchTerms(state.q) ? state.q : "";
  selectQuery(state.q);
  closeHistory();
  setView("search", { focus: getView() !== "search" });
  requestSearch({ url });
  if (state.q.trim() && !queryHasNoSearchTerms(state.q)) addRecent();
  // Submitting with nothing loaded loads the start panel's edition and
  // searches it on arrival; only when that is not possible (no directory
  // yet, an unavailable filter) does the user get prompted for a range.
  if (state.q.trim() && !queryHasNoSearchTerms(state.q) && !catalog.scopedCount() && !catalog.batch && !catalog.loadStartRange()) catalog.rangePrompt();
}
$("#search-form").onsubmit = (event) => {
  if (composing || event.isComposing) { event.preventDefault(); return; }
  event.preventDefault();
  submitQuery(queryField.value);
};
queryField.addEventListener("compositionstart", () => { composing = true; clearTimeout(queryTimer); closeHistory(); });
queryField.addEventListener("compositionend", () => { composing = false; previewQuery(); });
queryField.addEventListener("input", (event) => {
  enterResultsWhenReady = false;
  $("#search-clear").hidden = !queryField.value;
  closeHistory();
  renderFilterTokens();
  if (!event.isComposing) previewQuery();
});
queryField.addEventListener("blur", () => { enterResultsWhenReady = false; suppressHistoryFocus = false; });
queryField.addEventListener("focus", () => {
  if (suppressHistoryFocus) { suppressHistoryFocus = false; return; }
  if (!queryField.value && (recentSearches().length || savedSearches().length || viewedPapers().length)) renderHistory(queryField);
});
$("#search-clear").onclick = () => { selectQuery(""); submitQuery(""); focusQueryField(); };
$("#topics").onclick = (event) => {
  const button = event.target.closest("[data-q]");
  if (button) submitQuery(button.dataset.q);
};
function historyKeys(event) {
  if (event.isComposing || composing || event.keyCode === 229) return;
  if (event.key === "Escape") {
    if (!dropdown.hidden) {
      event.preventDefault();
      event.stopPropagation();
      closeHistory(event.target !== queryField);
    } else if (event.target === queryField) {
      // A type=search field clears its value on Esc natively and refires
      // input, silently discarding the query and re-searching the whole
      // loaded range. Esc here is one layer out, like everywhere else:
      // leave the field, keep the query and its results. Clearing stays
      // explicit through the clear button beside the field. Stopping
      // propagation keeps the same press from also closing the reader.
      event.preventDefault();
      event.stopPropagation();
      queryField.blur();
    }
    return;
  }
  const unmodified = !event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey;
  if (!unmodified || !["ArrowDown", "ArrowUp"].includes(event.key)) return;
  if (dropdown.hidden) {
    if (event.key !== "ArrowDown" || event.target !== queryField) return;
    // With results on screen, Down is the way into them: the Tab order
    // crosses the whole rail and filter column first (35 stops measured).
    // Resume at the card keyboard scanning last reached; a fresh result
    // set resets that index, so Down lands on the first card. The
    // history dropdown keeps Down while it is open (empty-field focus
    // opens it), and with no results Down still opens it — unless a
    // search or shard load is in flight: then Down means "into the
    // results when they land", and opening history instead would leave
    // the dropdown covering the arriving results with focus trapped in
    // it and Down dead (measured on a cold first search).
    const links = getView() === "search" ? $$("#results .paper-title a") : [];
    if (links.length) {
      event.preventDefault();
      const at = Math.max(0, Math.min(links.length - 1, keyboardIndex));
      keyboardIndex = at;
      links[at].focus({ preventScroll: true });
      links[at].scrollIntoView({ block: "nearest", behavior: "auto" });
      return;
    }
    if (getView() === "search" && (catalog.batch || requestingPage || pendingPage)) {
      event.preventDefault();
      enterResultsWhenReady = true;
      return;
    }
    renderHistory(queryField);
  }
  if (dropdown.hidden) return;
  const items = $$(".history-item", dropdown);
  if (!items.length) return;
  event.preventDefault();
  const rowButton = event.target.closest(".history-row")?.querySelector(".history-item") || event.target;
  const position = items.indexOf(rowButton);
  if (event.key === "ArrowUp" && position <= 0) focusQueryField();
  else items[Math.min(items.length - 1, position + (event.key === "ArrowUp" ? -1 : 1))].focus();
}
$(".top-search-wrap").addEventListener("keydown", historyKeys);
document.addEventListener("focusin", (event) => {
  if (!event.target.closest(".top-search-wrap, #search-history")) closeHistory();
});
document.addEventListener("pointerdown", (event) => {
  if (!event.target.closest(".top-search-wrap, #search-history")) closeHistory();
  for (const menu of $$("details.action-menu[open]")) if (!menu.contains(event.target)) menu.open = false;
});



  return Object.freeze({
    queryState,
    corpusFilters,
    requestSearch,
    followReaderPosition,
    renderResults,
    renderPager,
    renderEmptyResults,
    renderFilterTokens,
    clearSearchSnapshot,
    selectQuery,
    closeHistory,
    cleanSnapshot,
    recentSearches,
    savedSearches,
    viewedPapers,
    recordViewed,
    isRead,
    clearRead,
    get readCount() { return loadReadIds().length; },
    snapshot,
    addRecent,
    saveCurrentSearch,
    clearRecentAndViewed,
    describeSearch,
    applySnapshot,
    renderSavedRail,
    renderContinue,
    renderHistory,
    previewQuery,
    submitQuery,
    historyKeys,
    queueSearch,
    runLatestSearch,
    clearPendingQuery: () => clearTimeout(queryTimer),
    get composing() { return composing; },
    set composing(value) { composing = value; },
    get dropdown() { return dropdown; },
    get pendingRecent() { return pendingRecent; },
    set pendingRecent(value) { pendingRecent = value; },
    get lastPage() { return lastPage; },
    get successfulSearch() { return successfulSearch; },
    get staleSearch() { return staleSearch; },
    set staleSearch(value) { staleSearch = value; },
    get failedSearchCapture() { return failedSearchCapture; },
    get searchVersion() { return searchVersion; },
    get keyboardIndex() { return keyboardIndex; },
    set keyboardIndex(value) { keyboardIndex = value; },
    fixture: Object.freeze({
      get pendingRecent() { return pendingRecent; }, set pendingRecent(value) { pendingRecent = value; },
      get searchVersion() { return searchVersion; }, set searchVersion(value) { searchVersion = value; },
      get keyboardIndex() { return keyboardIndex; }, set keyboardIndex(value) { keyboardIndex = value; },
      get lastPage() { return lastPage; }, set lastPage(value) { lastPage = value; },
      get successfulSearch() { return successfulSearch; }, set successfulSearch(value) { successfulSearch = value; },
      get lastRendered() { return lastRendered; }, set lastRendered(value) { lastRendered = value; },
      get staleSearch() { return staleSearch; }, set staleSearch(value) { staleSearch = value; },
      get failedSearchCapture() { return failedSearchCapture; }, set failedSearchCapture(value) { failedSearchCapture = value; },
      get composing() { return composing; }, set composing(value) { composing = value; },
      get dropdown() { return dropdown; },
      get queryTimer() { return queryTimer; }, set queryTimer(value) { queryTimer = value; },
    }),
  });
}

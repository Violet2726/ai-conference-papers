import { parsePaperId, queryHasNoSearchTerms } from "./corpus.js";
import { escapeHTML as esc, installMathCopy, safeHref } from "./paper-format.js";
import { connectCorpus } from "./app/corpus-client.js";
import { createLocalStore, parseReaderPositions, updateReaderPositions } from "./app/storage.js";
import { createComparison } from "./app/comparison.js";
import { createReadingList } from "./app/reading-list.js";
import { createPaperViews } from "./app/paper-view.js";
import { createNotes } from "./app/notes.js";
import { createCatalog } from "./app/catalog.js";
import { createCatalogView } from "./app/catalog-view.js";
import { createSearch, sortOptions, state } from "./app/search.js";
import { createNavigation } from "./app/navigation.js";
import { createFilters, filters, filterKeys, multiFilterKeys, emptyFilterValue } from "./app/filters.js";
import { displayCategoryValue } from "./app/paper-sources.js";
import { $, $$, announce, closeDialog, copyText, csvCell, dialogOrigins, download, enableLocalScroll, fmt, hasModalAbove, icon, installDialogControls, makeButton, narrow, openDialog, plainClick, scrollToView } from "./app/ui.js";

/* Static page composition root. Feature modules own their workflow state; the
   corpus worker owns loaded paper records. */
const isApple = /Mac|iPhone|iPad/.test(navigator.platform);
const shortcut = isApple ? "⌘ K" : "Ctrl K";
const queryField = $("#top-search");
const views = { search: $("#search-view"), browse: $("#browse-view"), list: $("#reading-list-panel") };

let navigation, filtersUI, translation, previewEntry = false;
let corpusInstanceFailed = false;
let catalog, catalogView, search, library, paperViews;

const localStore = createLocalStore((message, kind) => announce(message, kind));
const notes = createNotes({ store: localStore, announce });
const { keys } = localStore;
const getLocal = localStore.get;
const setLocal = localStore.set;
const readArray = localStore.readArray;
const writeArray = localStore.writeArray;
const readRange = localStore.readRange;
const rememberRange = localStore.rememberRange;
// The translation module (~80 KB) loads on intent, not first load: a
// translation action, a stored summary cache or task reference that a
// surface must paint, or the settings cache controls. Without any of
// those, first load never fetches it. Surfaces that read the cache
// synchronously repaint on acp:summary-translations-synced once the
// module arrives, the same event a cross-tab sync already uses.
let translationLoad = null;
const hasStoredTranslationState = (key) => {
  const raw = localStore.get(key);
  return typeof raw === "string" && raw.length > 0;
};
const hasStoredSummaryState = () =>
  hasStoredTranslationState(keys.translationSummaries);
function loadTranslation() {
  translationLoad ??= import("./app/translation.js")
    .then(({ createTranslation }) => {
      translation = createTranslation({ store: localStore });
      document.dispatchEvent(new CustomEvent("acp:summary-translations-synced"));
      return translation;
    })
    .catch((error) => { translationLoad = null; throw error; });
  return translationLoad;
}
const translationLoadFailed = () =>
  announce("翻译模块加载失败，请检查网络后重试。", "error");
for (const type of ["acp:translate-open", "acp:translate-summary"]) {
  document.addEventListener(type, (event) => {
    if (translation) return; // the module's own listener handles it
    const { detail } = event;
    void loadTranslation()
      .then(() => document.dispatchEvent(new CustomEvent(type, { detail })))
      .catch(translationLoadFailed);
  });
}
for (const button of [$("#translation-btn"), $("#translation-mobile-btn")]) {
  button.disabled = false;
  button.addEventListener("click", (event) => {
    if (translation) return; // the module's own handler opens
    const origin = event.currentTarget;
    void loadTranslation().then((loaded) => loaded.open(null, origin))
      .catch(translationLoadFailed);
  });
}
const summaryTranslations = () => {
  if (translation) return translation.summaryTranslations();
  if (hasStoredTranslationState(keys.translationSummaries)) {
    void loadTranslation().catch(() => {});
  }
  return [];
};
const summaryCacheCount = () => translation?.summaryCacheCount() || 0;
const summaryCacheHasEntries = () => translation?.summaryCacheHasEntries() || false;
// A cached translation is displayable only for the exact source it
// was translated from; the cache's fingerprint check is that single
// guarantee, so no catalog revalidation happens here.
const getSummaryTranslation = async (paper) => {
  if (!translation && !hasStoredTranslationState(keys.translationSummaries)) return null;
  try { return await (await loadTranslation()).getSummaryTranslation(paper); }
  catch { return null; }
};
// Task history lives on the service; only a persisted unconfirmed
// submission must be adopted at startup, before the user can mint a
// second idempotency key for the same paid task.
if (hasStoredTranslationState(keys.translationPending)) {
  void loadTranslation().catch(() => {});
}
// Another tab's first translation or task must paint here without a
// reload; once loaded, the module's own storage listener takes over.
window.addEventListener("storage", (event) => {
  if (translation) return;
  if (event.key !== keys.translationSummaries &&
      event.key !== keys.translationPending && event.key !== null) return;
  localStore.forget(keys.translationSummaries);
  localStore.forget(keys.translationPending);
  if (hasStoredSummaryState() ||
      hasStoredTranslationState(keys.translationPending)) {
    void loadTranslation().then(() => {
      if ($("#settings-dialog").open) settingsStatus();
    }).catch(() => {});
  } else if ($("#settings-dialog").open) {
    settingsStatus();
  }
});
const corpus = connectCorpus({
  onWorkerFailure: () => { corpusInstanceFailed = true; },
  // The worker never started: the session runs on the in-page engine. The
  // user is told once instead of silently running the slower path.
  onWorkerFallback: () => announce("浏览器无法启动检索进程，已改用页面内检索。"),
  // A crash after loading is healed in place (worker restarted, shards
  // replayed); the toast explains the pause, no reload is needed.
  onWorkerRecovered: () => announce("检索进程意外中断，已自动恢复。"),
});

catalog = createCatalog({
  state,
  filters,
  filterKeys,
  emptyFilterValue,
  getView: () => navigation.view,
  setView: (...args) => navigation.setView(...args),
  queryField,
  getPendingRecent: () => search.pendingRecent,
  setPendingRecent: (value) => { search.pendingRecent = value; },
  getSuccessfulSearch: () => search?.successfulSearch ?? null,
  getLastPage: () => search?.lastPage || { page: 1, total: 0, papers: [], q: state.q },
  getStaleSearch: () => search?.staleSearch ?? null,
  setStaleSearch: (value) => { search.staleSearch = value; },
  requestSearch: (...args) => search.requestSearch(...args),
  queryState: () => search.queryState(),
  selectQuery: (...args) => search.selectQuery(...args),
  addRecent: (...args) => search.addRecent(...args),
  syncUrl: (...args) => navigation.syncUrl(...args),
  stateUrl: (...args) => navigation.stateUrl(...args),
  getReaderId: () => paperViews?.id ?? null,
  getReaderShard: () => paperViews?.id ? paperViews.shardForId(paperViews.id) : null,
  refreshReader: () => paperViews?.refresh(),
  refreshReadingListForShard: (key) => library?.refreshForShard(key),
  syncFacetGroups: () => filtersUI?.syncFacetGroups(),
  syncFilterControls: () => filtersUI?.syncFilterControls(),
  updateFiltersVisibility: () => filtersUI?.updateFiltersVisibility(),
  renderLoadState: () => catalogView?.renderLoadState(),
  renderBrowse: () => catalogView?.renderBrowse(),
  updateScope: () => catalogView?.updateScope(),
  store: localStore,
  corpus,
  isCorpusInstanceFailed: () => corpusInstanceFailed,
});

navigation = createNavigation({
  state,
  filterKeys,
  catalog,
  queryField,
  views,
  setPreview: (value) => { previewEntry = value; },
  updateFiltersVisibility: () => filtersUI?.updateFiltersVisibility(),
  getLibrary: () => library,
  getPaperViews: () => paperViews,
});
filtersUI = createFilters({
  state,
  catalog,
  queryField,
  getView: () => navigation.view,
  getSearch: () => search,
  corpus,
  updateCatalogView: () => catalogView?.updateScope(),
  getPreview: () => previewEntry,
  setPreview: (value) => { previewEntry = value; },
});
catalogView = createCatalogView({
  catalog,
  state,
  getSearch: () => search,
  filtersUI,
});

function applyAppearance() {
  const theme = getLocal(keys.theme);
  if (theme === "dark" || theme === "light") document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
  for (const input of $$("[name=theme]")) input.checked = input.value === (["dark", "light"].includes(theme) ? theme : "auto");
  const textSize = getLocal(keys.textSize);
  const textSizeValue = ["small", "large", "xlarge"].includes(textSize) ? textSize : "default";
  if (textSizeValue === "default") delete document.documentElement.dataset.textSize;
  else document.documentElement.dataset.textSize = textSizeValue;
  for (const input of $$("[name=text-size]")) input.checked = input.value === textSizeValue;
  const readerLeading = getLocal(keys.readerLeading);
  const readerLeadingValue = ["compact", "relaxed"].includes(readerLeading) ? readerLeading : "standard";
  if (readerLeadingValue === "standard") delete document.documentElement.dataset.readerLeading;
  else document.documentElement.dataset.readerLeading = readerLeadingValue;
  for (const input of $$("[name=reader-leading]")) input.checked = input.value === readerLeadingValue;
  const resultsView = getLocal(keys.resultsView) === "compact";
  if (resultsView) document.documentElement.dataset.resultsView = "compact";
  else delete document.documentElement.dataset.resultsView;
  $("#results-view-btn").setAttribute("aria-pressed", String(resultsView));
  const readerFont = getLocal(keys.readerFont);
  const readerFontValue = readerFont === "serif" ? "serif" : "sans";
  if (readerFontValue === "sans") delete document.documentElement.dataset.readerFont;
  else document.documentElement.dataset.readerFont = readerFontValue;
  for (const input of $$("[name=reader-font]")) input.checked = input.value === readerFontValue;
}
for (const input of $$("[name=theme]")) input.onchange = () => { setLocal(keys.theme, input.value); applyAppearance(); };
for (const input of $$("[name=text-size]")) input.onchange = () => { setLocal(keys.textSize, input.value); applyAppearance(); };
for (const input of $$("[name=reader-leading]")) input.onchange = () => { setLocal(keys.readerLeading, input.value); applyAppearance(); };
for (const input of $$("[name=reader-font]")) input.onchange = () => { setLocal(keys.readerFont, input.value); applyAppearance(); };
$("#results-view-btn").onclick = () => {
  setLocal(keys.resultsView, document.documentElement.dataset.resultsView === "compact" ? "card" : "compact");
  applyAppearance();
};
$("#remember-range").onchange = (event) => {
  setLocal(keys.remember, event.target.checked ? "on" : "off");
  if (event.target.checked) catalog.persistRange();
  settingsStatus();
};
$("#restore-clear").onclick = () => {
  if (writeArray(keys.range, [])) announce("已忘记上次加载的范围");
  settingsStatus();
};
$("#settings-clear-recent").onclick = async () => {
  if (await search.clearRecentAndViewed()) announce("已清除最近搜索与最近查看");
  settingsStatus();
};
function settingsStatus() {
  const count = readRange().length;
  const translationCount = summaryCacheCount();
  const hasTranslationEntries = summaryCacheHasEntries();
  $("#remember-range").checked = rememberRange();
  $("#restore-clear").disabled = count === 0;
  $("#settings-clear-recent").disabled = search.recentSearches().length === 0 && search.viewedPapers().length === 0 && search.readCount === 0;
  $("#translation-cache-status").textContent = translationCount
    ? `本机存有 ${fmt(translationCount)} 篇摘要译文缓存；打开论文时会核验原文版本。`
    : hasTranslationEntries
      ? "本机仍有待核验的译文记录；可清除缓存。"
      : "尚无本机摘要译文。";
  $("#settings-clear-translations").disabled = !hasTranslationEntries;
  const noteCount = notes.count();
  $("#notes-status").textContent = noteCount ? `已为 ${fmt(noteCount)} 篇论文写了笔记。` : "尚无论文笔记。";
  $("#settings-clear-notes").disabled = noteCount === 0;
  $("#restore-note").textContent = [count ? `已记住 ${fmt(count)} 个会议年份。` : "尚未记住任何会议年份。", localStore.problem].filter(Boolean).join(" ");
}
function showSettings(event) {
  if (!translation && hasStoredSummaryState()) {
    void loadTranslation().then(settingsStatus).catch(() => {});
  }
  settingsStatus();
  openDialog($("#settings-dialog"), event.currentTarget);
}
// Clearing all notes (the researcher's own writing) confirms first.
$("#settings-clear-notes").onclick = (event) => {
  $("#clear-notes-description").textContent =
    `将删除 ${fmt(notes.count())} 篇论文的全部笔记，无法撤销。阅读清单与译文不受影响。`;
  openDialog($("#clear-notes-dialog"), event.currentTarget);
};
$("#confirm-clear-notes").onclick = async () => {
  $("#clear-notes-dialog").close();
  if (await notes.clear()) announce("已清除全部笔记");
  settingsStatus();
};
$("#settings-btn").onclick = showSettings;
$("#privacy-btn").onclick = showSettings;
$("#help-btn").onclick = (event) => openDialog($("#help-modal"), event.currentTarget);
$("#kbd-hint").textContent = shortcut;
$("#help-key").textContent = shortcut;

function initialState() {
  const params = new URLSearchParams(location.search);
  state.q = params.get("q") || "";
  search.pendingRecent = "";
  for (const key of filterKeys) {
    state[key] = multiFilterKeys.includes(key)
      ? [...new Set(params.getAll(key).filter(Boolean))]
      : params.get(key) || "";
  }
  state.unread = params.get("unread") === "1";
  state.noted = params.get("noted") === "1";
  state.sort = sortOptions.includes(params.get("sort")) ? params.get("sort") : "relevance";
  state.page = Math.max(1, Number.parseInt(params.get("page"), 10) || 1);
  state.per = params.get("per") === "50" ? 50 : 20;
  catalog.setScope(params.has("scope") ? new Set((params.get("scope") || "").split(",").filter((key) => /^[a-z0-9]+\/\d{4}$/.test(key))) : null);
  if (!catalog.scope?.size) catalog.setScope(null);
  search.selectQuery(state.q);
  navigation.setView(Object.hasOwn(views, params.get("view")) ? params.get("view") : "search");
  filtersUI.syncFilterControls();
}
for (const link of $$("[data-view]")) link.addEventListener("click", (event) => {
  if (!plainClick(event)) return;
  event.preventDefault();
  search.clearPendingQuery();
  filtersUI.clearPendingAuthor();
  navigation.setView(link.dataset.view, { push: true, focus: true });
  if (navigation.view === "search") search.requestSearch({ reset: false });
});
let pendingReaderClose = null;
// Whether the landed URL still describes the applied search state,
// ignoring page (reader follow owns it) and the paper fragment.
function sameSearchState() {
  const landed = new URLSearchParams(location.search);
  const current = new URLSearchParams(
    navigation.stateUrl(navigation.view, catalog.scope, "").split("?")[1] || "");
  landed.delete("page");
  current.delete("page");
  landed.sort();
  current.sort();
  return landed.toString() === current.toString();
}
window.addEventListener("popstate", () => {
  filtersUI.clearPendingAuthor();
  const onPaper = location.hash.startsWith("#paper=");
  if (pendingReaderClose !== null) {
    const target = pendingReaderClose;
    pendingReaderClose = null;
    // A chain rooted at a deep link lands on that root: rewrite it to
    // the search URL instead of reopening the paper.
    if (history.state?.depth === 0 && onPaper) {
      history.replaceState(null, "", target);
      return;
    }
    if (navigation.stateUrl(navigation.view, catalog.scope, "") !== target) {
      history.replaceState(null, "", navigation.stateUrl(navigation.view, catalog.scope, ""));
      return;
    }
  }
  // Traversing between papers in the open reader changes nothing behind
  // it — while the search behind it is still the one those entries were
  // pushed under. A new search submitted beside the open reader pushes
  // its own entry above the chain; traversing back into the chain then
  // lands on a URL whose query, filters or scope no longer describe the
  // stream, and the full restore below must run instead of leaving the
  // newer results under the older URL. Page is exempt: reader follow
  // moves the stream across pages by replace, so page alone never
  // signals a different search.
  if (history.state?.acpReader && paperViews?.isOpen() && onPaper && sameSearchState()) {
    paperViews.syncFromHash();
    return;
  }
  search.clearPendingQuery();
  previewEntry = false;
  initialState();
  search.closeHistory();
  catalogView.updateScope();
  catalog.startBatch(catalog.urlRange().filter((key) => !catalog.failedLoads.has(key)), "加载链接指定的范围");
  search.requestSearch({ reset: false });
  paperViews.syncFromHash();
});

function syncPaperActions() {
  for (const button of $$("[data-list]")) paintToggle(button, library.has(button.dataset.list), "list");
  for (const button of $$("[data-compare]")) paintToggle(button, comparison.has(button.dataset.compare), "compare");
  // Membership changes move the sequence a list/comparison reader is
  // stepping through; the reader re-anchors (search does the same via
  // onSearchApplied). List filter changes render without a membership
  // change, so they arrive through the reading-list event instead.
  paperViews?.onSequenceChanged?.();
}
document.addEventListener("acp:reading-list-changed", () => paperViews?.onSequenceChanged?.());
function paintToggle(button, pressed, type) {
  const current = String(pressed);
  if (button.getAttribute("aria-pressed") === current) return;
  button.setAttribute("aria-pressed", current);
  const label = type === "list" ? (pressed ? "已收藏" : "收藏") : (pressed ? "已加入比较" : "加入比较");
  button.innerHTML = icon(type === "list" ? (pressed ? "bookmarked" : "bookmark") : "compare") + label;
  if (button.dataset.paperTitle) button.setAttribute("aria-label", label + "：" + button.dataset.paperTitle);
}
$("#save-search-btn").onclick = async () => {
  closeResultsMenu();
  const { duplicate, written } = await search.saveCurrentSearch();
  if (duplicate) announce("此搜索已保存");
  else if (written) announce("已保存当前搜索");
};
$("#share-search-btn").onclick = () => {
  closeResultsMenu();
  // The link reproduces the search as shown: snapshot() records the range
  // actually searched, not the editions still loading (see P1-6).
  const scope = new Set(search.snapshot().scope);
  copyText(new URL(navigation.stateUrl("search", scope, ""), location.href).href, "已复制检索链接");
};

function editing(target) {
  return !!target.closest("input, select, textarea, [contenteditable]");
}
function pageShortcutTarget(target) {
  return !editing(target) && !target.closest("button, a, summary, [role='button'], [role='link']");
}
function hasSelectedText() {
  return !!window.getSelection?.() && !window.getSelection().isCollapsed;
}
document.addEventListener("keydown", (event) => {
  if (event.defaultPrevented || event.isComposing || search.composing || event.keyCode === 229) return;
  const target = event.target;
  const key = event.key.toLowerCase();
  if (key === "escape") {
    if (!search.dropdown.hidden) { search.closeHistory(true); return; }
    const menu = target.closest("details.action-menu[open]");
    if (menu) {
      event.preventDefault();
      menu.open = false;
      $("summary", menu).focus();
      return;
    }
    // A docked inspector is not modal, so Esc does not reach it
    // natively: close it here and let focus return to the source row.
    // A modal dialog above it (settings, translation) owns Esc first;
    // the comparison below it does not.
    if ($("#modal").open && !$("#modal").matches(":modal") && !hasModalAbove($("#modal"))) {
      event.preventDefault();
      closeDialog($("#modal"), { getView: () => navigation.view });
    }
    return;
  }
  // Reader prev/next arrows belong to the reader text in both reader
  // forms: the docked pane on wide screens and the modal below. Gating
  // them on some dialog being :modal left the pane reader — the primary
  // desktop reading surface, where Enter lands focus on the title —
  // with no keyboard path to the next paper. A modal above the reader
  // (settings, translation) owns the keyboard; a modal below it
  // (comparison) does not block. Focus on a card beside the pane is not
  // reader text, so card Left/Right cycling is untouched.
  const reader = $("#modal");
  if (reader.open && !hasModalAbove(reader)) {
    const readerText = !!target.closest(".reader-content") &&
      !target.closest("a, button, input, select, textarea, summary, pre, code, .katex, [contenteditable]");
    const unmodified = !event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey;
    if (readerText && unmodified && !hasSelectedText()) {
      const button = event.key === "ArrowLeft" ? $("#modal-prev") : event.key === "ArrowRight" ? $("#modal-next") : null;
      if (button && !button.disabled) { event.preventDefault(); button.click(); return; }
    }
  }
  if ([...dialogOrigins.keys()].some((d) => d.open && d.matches(":modal"))) return;
  const searchShortcut = key === "k" && (event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey;
  const unmodifiedPageKey = pageShortcutTarget(target) && !event.ctrlKey && !event.metaKey && !event.altKey;
  if (searchShortcut || (key === "/" && unmodifiedPageKey && !event.shiftKey && !hasSelectedText())) {
    event.preventDefault();
    queryField.focus();
    queryField.select();
    return;
  }
  if (editing(target) || event.ctrlKey || event.metaKey || event.altKey) return;
  if (key === "/" && event.shiftKey && unmodifiedPageKey) {
    // Shift+/ that does not produce "?" (some layouts, scripted keys) would
    // otherwise start the browser's type-ahead find in Firefox, leaving a
    // selection that then blocks the "?" shortcut below. Swallow it here;
    // the key has no text destination on a page shortcut target.
    event.preventDefault();
    return;
  }
  if (key === "?" && unmodifiedPageKey && !hasSelectedText()) {
    event.preventDefault();
    openDialog($("#help-modal"));
    return;
  }
  // Shift keeps its native meanings on a card, as it already does in the
  // search field and the reader: Shift+arrows/Home/End extend a text
  // selection and Shift+Space pages up. Lowercasing the key alone made
  // Shift+Down move cards, Shift+Space open the preview, and Shift+S/X/C/E
  // fire triage. Caps Lock still reaches the keys below (no Shift held).
  if (event.shiftKey) return;
  // A result card is one focus group: Tab stops once per card, on its
  // title link, and the arrow keys move within the group (Up/Down between
  // cards, Left/Right between the card's controls). The reading list renders
  // the same cards, so it shares the same keys.
  const row = target.closest("#results .card, #reading-list .card");
  if (!row || hasSelectedText()) return;
  if (navigation.view !== "search" && navigation.view !== "list") return;
  // The open "more actions" menu keeps native Tab/Enter behaviour; card
  // keys must not steal focus from its copy buttons.
  if (target.closest("details.action-menu[open]") && !target.closest("summary")) return;
  const list = row.closest("#results, #reading-list");
  const cards = $$(".card", list);
  const links = $$(".paper-title a", list);
  const focused = cards.indexOf(row);
  // Arrow keys move within the result list like j/k (HIG: arrows move
  // within a group); Home/End jump to the first/last result on the page.
  const move = key === "j" || key === "arrowdown" ? 1 : key === "k" || key === "arrowup" ? -1 : 0;
  if (move || key === "home" || key === "end") {
    if (!cards.length) return;
    event.preventDefault();
    const next = key === "home" ? 0
      : key === "end" ? cards.length - 1
      : Math.max(0, Math.min(cards.length - 1, focused + move));
    if (list.id === "results") search.keyboardIndex = next;
    const link = links[next];
    link.focus({ preventScroll: true });
    link.scrollIntoView({ block: "nearest", behavior: "auto" });
  } else if (key === "arrowleft" || key === "arrowright") {
    // Compact list view hides the author line; its links leave the
    // Left/Right cycle instead of taking invisible focus. (Filtering
    // here, not in cardControls: a card under construction is not in
    // the document yet, so nothing in it is visible.)
    const controls = paperViews.cardControls(row).filter((element) => element.checkVisibility());
    const at = controls.indexOf(target);
    const next = at + (key === "arrowright" ? 1 : -1);
    if (at < 0 || next < 0 || next >= controls.length) return;
    event.preventDefault();
    controls[next].focus({ preventScroll: true });
  } else if (key === " " && !target.closest("button, summary") && (!target.closest("a") || target.closest(".paper-title"))) {
    // Space previews in the inspector pane; focus stays in the stream
    // so J/K keeps scanning. Pressing it on the previewed paper closes.
    const id = row.dataset.id;
    const state = paperViews.readerState();
    event.preventDefault();
    if (state.open && state.id === id) closeDialog($("#modal"), { getView: () => navigation.view });
    else paperViews.open(id, { from: navigation.view, peek: true, origin: target });
  } else if (key === "s" || key === "x") {
    // One-key triage from anywhere in the card: S saves, X compares.
    // Reaching those buttons with Left/Right costs one press per author
    // link in between, which is exactly the repeated cost of judging a
    // page of candidates.
    const id = row.dataset.id;
    const paper = row.listPaper || search.lastPage.papers.find((item) => item.id === id);
    if (paper) { event.preventDefault(); (key === "s" ? library : comparison).toggle(paper); }
  } else if (key === "c") {
    // C opens the comparison from the triage cluster: X picks the papers,
    // C reads them side by side. The tray button sits in the top bar,
    // dozens of Tab stops from the card being judged. Focus returns to
    // this card on close. With fewer than two picked there is nothing to
    // open; say so instead of leaving the key dead.
    event.preventDefault();
    if (!comparison.open(target)) announce(comparison.size() === 1 ? "再选一篇论文即可比较（X 加入比较）" : "先用 X 选两篇论文再比较");
  } else if (key === "e") {
    // E expands or collapses the abstract in place (the preview act);
    // opening the reader stays a separate, deliberate Enter. Focus does
    // not move, so J/K continues from the same card.
    const toggle = $(".abstract-toggle", row);
    if (toggle) { event.preventDefault(); toggle.click(); }
  }
});

// Keep native dialog focus and keyboard behavior while offering the same
// navigation affordances across a sticky sidebar and the mobile filter sheet.
search = createSearch({
  catalog,
  corpus,
  filters,
  filterKeys,
  multiFilterKeys,
  sortOptions,
  queryField,
  getView: () => navigation.view,
  setView: navigation.setView,
  getPreview: () => previewEntry,
  setPreview: (value) => { previewEntry = value; },
  stateUrl: navigation.stateUrl,
  syncUrl: navigation.syncUrl,
  takeFilters: filtersUI.takeFilters,
  syncFilterControls: filtersUI.syncFilterControls,
  updateFilter: filtersUI.updateFilter,
  toggleFacetValue: filtersUI.toggleFacetValue,
  clearFilters: filtersUI.clearFilters,
  store: localStore,
  renderCard: (paper, query) => paperViews.paperCard(paper, query),
  isCorpusInstanceFailed: () => corpusInstanceFailed,
  closeResultsMenu,
  renderLoadState: () => catalogView.renderLoadState(),
  updateCatalogView: () => catalogView.updateScope(),
  applyFacetCounts: (facets) => filtersUI.applyFacetCounts(facets),
  openPaper: (id) => paperViews?.open(id, { from: navigation.view }),
  getSummaryTranslations: summaryTranslations,
  getNotedIds: () => notes.ids(),
  getLibrary: () => library,
  onSearchApplied: (applied) => paperViews?.onSearchApplied(applied),
});
// One persisted abstract-language choice, shared by the reader and the
// comparison so the two reading surfaces never disagree.
const getAbstractLang = () => ["zh", "en", "both"].includes(getLocal(keys.abstractLang)) ? getLocal(keys.abstractLang) : "zh";
const setAbstractLang = (lang) => setLocal(keys.abstractLang, lang);
function closeResultsMenu() {
  $("#results-menu").open = false;
  $("#results-menu summary").focus({ preventScroll: true });
}
// Export is an occasional act; its module loads on first use, like
// translation, instead of riding the first load.
let exporterModule = null;
const loadExporter = () => exporterModule ??= import("./app/export.js").then(({ createExporter }) => createExporter({
  corpus,
  getReadingList: () => library.visiblePapers(),
  getListFilter: () => library.filterLabel(),
  getSuccessfulSearch: () => search.successfulSearch,
  getLastPage: () => search.lastPage,
  getStaleSearch: () => search.staleSearch,
  searchScopeComplete: catalog.searchScopeComplete,
  searchProgress: catalog.searchProgress,
  getManifestByKey: () => catalog.byKey,
  getManifest: () => catalog.manifest,
  isManifestRefreshing: () => catalog.refreshInFlight,
  shardLabel: catalog.shardLabel,
  corpusFilters: search.corpusFilters,
  getSummaryTranslation,
  getTranslationCount: summaryCacheCount,
  getNote: (id) => notes.get(id),
  getNoteCount: () => notes.count(),
}));
let loadedExporter = null;
const exporter = {
  open: (isList) => { void loadExporter().then((loaded) => { loadedExporter = loaded; loaded.open(isList); }); },
  cancel: () => loadedExporter?.cancel(),
  closeMenu: closeResultsMenu,
  copyText,
  csvCell,
  download,
  formatPapers: (...args) => loadedExporter?.formatPapers(...args),
  fixture: Object.freeze({
    get selection() { return loadedExporter?.fixture.selection ?? null; },
    get task() { return loadedExporter?.fixture.task ?? null; },
  }),
};
$("#export-results-btn").onclick = () => { closeResultsMenu(); exporter.open(false); };
$("#export-list-btn").onclick = () => exporter.open(true);
const comparison = createComparison({
  store: localStore,
  getView: () => navigation.view,
  onChange: syncPaperActions,
  openReader: (id, options) => paperViews?.open(id, options),
  getSummaryTranslation,
  getAbstractLang,
  setAbstractLang,
  getNote: (id) => notes.get(id),
});
paperViews = createPaperViews({
  corpus,
  state,
  getView: () => navigation.view,
  getScope: () => catalog.scope,
  queryState: search.queryState,
  corpusFilters: search.corpusFilters,
  searchKeys: catalog.searchKeys,
  stateUrl: navigation.stateUrl,
  requestSearch: (...args) => search.requestSearch(...args),
  syncFilterControls: filtersUI.syncFilterControls,
  syncDocumentTitle: navigation.syncDocumentTitle,
  setView: navigation.setView,
  getLastPage: () => search.lastPage,
  getSuccessfulSearch: () => search.successfulSearch,
  getStaleSearch: () => search.staleSearch,
  followReaderPosition: (position) => search.followReaderPosition(position),
  getManifest: () => catalog.manifest,
  getManifestLoading: () => catalog.loading,
  getManifestError: () => catalog.error,
  getLoaded: () => catalog.loaded,
  getBatch: () => catalog.batch,
  getFailedLoads: () => catalog.failedLoads,
  setPendingReaderClose: (value) => { pendingReaderClose = value; },
  getLibrary: () => library,
  comparison,
  exporter,
  paintToggle,
  retryFailedLoads: catalog.retryFailedLoads,
  startBatch: catalog.startBatch,
  loadManifest: catalog.loadManifest,
  shardLabel: catalog.shardLabel,
  shardForId: catalog.shardForId,
  getReaderFocus: () => getLocal(keys.focus) === "on",
  setReaderFocus: (on) => setLocal(keys.focus, on ? "on" : "off"),
  getReaderPosition: (id) => parseReaderPositions(getLocal(keys.positions))[id] ?? null,
  // Positions are per-paper entries in one whole value: merge under
  // the lock so scrolling in two tabs keeps both papers' places.
  setReaderPosition: (id, scrollTop) =>
    localStore.updateValue(keys.positions, (text) => updateReaderPositions(text, id, scrollTop)),
  getSummaryTranslation,
  getAbstractLang,
  setAbstractLang,
  recordViewed: (paper) => search.recordViewed(paper),
  isRead: (id) => search.isRead(id),
  getNote: (id) => notes.get(id),
  setNote: (id, text, base) => notes.set(id, text, base),
  setNoteSync: (id, text, base) => notes.setSync(id, text, base),
});
// Register generic close handling after the reader's history-aware handler
// so it can defer focus restoration until history.back() completes.
installDialogControls(() => navigation?.view || "search");
installMathCopy();
library = createReadingList({
  store: localStore,
  corpus,
  comparison,
  shardForId: paperViews.shardForId,
  syncPaperActions,
  paintToggle,
  paperCard: paperViews.paperCard,
  getView: () => navigation.view,
  setView: navigation.setView,
  requestSearch: (...args) => search.requestSearch(...args),
  openReader: paperViews.open,
  isRead: (id) => search.isRead(id),
  getSummaryTranslation,
  getNotes: () => notes.snapshot(),
  applyAppearance,
  settingsStatus,
});
if (window.__ACP_FIXTURE__ === true) {
  const { installFixtureBridge } = await import("../tests/fixture_bridge.js");
  installFixtureBridge({
    app: {
      state, filters, filterKeys, sortOptions, queryField, views,
      get previewEntry() { return previewEntry; }, setPreview: (value) => { previewEntry = value; },
      get pendingReaderClose() { return pendingReaderClose; }, setPendingReaderClose: (value) => { pendingReaderClose = value; },
      get corpusInstanceFailed() { return corpusInstanceFailed; }, setCorpusInstanceFailed: (value) => { corpusInstanceFailed = value; },
      initialState, syncPaperActions, paintToggle, editing, pageShortcutTarget, hasSelectedText,
    },
    modules: {
      catalog, catalogView, search, navigation, filters: filtersUI, library,
      paperViews, comparison, exporter, corpus, localStore,
    },
    ui: { $, $$, fmt, makeButton, plainClick, dialogOrigins },
    format: { escapeHTML: esc, safeHref, parsePaperId, queryHasNoSearchTerms },
  });
}
applyAppearance();
if (typeof ResizeObserver !== "undefined") {
  const root = document.documentElement;
  const topbar = $(".topbar");
  let headerHeightFrame = 0;
  new ResizeObserver(() => {
    if (headerHeightFrame) return;
    headerHeightFrame = requestAnimationFrame(() => {
      headerHeightFrame = 0;
      const height = `${topbar.offsetHeight}px`;
      if (root.style.getPropertyValue("--header-height") !== height) root.style.setProperty("--header-height", height);
    });
  }).observe(topbar);
}
initialState();
library.render();
catalogView.updateScope();
search.renderFilterTokens();
comparison.renderTray();
paperViews.syncFromHash();
catalog.loadManifest();

import { cleanLatex } from "../paper-format.js";
import { $, $$, enableLocalScroll } from "./ui.js";

export function createNavigation({
  state, filterKeys, catalog, queryField, views,
  setPreview, updateFiltersVisibility, getLibrary, getPaperViews,
}) {
  let view = "search";

  function stateUrl(nextView = view, scope = catalog.scope, hash = location.hash) {
    const params = new URLSearchParams();
    if (state.q) params.set("q", state.q);
    // Multi-select groups repeat the parameter (topic=A&topic=B).
    for (const key of filterKeys) {
      for (const value of [state[key]].flat().filter(Boolean)) params.append(key, value);
    }
    if (state.unread) params.set("unread", "1");
    if (state.noted) params.set("noted", "1");
    if (state.sort !== "relevance") params.set("sort", state.sort);
    if (state.page > 1) params.set("page", state.page);
    if (state.per !== 20) params.set("per", state.per);
    if (nextView !== "search") params.set("view", nextView);
    if (scope?.size) params.set("scope", [...scope].join(","));
    const search = params.toString();
    return location.pathname + (search ? "?" + search : "") + hash;
  }

  function syncViewLinks() {
    for (const link of $$ ("[data-view]")) link.href = stateUrl(link.dataset.view, catalog.scope, "");
  }

  function syncDocumentTitle() {
    const appName = "AI Conference Papers";
    const reader = getPaperViews();
    if (reader?.isOpen()) {
      const paper = reader.titlePaper;
      document.title = `${cleanLatex(paper?.title || "打开论文")} · ${appName}`;
    } else {
      const label = view === "browse" ? "会议浏览" : view === "list" ? "阅读清单" : "论文检索";
      document.title = `${label} · ${appName}`;
    }
  }

  function syncUrl(mode, hash = location.hash) {
    const url = stateUrl(view, catalog.scope, hash);
    syncViewLinks();
    if (url === location.pathname + location.search + location.hash) return;
    history[mode === "push" ? "pushState" : "replaceState"](mode === "push" ? null : history.state, "", url);
  }

  function setView(next, { push = false, focus = false } = {}) {
    const changed = view !== next;
    view = next;
    queryField.setAttribute("aria-label", next === "search" ? "搜索论文" : "搜索论文并前往检索");
    queryField.placeholder = next === "search" ? "搜索英文标题、作者、摘要或研究方向" : "搜索论文并前往检索";
    for (const [name, element] of Object.entries(views)) element.hidden = name !== next;
    for (const link of $$("[data-view]")) {
      if (link.closest("nav") && link.dataset.view === next) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    syncViewLinks();
    if (push) {
      setPreview(false);
      syncUrl("push");
    }
    updateFiltersVisibility();
    if (next === "list") {
      if (changed) getLibrary()?.resetReveal();
      getLibrary()?.render();
    }
    if (next === "search") enableLocalScroll($("#results"));
    syncDocumentTitle();
    // Surfaces that describe the current view (the compare tray's
    // on-this-page count) re-derive themselves from the new view
    // instead of keeping the previous view's statement.
    if (changed) document.dispatchEvent(new CustomEvent("acp:view-changed", { detail: { view: next } }));
    if (focus && changed) {
      $(`#${next}-title`)?.focus({ preventScroll: true });
      window.scrollTo({ top: 0, behavior: "instant" });
    }
  }

  return Object.freeze({
    stateUrl,
    syncViewLinks,
    syncDocumentTitle,
    syncUrl,
    setView,
    get view() { return view; },
    setViewState: (value) => { view = value; },
  });
}

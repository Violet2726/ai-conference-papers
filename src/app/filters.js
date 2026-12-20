import { escapeHTML as esc } from "../paper-format.js";
import { displayCategoryValue } from "./paper-sources.js";
import { $, $$, fmt, icon, makeButton, narrow, openDialog } from "./ui.js";

export const filters = Object.freeze({ venue: "会议", year: "年份", presentation: "报告形式", track: "轨道", topic: "研究方向", author: "作者" });
export const filterKeys = Object.freeze(Object.keys(filters));
// Paper-attribute facets are multi-select (OR within a group, AND
// across groups): one research topic is split across venue taxonomies.
// Venue/year stay single — they are the loaded-range identity. Multi
// values are arrays everywhere; a paper carries one value per group,
// so an unselected option's count is what adding it contributes.
export const multiFilterKeys = Object.freeze(["presentation", "track", "topic"]);
export const emptyFilterValue = (key) => multiFilterKeys.includes(key) ? [] : "";

export function createFilters({ state, catalog, queryField, getView, getSearch, corpus, updateCatalogView, getPreview, setPreview }) {
document.querySelector("#filters-slot").append($("#filters-template").content.cloneNode(true));
const facetSection = $("#filters");
const facetSets = Object.fromEntries(filterKeys.filter((key) => key !== "author").map((key) => [key, new Map()]));
for (const key of Object.keys(facetSets)) {
  const details = document.createElement("details");
  details.className = "facet-group";
  details.open = key === "venue" || key === "year";
  details.innerHTML = `<summary>${filters[key]}${icon("down", true)}</summary><div class="facet-list" id="facet-${key}"></div>`;
  $("#facet-groups").append(details);
}
let staged = null, sidebarCollapsed = false, drawerVersion = 0, drawerTimer;
// Desktop author typing previews like the main query (250ms debounce,
// first change pushes one history entry, later keystrokes replace it,
// commit on change/Enter ends the session) instead of waiting for blur
// while the drawer already counts live. pendingAuthor is the typed value
// not yet applied; pendingAuthorBase is the applied value it diverged
// from, so an external author change (author link, traversal) can win
// over it while an unrelated control sync cannot wipe the typing.
let authorTimer, pendingAuthor = null, pendingAuthorBase = "";
let searchFacets = null, drawerFacets = null;
const emptyFilters = () => Object.fromEntries([...filterKeys.map((key) => [key, emptyFilterValue(key)]), ["unread", false], ["noted", false]]);
// Copy multi values so drawer staging cannot reach the applied search.
const takeFilters = () => Object.fromEntries([...filterKeys, "unread", "noted"].map((key) => [key, Array.isArray(state[key]) ? [...state[key]] : state[key]]));
const effectiveFilters = () => staged || state;
// The option set describes the loaded scope; the numbers describe the
// current query (corpus collect() counts each value against the query and
// the other groups' filters), and so does the order. Ordering by scope
// totals while numbering by query put 30, 252, 18, 180… down the topic
// list — numbers that read as broken — and the visible eight hid topics
// with 31, 29 and 25 matching papers behind ones with 12. Reordering only
// happens when a search completes, never while typing; a group's own
// counts ignore its own filter, so the group just clicked keeps its order.
// Years stay chronological. Before the first search lands there is no
// query yet, so the scope totals are the honest numbers and order.
function facetEntries(key) {
  let scopeEntries;
  if (!catalog.scope) scopeEntries = catalog.stats.facets[key] || [];
  else {
    const counts = new Map();
    for (const shard of catalog.scope) {
      for (const [value, count] of catalog.stats.byShard?.[shard]?.[key] || []) counts.set(value, (counts.get(value) || 0) + count);
    }
    scopeEntries = [...counts];
  }
  const ordered = [...scopeEntries].sort(([a, countA], [b, countB]) => key === "year" ? Number(b) - Number(a) : countB - countA || a.localeCompare(b));
  // While the mobile drawer stages filters, its counts describe the staged
  // state; everywhere else they describe the applied search. Cancelling the
  // drawer must not leave staged numbers behind.
  const liveFacets = staged ? (drawerFacets ?? searchFacets) : searchFacets;
  if (!liveFacets) return ordered;
  const live = new Map(liveFacets[key] || []);
  const counted = ordered.map(([value], index) => [value, live.get(value) || 0, index]);
  if (key !== "year") counted.sort((a, b) => b[1] - a[1] || a[2] - b[2]);
  return counted.map(([value, count]) => [value, count]);
}
function applyFacetCounts(facets) {
  searchFacets = facets;
  // A newly loaded shard can change staged counts too.
  if (staged) scheduleDrawerCount();
  syncFacetGroups();
}
function syncFacetGroups(forceKey = null) {
  const freeze = $("#filter-dialog").open;
  for (const [key, prior] of Object.entries(facetSets)) {
  const box = $(`#facet-${key}`);
  const selected = new Set([effectiveFilters()[key]].flat().filter(Boolean));
  const ordered = facetEntries(key);
  const counts = new Map(ordered);
  for (const value of selected) if (!counts.has(value)) counts.set(value, 0);
  const showingAll = box.dataset.all === "true";
  const limit = key === "venue" ? 7 : 8;
  const visible = showingAll ? ordered : ordered.slice(0, limit);
  for (const value of selected) {
    if (!visible.some(([candidate]) => candidate === value)) visible.push([value, counts.get(value)]);
  }
  // Counts and disabled state update in place; only structural changes rebuild targets.
  const signature = JSON.stringify([visible.map(([value]) => value), ordered.length > limit ? ordered.length : 0, showingAll, !visible.length && !!catalog.scopedCount()]);
  // While the drawer is open, targets stay still: counts update in
  // place, structural changes apply when it closes (or a group expands).
  if (box.dataset.signature !== signature && freeze && forceKey !== key) { /* deferred to close */ }
  else if (box.dataset.signature !== signature) {
    const focusLabel = document.activeElement?.dataset.facetValue;
    const hadFocus = box.contains(document.activeElement);
    box.dataset.signature = signature;
    prior.clear();
    const fragment = document.createDocumentFragment();
    if (!visible.length) {
      const message = document.createElement("p");
      message.className = "facet-note";
      message.textContent = catalog.scopedCount() ? "当前范围无可用项" : "加载论文后可筛选";
      fragment.append(message);
    }
    for (const [value, count] of visible) {
      const button = makeButton("", () => toggleFacetValue(key, value), "facet-opt");
      button.dataset.facetValue = value;
      button.disabled = count === 0 && !selected.has(value);
      button.innerHTML = `<span>${esc(displayCategoryValue(value))}</span><span class="facet-count">${fmt(count)}</span>`;
      prior.set(value, button);
      fragment.append(button);
    }
    if (ordered.length > limit) {
      const more = makeButton(showingAll ? "收起" : `查看全部 ${ordered.length} 项`, () => {
        box.dataset.all = String(!showingAll);
        syncFacetGroups(key);
        box.querySelector(".facet-more")?.focus({ preventScroll: true });
      }, "text-btn facet-more");
      more.setAttribute("aria-expanded", String(showingAll));
      fragment.append(more);
    }
    box.replaceChildren(fragment);
    if (hadFocus) {
      const restore = prior.get(focusLabel);
      (restore && !restore.disabled ? restore : $(".facet-more", box) || box.previousElementSibling).focus({ preventScroll: true });
    }
  }
  for (const [value, button] of prior) {
    button.setAttribute("aria-pressed", String(selected.has(value)));
    button.querySelector(".facet-count").textContent = fmt(counts.get(value) ?? 0);
    // A zero count means selecting this value under the current query
    // yields nothing; a selected value itself stays enabled so it can
    // always be removed.
    button.disabled = (counts.get(value) ?? 0) === 0 && !selected.has(value);
    if (button.disabled && document.activeElement === button) {
      box.previousElementSibling.focus({ preventScroll: true });
    }
  }
  }
}
function updateFiltersVisibility() {
  const visible = getView() === "search" && catalog.scopedCount() > 0;
  $("#filters-slot").hidden = !visible || narrow.matches || sidebarCollapsed;
  $("#filter-btn").setAttribute("aria-expanded", String(narrow.matches ? $("#filter-dialog").open : !sidebarCollapsed));
  document.documentElement.classList.toggle("rail-collapsed", !narrow.matches && sidebarCollapsed);
  const switcher = $("#rail-toggle");
  const label = sidebarCollapsed ? "展开侧栏" : "收起侧栏";
  switcher.setAttribute("aria-expanded", String(!sidebarCollapsed));
  switcher.setAttribute("aria-label", label);
  switcher.title = label;
}
function toggleRail() {
  sidebarCollapsed = !sidebarCollapsed;
  updateFiltersVisibility();
}
$("#rail-toggle").onclick = toggleRail;
function cancelPendingAuthor() {
  clearTimeout(authorTimer);
  pendingAuthor = null;
}
function syncFilterControls() {
  const current = effectiveFilters();
  // An author value set from outside the field (author link, history
  // traversal) supersedes typed-but-unapplied text; a sync that merely
  // re-asserts the base value must not wipe typing still in flight.
  if (pendingAuthor !== null && !staged &&
      current.author !== pendingAuthor && current.author !== pendingAuthorBase) cancelPendingAuthor();
  if (document.activeElement !== $("#f-author") && pendingAuthor === null) $("#f-author").value = current.author;
  $("#f-unread").checked = current.unread;
  $("#f-noted").checked = current.noted;
  $("#f-sort").value = state.sort;
  $("#f-per").value = state.per;
  syncFacetGroups();
}
function updateFilter(key, value) {
  // Another filter chosen mid-typing applies together with the typed
  // author in one search; an explicit author change (chip removal,
  // drawer staging) replaces the pending typed value outright.
  if (pendingAuthor !== null && !staged) {
    if (key === "author") cancelPendingAuthor();
    else { state.author = pendingAuthor; cancelPendingAuthor(); }
  }
  effectiveFilters()[key] = value;
  syncFilterControls();
  if (staged) scheduleDrawerCount();
  else getSearch().requestSearch({ url: "push" });
}
function applyAuthorPreview() {
  const value = pendingAuthor;
  pendingAuthor = null;
  if (value === null || staged || value === state.author) return;
  const url = getPreview() ? "replace" : "push";
  state.author = value;
  syncFilterControls();
  getSearch().requestSearch({ url });
  setPreview(true);
}
function scheduleAuthorPreview(value) {
  if (pendingAuthor === null) pendingAuthorBase = state.author;
  pendingAuthor = value;
  clearTimeout(authorTimer);
  authorTimer = setTimeout(applyAuthorPreview, 250);
}
// One toggle for facet buttons and result chips alike.
function toggleFacetValue(key, value) {
  if (!multiFilterKeys.includes(key)) {
    updateFilter(key, effectiveFilters()[key] === value ? "" : value);
    return;
  }
  const current = effectiveFilters()[key];
  updateFilter(key, current.includes(value)
    ? current.filter((candidate) => candidate !== value)
    : [...current, value]);
}
function clearFilters() {
  cancelPendingAuthor();
  Object.assign(effectiveFilters(), emptyFilters());
  $("#f-author").value = "";
  syncFilterControls();
  if (staged) scheduleDrawerCount();
  else getSearch().requestSearch({ url: "push" });
}
$("#f-author").addEventListener("change", (event) => {
  const value = event.target.value.trim();
  if (staged) { updateFilter("author", value); return; }
  // Commit (blur or Enter): apply at once if the preview has not caught
  // up, never re-search a value the preview already applied, and end
  // the preview session so the next edit pushes its own history entry.
  cancelPendingAuthor();
  if (value !== state.author) {
    const url = getPreview() ? "replace" : "push";
    state.author = value;
    syncFilterControls();
    getSearch().requestSearch({ url });
  }
  setPreview(false);
});
$("#f-author").addEventListener("input", (event) => {
  if (event.isComposing) return;
  const value = event.target.value.trim();
  if (staged) {
    staged.author = value;
    scheduleDrawerCount();
  } else scheduleAuthorPreview(value);
});
$("#f-author").addEventListener("compositionstart", () => cancelPendingAuthor());
$("#f-author").addEventListener("compositionend", (event) => {
  const value = event.target.value.trim();
  if (staged) updateFilter("author", value);
  else scheduleAuthorPreview(value);
});
$("#f-unread").onchange = (event) => updateFilter("unread", event.target.checked);
$("#f-noted").onchange = (event) => updateFilter("noted", event.target.checked);
$("#clear-filters-btn").onclick = clearFilters;
$("#drawer-clear").onclick = clearFilters;

function placeFilters() {
  if (!narrow.matches && $("#filter-dialog").open) $("#filter-dialog").close();
  $(narrow.matches ? "#drawer-slot" : "#filters-slot").append(facetSection);
  updateFiltersVisibility();
}
function scheduleDrawerCount() {
  clearTimeout(drawerTimer);
  const version = ++drawerVersion;
  $("#drawer-apply").textContent = "查看结果";
  drawerTimer = setTimeout(async () => {
    try {
      const { count, facets } = await corpus("count", { filters: getSearch().corpusFilters({ ...getSearch().queryState(), ...staged }, state.unread && staged.unread ? getSearch().successfulSearch?.readIds : undefined, state.noted && staged.noted ? getSearch().successfulSearch?.notes : undefined), keys: catalog.searchKeys() });
      if (version === drawerVersion && staged) {
        $("#drawer-apply").textContent = `查看 ${fmt(count)} 篇结果`;
        drawerFacets = facets;
        syncFacetGroups();
      }
    } catch { /* Applying filters remains available if the count fails. */ }
  }, 180);
}
$("#filter-btn").onclick = (event) => {
  if (!narrow.matches) {
    toggleRail();
    return;
  }
  cancelPendingAuthor();
  staged = takeFilters();
  // Typed-but-unapplied author text is what the drawer shows, so the
  // staged count and the apply action must both speak for it.
  staged.author = $("#f-author").value.trim();
  syncFilterControls();
  openDialog($("#filter-dialog"), event.currentTarget);
  updateFiltersVisibility();
  scheduleDrawerCount();
};
$("#drawer-apply").onclick = () => {
  if (!staged) return;
  staged.author = $("#f-author").value.trim();
  Object.assign(state, staged);
  $("#filter-dialog").close();
  getSearch().requestSearch({ url: "push" });
};
$("#filter-dialog").addEventListener("close", () => {
  if ($("#filter-dialog").open) return;
  staged = null;
  drawerFacets = null;
  clearTimeout(drawerTimer);
  drawerVersion++;
  syncFilterControls();
  updateFiltersVisibility();
});
narrow.addEventListener("change", placeFilters);
placeFilters();
function placePerPageControl() {
  const field = $("#per-page-field");
  const menu = $("#results-menu .popover");
  if (narrow.matches) menu.prepend(field);
  else $(".result-controls").insertBefore(field, $("#results-menu"));
}
function placeRangeAction() {
  const action = $("#search-all-loaded");
  const menu = $("#results-menu .popover");
  if (narrow.matches) menu.append(action);
  else $(".result-navigation").insertBefore(action, $("#pager-top"));
}
narrow.addEventListener("change", placePerPageControl);
narrow.addEventListener("change", placeRangeAction);
narrow.addEventListener("change", updateCatalogView);
placePerPageControl();
placeRangeAction();
if (window.visualViewport) {
  const updateViewport = () => document.documentElement.style.setProperty("--viewport-height", `${visualViewport.height}px`);
  window.visualViewport.addEventListener("resize", updateViewport);
  updateViewport();
}


  return Object.freeze({
    emptyFilters,
    takeFilters,
    effectiveFilters,
    facetEntries,
    applyFacetCounts,
    syncFacetGroups,
    updateFiltersVisibility,
    toggleRail,
    syncFilterControls,
    updateFilter,
    toggleFacetValue,
    clearFilters,
    clearPendingAuthor: cancelPendingAuthor,
    placeFilters,
    scheduleDrawerCount,
    placePerPageControl,
    placeRangeAction,
    get staged() { return staged; },
    set staged(value) { staged = value; },
    fixture: Object.freeze({
      get staged() { return staged; }, set staged(value) { staged = value; },
      get sidebarCollapsed() { return sidebarCollapsed; }, set sidebarCollapsed(value) { sidebarCollapsed = value; },
      get drawerVersion() { return drawerVersion; }, set drawerVersion(value) { drawerVersion = value; },
      get drawerTimer() { return drawerTimer; }, set drawerTimer(value) { drawerTimer = value; },
    }),
  });
}

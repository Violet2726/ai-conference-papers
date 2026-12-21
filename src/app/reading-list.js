import { $, $$, announce, enableLocalScroll, fmt, icon, openDialog, scrollToView } from "./ui.js";
import { paperOptional, validStoredPaper } from "./storage.js";

// P1-16: the reading list stores full paper snapshots in localStorage, so it
// is capped. Measured on real shards, one snapshot averages ~1,980 bytes of
// JSON, so 500 papers are ~0.97 MB — leaving room for the 334 KB manifest
// cache and the other keys under the usual ~5 MB localStorage quota.
export const READING_LIST_LIMIT = 500;
export function canAddToReadingList(size) {
  return size < READING_LIST_LIMIT;
}
// A full list rendered at once is 500 cards (~29k DOM nodes, >100k px):
// the page pays for papers nobody has scrolled to. The list reveals one
// page at a time, like search results; the visible set itself (reader
// neighbours, exports, counts) always covers every matching paper.
export const READING_LIST_PAGE = 50;

export function createReadingList({
  store, corpus, comparison, shardForId, syncPaperActions, paintToggle,
  paperCard, getView, setView, requestSearch, openReader, isRead, getSummaryTranslation, getNotes,
  applyAppearance, settingsStatus,
}) {
  const { keys, readArray, writeArray } = store;
function samePaperSnapshot(a, b) {
  return !!a && !!b && a.id === b.id && a.year === b.year &&
    ["venue", "title", ...paperOptional].every((field) => a[field] === b[field]) &&
    a.authors.length === b.authors.length && a.authors.every((author, index) => author === b.authors[index]);
}
function currentStoredReadingList() {
  return new Map(readArray(keys.list, validStoredPaper).map((paper) => {
    const current = readingList.get(paper.id);
    return [paper.id, samePaperSnapshot(current, paper) ? current : paper];
  }));
}
let readingList = new Map(readArray(keys.list, validStoredPaper).map((paper) => [paper.id, paper]));
// The committed text readingList was derived from. A toggle re-reads
// storage under the lock to merge another tab's write, but when the
// committed text is byte-identical to the one this state came from,
// re-parsing and re-validating hundreds of snapshots (and comparing
// each against the held copy) only rebuilds the same map. Any real
// remote change alters the text and takes the full path.
let readingListRaw = store.get(keys.list);
// The fallback intent overlay exists only when Web Locks are unavailable.
const pendingReadingListChanges = new Map();
let pendingReadingListClear = false;
function saveReadingList() {
  const persisted = writeArray(keys.list, [...readingList.values()]);
  readingListRaw = store.get(keys.list);
  syncPaperActions();
  renderReadingList();
  return persisted;
}
async function refreshReadingListForShard(key) {
  const ids = [...new Set([...readingList.keys(), ...comparison.ids()])].filter((id) => shardForId(id)?.key === key);
  if (!ids.length) return;
  const current = await Promise.all(ids.map(async (id) => {
    try { return await corpus("paper", { id }); }
    catch { return null; }
  }));
  const updates = current.filter((paper) => paper &&
    ((readingList.has(paper.id) && JSON.stringify(readingList.get(paper.id)) !== JSON.stringify(paper)) ||
      (comparison.has(paper.id) && JSON.stringify(comparison.get(paper.id)) !== JSON.stringify(paper))));
  if (!updates.length) return;
  const listUpdates = updates.filter((paper) => readingList.has(paper.id));
  const compareUpdates = updates.filter((paper) => comparison.has(paper.id));
  let saved = true;
  if (listUpdates.length) saved = await updateReadingList(() => {
    // The Worker read is asynchronous; apply metadata only to current members.
    for (const paper of listUpdates) {
      if (!readingList.has(paper.id)) continue;
      if (!navigator.locks) pendingReadingListChanges.set(paper.id, paper);
      readingList.set(paper.id, paper);
    }
  });
  comparison.refresh(compareUpdates);
  if (compareUpdates.length) {
    syncPaperActions();
    comparison.renderTray();
    if ($("#compare-modal").open) comparison.render();
  }
  if (!saved) for (const paper of listUpdates) {
    if (pendingReadingListChanges.get(paper.id) === paper) pendingReadingListChanges.delete(paper.id);
  }
}
function reapplyPendingAdd(target, id, paper) {
  // A pending add re-applied after another tab filled the list must be
  // dropped, not pushed over the cap: the add was already announced as
  // saved when it was recorded, so dropping it silently would lose a
  // paper the user believes is saved.
  if (target.has(id)) { target.set(id, paper); return true; }
  if (!canAddToReadingList(target.size)) {
    pendingReadingListChanges.delete(id);
    announce(`阅读清单已满（${fmt(READING_LIST_LIMIT)} 篇），一篇收藏未能保存，请先移除一些论文再收藏。`, "error");
    return false;
  }
  target.set(id, paper);
  return true;
}
function applyPendingReadingListChanges() {
  if (pendingReadingListClear) readingList.clear();
  for (const [id, paper] of pendingReadingListChanges) {
    if (paper === null) readingList.delete(id);
    else reapplyPendingAdd(readingList, id, paper);
  }
}
async function updateReadingList(change) {
  const update = async () => {
    if (!store.isTemporary(keys.list)) {
      // An unchanged list still needs its cached unreadable entries on write.
      const { available, value } = store.readPersisted(keys.list);
      if (available && value !== readingListRaw) {
        store.forget(keys.list);
        readingList = currentStoredReadingList();
        readingListRaw = store.get(keys.list);
      }
    }
    change();
    if (!navigator.locks) applyPendingReadingListChanges();
    const saved = saveReadingList();
    if (saved && navigator.locks) {
      pendingReadingListChanges.clear();
      pendingReadingListClear = false;
      // Firefox commits the localStorage snapshot at the task boundary.
      // Keep the lock until this write is visible to the next writer.
      await new Promise((resolve) => setTimeout(resolve, 0));
    } else if (saved) {
      const committed = new Map(readingList);
      for (const [id, paper] of pendingReadingListChanges) {
        if ((paper === null && !committed.has(id)) ||
            (paper && JSON.stringify(committed.get(id)) === JSON.stringify(paper))) pendingReadingListChanges.delete(id);
      }
      if (!committed.size) pendingReadingListClear = false;
    }
    return saved;
  };
  if (navigator.locks) {
    try { return await navigator.locks.request(keys.list, update); }
    catch {
      announce("无法更新阅读清单，请重试。", "error");
      return false;
    }
  }
  return update();
}
// A saved note keeps its paper: writing about a paper is the strongest
// "keep this" signal, and the note editor promises the paper can be
// found again in the list by its note. Ensure membership under the
// same lock and cap as a manual save; the caller speaks for the
// outcome (added / already there / list full) in its own status line.
async function ensureInList(paper) {
  if (readingList.has(paper.id)) return { present: true, added: false };
  let refused = false;
  const saved = await updateReadingList(() => {
    if (readingList.has(paper.id)) return;
    if (!canAddToReadingList(readingList.size)) { refused = true; return; }
    readingList.set(paper.id, paper);
    if (!navigator.locks) pendingReadingListChanges.set(paper.id, paper);
  });
  const present = readingList.has(paper.id);
  return { present, added: present && saved && !refused, refused };
}
async function toggleList(paper) {
  const active = document.activeElement;
  const fromList = $("#reading-list").contains(active);
  const near = active?.closest(".card")?.nextElementSibling || active?.closest(".card")?.previousElementSibling;
  const add = !readingList.has(paper.id);
  let refused = false;
  const saved = await updateReadingList(() => {
    // The cap is checked here, under the lock and after re-reading storage,
    // so two concurrent adds at 499 cannot both pass: the second sees 500
    // and is refused. Checking before the lock let both through (501).
    if (add && !canAddToReadingList(readingList.size)) { refused = true; return; }
    if (add) readingList.set(paper.id, paper);
    else readingList.delete(paper.id);
    if (!navigator.locks) pendingReadingListChanges.set(paper.id, add ? paper : null);
  });
  if (refused) {
    // Refuse rather than evict: silently dropping a saved paper would
    // destroy user data. Removing a paper or letting the list drop below
    // the cap re-enables adding; a list already over the cap (saved before
    // the cap existed) stays readable and removable.
    announce(`阅读清单已满（${fmt(READING_LIST_LIMIT)} 篇），请先移除一些论文再收藏。`, "error");
    return;
  }
  if (saved) announce(add ? "已加入阅读清单" : "已从阅读清单移除");
  if (fromList && !active.isConnected) {
    const target = near && $$("#reading-list .card").find((card) => card.dataset.id === near.dataset.id);
    (target?.querySelector("[data-list]") || $("#list-title")).focus({ preventScroll: true });
  }
}

function readingListPapers() {
  // This is the single newest-added-first order for list, navigation and exports.
  return [...readingList.values()].reverse();
}
// In-list filter: a saved list can hold 500 papers, and scrolling is not
// finding. The filter narrows what is shown, what the reader steps through
// and what an export contains — always the same visible set, in list order.
// It is session state only; the stored list is never touched by filtering.
let listFilter = "";
let listFilterAnnounce = null;
let listReveal = READING_LIST_PAGE;
// Unread-only triage, mirroring the search filter: the unread set is frozen
// when the toggle turns on, so a paper read during the session stays in
// place (marked 已读) instead of vanishing from the list, the reader
// sequence and the export count mid-task. Papers saved after the toggle
// turned on were not in the frozen snapshot and join by their live state.
let listUnreadOnly = false;
let listUnreadSnapshot = null;
function setListUnreadOnly(on) {
  listReveal = READING_LIST_PAGE;
  listUnreadOnly = on;
  listUnreadSnapshot = on ? {
    known: new Set(readingList.keys()),
    unread: new Set([...readingList.keys()].filter((id) => !isRead(id))),
  } : null;
  renderReadingList();
  if (on) announce(`只看未读：显示 ${fmt(visiblePapers().length)} 篇，共 ${fmt(readingList.size)} 篇。`);
}
const inUnreadSet = (id) => !listUnreadOnly || listUnreadSnapshot.unread.has(id) ||
  (!listUnreadSnapshot.known.has(id) && !isRead(id));
// Noted-only triage: papers carrying the researcher's own note, read live
// from the notes store.
let listNotedOnly = false;
const notedIds = () => new Set((getNotes?.() || []).map((entry) => entry.id));
function setListNotedOnly(on) {
  listReveal = READING_LIST_PAGE;
  listNotedOnly = on;
  renderReadingList();
  if (on) announce(`只看有笔记：显示 ${fmt(visiblePapers().length)} 篇，共 ${fmt(readingList.size)} 篇。`);
}
// 已译 uses the same full-fingerprint validity as the card mark and
// the reader (summary-cache get): an abstract correction invalidates
// the entry everywhere, not just in the reader. Validation is async,
// so the count paints from the last verified set and re-renders when
// a fresh verification lands.
let verifiedTranslated = new Set();
let verifyRevision = 0;
// Verification depends only on the saved snapshots and the translation
// cache. Renders also happen for filter keystrokes, read marks and
// note edits, none of which can change the 已译 set; re-asking the
// cache about every saved paper on each of those was hundreds of
// async lookups per keystroke. Re-verify only when the snapshot
// sequence changes or a translation event says the cache moved
// (save/clear/sync/load all dispatch one).
let verifiedPapers = null;
let translationsDirty = true;
async function verifyTranslated() {
  const papers = [...readingList.values()];
  if (!translationsDirty && verifiedPapers &&
      papers.length === verifiedPapers.length &&
      papers.every((paper, index) => paper === verifiedPapers[index])) return;
  translationsDirty = false;
  verifiedPapers = papers;
  const revision = ++verifyRevision;
  const results = await Promise.all(papers.map(async (paper) => {
    try {
      const entry = await getSummaryTranslation?.(paper);
      return entry && !entry.stale && entry.title ? paper.id : null;
    } catch { return null; }
  }));
  if (revision !== verifyRevision) return;
  const next = new Set(results.filter(Boolean));
  if (next.size !== verifiedTranslated.size || [...next].some((id) => !verifiedTranslated.has(id))) {
    verifiedTranslated = next;
    renderReadingList();
  }
}
function resetListFilters() {
  listReveal = READING_LIST_PAGE;
  listFilter = "";
  $("#list-filter-input").value = "";
  listUnreadOnly = false;
  listUnreadSnapshot = null;
  $("#list-unread").checked = false;
  listNotedOnly = false;
  $("#list-noted").checked = false;
}
document.addEventListener("acp:notes-changed", () => { if (listNotedOnly) renderReadingList(); });
// A paper read (or a clear) in another tab changes unread counts and
// the only-unread set here; re-render rather than judging by stale marks.
document.addEventListener("acp:read-changed", () => renderReadingList());
// Translation save/clear/prune/sync changes the 已译 count and marks.
for (const event of ["acp:summary-translation-ready", "acp:summary-translations-cleared",
  "acp:summary-translations-synced"]) {
  document.addEventListener(event, () => { translationsDirty = true; renderReadingList(); });
}
const foldText = (value) => String(value ?? "").normalize("NFKC").normalize("NFD")
  .replace(/\p{M}/gu, "").replace(/[\\${}]/g, " ").toLowerCase();
// The folded haystack is a pure function of the snapshot fields and
// the note text; typing re-folded all 500 papers per keystroke.
// Memoize per paper object, revalidating every input field so a
// corrected snapshot or an edited note always re-folds.
const foldedHaystacks = new WeakMap();
function foldedHaystack(paper, noteText) {
  const fields = [paper.title, paper.authors, paper.venue, paper.year,
    paper.track, paper.topic, paper.presentation];
  const held = foldedHaystacks.get(paper);
  if (held && held.note === noteText &&
      fields.every((field, index) => field === held.fields[index])) return held.text;
  const text = foldText([paper.title, noteText, paper.authors.join(" "), paper.venue,
    paper.year, paper.track, paper.topic, paper.presentation].filter(Boolean).join(" "));
  foldedHaystacks.set(paper, { note: noteText, fields, text });
  return text;
}
function visiblePapers() {
  const terms = foldText(listFilter).split(/\s+/).filter(Boolean);
  const noted = listNotedOnly ? notedIds() : null;
  const papers = readingListPapers().filter((paper) =>
    inUnreadSet(paper.id) && (!noted || noted.has(paper.id)));
  if (!terms.length) return papers;
  const noteTexts = new Map((getNotes?.() || []).map((entry) => [entry.id, entry.text]));
  return papers.filter((paper) => {
    const haystack = foldedHaystack(paper, noteTexts.get(paper.id));
    return terms.every((term) => haystack.includes(term));
  });
}
function setListFilter(value) {
  listReveal = READING_LIST_PAGE;
  listFilter = value;
  renderReadingList();
  clearTimeout(listFilterAnnounce);
  listFilterAnnounce = setTimeout(() => {
    if (listFilter.trim()) announce(`筛选显示 ${fmt(visiblePapers().length)} 篇，共 ${fmt(readingList.size)} 篇。`);
  }, 600);
}
function renderReadingList() {
  if (!readingList.size && (listFilter || listUnreadOnly || listNotedOnly)) resetListFilters();
  const visible = visiblePapers();
  const filtering = !!listFilter.trim() || listUnreadOnly || listNotedOnly;
  const unreadCount = [...readingList.keys()].filter((id) => !isRead(id)).length;
  void verifyTranslated();
  const translatedCount = [...readingList.keys()].filter((id) => verifiedTranslated.has(id)).length;
  const notedSet = notedIds();
  const notedCount = [...readingList.keys()].filter((id) => notedSet.has(id)).length;
  $("#list-count").textContent = readingList.size;
  document.dispatchEvent(new CustomEvent("acp:reading-list-changed"));
  $("#reading-summary").textContent = `${fmt(readingList.size)} 篇论文${unreadCount < readingList.size ? ` · 未读 ${fmt(unreadCount)} 篇` : ""}${translatedCount ? ` · 已译 ${fmt(translatedCount)} 篇` : ""}${notedCount ? ` · 有笔记 ${fmt(notedCount)} 篇` : ""}${filtering ? ` · 筛选显示 ${fmt(visible.length)} 篇` : ""} · 保存在当前浏览器${readingList.size >= READING_LIST_LIMIT ? " · 已满" : ""}${store.problem ? "。"+store.problem : ""}`;
  $("#export-list-btn").disabled = visible.length === 0;
  $("#clear-list-btn").disabled = readingList.size === 0;
  $("#list-filter").hidden = readingList.size === 0;
  $("#list-filter-clear").hidden = !filtering;
  const output = $("#reading-list");
  const inListView = getView() === "list";
  const shown = Math.min(listReveal, visible.length);
  $("#list-more").hidden = shown >= visible.length;
  $("#list-more-btn").textContent = `显示更多（已显示 ${fmt(shown)} / ${fmt(visible.length)} 篇）`;
  if (!inListView) return;
  const renderVersion = String((Number(output.dataset.renderVersion) || 0) + 1);
  output.dataset.renderVersion = renderVersion;
  if (readingList.size && !visible.length) {
    output.removeAttribute("aria-busy");
    const allRead = listUnreadOnly && !listFilter.trim() && !listNotedOnly;
    const noneNoted = listNotedOnly && !listFilter.trim() && !listUnreadOnly;
    output.innerHTML = `<div class="empty-state"><span class="feature-icon">${icon("bookmark")}</span><h2>${allRead ? "清单中的论文都已读过" : noneNoted ? "清单中还没有带笔记的论文" : "没有符合筛选的论文"}</h2><p>${allRead ? "关闭「只看未读」即可查看全部收藏。" : noneNoted ? "在论文详情的「我的笔记」中记录判断后，带笔记的论文会出现在这里。" : "清单中没有同时符合当前筛选条件的论文。"}</p><button class="btn primary" type="button" id="list-filter-reset">${allRead ? "关闭只看未读" : noneNoted ? "关闭只看有笔记" : "清除筛选"}</button></div>`;
    $("#list-filter-reset").onclick = () => {
      resetListFilters();
      renderReadingList();
      $("#list-filter-input").focus();
    };
    return;
  }
  if (readingList.size) {
    const papers = visible.slice(0, shown);
    const desired = new Set(papers.map((paper) => paper.id));
    const existing = new Map($$(":scope > .card", output).map((card) => [card.dataset.id, card]));
    for (const [id, card] of existing) if (!desired.has(id)) card.remove();
    for (const paper of papers) {
      const card = existing.get(paper.id);
      if (card && card.listPaper !== paper) {
        card.remove();
        existing.delete(paper.id);
      }
    }
    for (const child of [...output.children]) if (!child.classList.contains("card")) child.remove();
    const rendered = $$(":scope > .card", output);
    if (rendered.length === papers.length && papers.every((paper, index) =>
      rendered[index].dataset.id === paper.id && rendered[index].listPaper === paper)) {
      output.removeAttribute("aria-busy");
      return;
    }
    output.setAttribute("aria-busy", "true");
    let index = 0;
    // Carry the insertion cursor across frames so later chunks append in order.
    let before = output.firstElementChild;
    // Frame-budgeted chunks, not a fixed card count: creating 40 fresh
    // cards in the filter input handler blocked the first paint (and
    // the next keystroke) for the whole batch, while reused cards are
    // nearly free and should all land at once. Budget the work, let
    // the top of the list paint, and let a newer keystroke supersede
    // the unfinished render via renderVersion.
    const renderChunk = () => {
      if (output.dataset.renderVersion !== renderVersion || getView() !== "list") return;
      const deadline = performance.now() + 12;
      while (index < papers.length) {
        const paper = papers[index++];
        let card = existing.get(paper.id);
        if (!card) {
          card = paperCard(paper, "");
          card.listPaper = paper;
          existing.set(paper.id, card);
          enableLocalScroll(card);
        }
        if (card !== before) output.insertBefore(card, before);
        before = card.nextElementSibling;
        if (index < papers.length && performance.now() >= deadline) break;
      }
      if (index < papers.length) requestAnimationFrame(renderChunk);
      else output.removeAttribute("aria-busy");
    };
    renderChunk();
    return;
  }
  output.removeAttribute("aria-busy");
  output.innerHTML = `<div class="empty-state"><span class="feature-icon">${icon("bookmark")}</span><h2>阅读清单是空的</h2><p>在检索结果或论文详情中选择「收藏」，即可留待稍后阅读。</p><button class="btn primary" type="button" id="go-search">检索论文</button></div>`;
  $("#go-search").onclick = () => { setView("search", { push: true, focus: true }); requestSearch({ reset: false }); };
}
$("#list-more-btn").onclick = () => {
  const before = Math.min(listReveal, visiblePapers().length);
  listReveal += READING_LIST_PAGE;
  renderReadingList();
  const total = visiblePapers().length;
  const shown = Math.min(listReveal, total);
  announce(`已显示 ${fmt(shown)} / ${fmt(total)} 篇。`);
  // The button disappears with the last page; land focus on the first
  // newly revealed paper instead of dropping it to the page body.
  if (shown >= total) {
    const land = () => {
      if (getView() !== "list") return;
      const card = $$("#reading-list .card")[before];
      if (!card) { requestAnimationFrame(land); return; }
      card.querySelector("[data-detail]")?.focus({ preventScroll: true });
      card.scrollIntoView({ block: "nearest" });
    };
    requestAnimationFrame(land);
  }
};
$("#list-filter-input").addEventListener("input", (event) => setListFilter(event.target.value));
$("#list-filter-input").addEventListener("keydown", (event) => {
  if (event.key === "Escape" && event.target.value) {
    event.stopPropagation();
    event.target.value = "";
    setListFilter("");
  }
});
$("#list-filter-clear").onclick = () => {
  resetListFilters();
  renderReadingList();
  $("#list-filter-input").focus();
};
$("#list-unread").onchange = (event) => setListUnreadOnly(event.target.checked);
$("#list-noted").onchange = (event) => setListNotedOnly(event.target.checked);
$("#clear-list-btn").onclick = (event) => {
  $("#clear-list-description").textContent = `将移除清单中的全部 ${fmt(readingList.size)} 篇论文${listFilter.trim() || listUnreadOnly || listNotedOnly ? "（包括当前筛选未显示的论文）" : ""}。笔记不会被删除。`;
  openDialog($("#clear-list-dialog"), event.currentTarget);
};
$("#confirm-clear-list").onclick = async () => {
  $("#clear-list-dialog").close();
  const saved = await updateReadingList(() => {
    if (!navigator.locks) {
      pendingReadingListClear = true;
      pendingReadingListChanges.clear();
    }
    readingList.clear();
  });
  if (saved) announce("阅读清单已清空");
};
function computeStorageChanges(event) {
  // Which list entries the other tab changed, by diffing the event's own
  // old/new values. Empty when the event is not a list write, the values
  // are identical, or either side is malformed.
  const storageChanges = new Map();
  let changedRemotely = new Set();
  if (event.key === keys.list && event.oldValue !== event.newValue) {
    try {
      const before = new Map(JSON.parse(event.oldValue || "[]").filter(validStoredPaper).map((paper) => [paper.id, paper]));
      const after = new Map(JSON.parse(event.newValue || "[]").filter(validStoredPaper).map((paper) => [paper.id, paper]));
      changedRemotely = new Set([...before.keys(), ...after.keys()].filter((id) =>
        JSON.stringify(before.get(id) ?? null) !== JSON.stringify(after.get(id) ?? null)));
      for (const id of changedRemotely) storageChanges.set(id, after.get(id) ?? null);
    } catch { /* malformed external values remain subject to the storage validator */ }
  }
  return { changedRemotely, storageChanges };
}
function applyStorageChanges(incoming, storageChanges) {
  let repair = false;
  for (const [id, paper] of storageChanges) {
    if (paper === null) {
      if (incoming.delete(id)) repair = true;
    } else if (JSON.stringify(incoming.get(id) ?? null) !== JSON.stringify(paper)) {
      incoming.set(id, paper);
      repair = true;
    }
  }
  return repair;
}
function mergePendingChanges(incoming, changedRemotely) {
  // A storage event supersedes a pending clear: drop it either way.
  pendingReadingListClear = false;
  let repair = false;
  for (const [id, paper] of [...pendingReadingListChanges]) {
    const current = incoming.get(id);
    if (changedRemotely.has(id)) {
      pendingReadingListChanges.delete(id);
      continue;
    }
    if (paper === null) {
      if (!current) pendingReadingListChanges.delete(id);
      else { incoming.delete(id); repair = true; }
    } else if (current && JSON.stringify(current) === JSON.stringify(paper)) {
      pendingReadingListChanges.delete(id);
    } else {
      // The last storage write wins for a same-ID conflict. Keep a local
      // pending operation only when another tab's snapshot omitted it.
      if (!current) { if (reapplyPendingAdd(incoming, id, paper)) repair = true; }
      else pendingReadingListChanges.delete(id);
    }
  }
  return repair;
}
function reconcileReadingListFromStorage(event) {
  // A queued storage event can carry an older newValue than the current
  // storage area. Always reconcile against the last committed value.
  store.forget(keys.list);
  const incoming = currentStoredReadingList();
  readingListRaw = store.get(keys.list);
  // Locked writers already serialize the whole list. Replaying an old
  // event delta over the committed value can resurrect a removed paper.
  if (navigator.locks) {
    readingList = incoming;
    syncPaperActions();
    renderReadingList();
    return;
  }
  const { changedRemotely, storageChanges } = computeStorageChanges(event);
  const repairFromStorage = applyStorageChanges(incoming, storageChanges);
  const repairFromPending = mergePendingChanges(incoming, changedRemotely);
  readingList = incoming;
  syncPaperActions();
  renderReadingList();
  if (repairFromStorage || repairFromPending) updateReadingList(() => {
    for (const [id, paper] of storageChanges) {
      if (paper === null) readingList.delete(id);
      else readingList.set(id, paper);
    }
  });
}
window.addEventListener("storage", (event) => {
  if (event.key && !Object.values(keys).includes(event.key)) return;
  if (event.key && store.isTemporary(event.key)) return;
  if (event.key) store.forget(event.key);
  else store.forgetAll();
  if (!event.key || event.key === keys.list) reconcileReadingListFromStorage(event);
  applyAppearance();
  if ($("#settings-dialog").open) settingsStatus();
  // The history dropdown is search's surface: it re-renders itself on
  // collection changes instead of being closed out from under the
  // reader whenever another tab writes anything.
});


  return Object.freeze({
    has: (id) => readingList.has(id),
    get: (id) => readingList.get(id),
    size: () => readingList.size,
    values: () => [...readingList.values()],
    papers: readingListPapers,
    visiblePapers,
    filterLabel: () => {
      const parts = [listFilter.trim() ? `符合筛选「${listFilter.trim()}」` : "",
        listUnreadOnly ? "未读" : "", listNotedOnly ? "有笔记" : ""].filter(Boolean);
      return parts.join("且");
    },
    render: renderReadingList,
    // Entering the list starts from the first page again; renders while
    // already here (removals, cross-tab sync) keep the revealed depth.
    resetReveal: () => { listReveal = READING_LIST_PAGE; },
    toggle: toggleList,
    ensure: ensureInList,
    save: saveReadingList,
    refreshForShard: refreshReadingListForShard,
    update: updateReadingList,
    applyPending: applyPendingReadingListChanges,
    validStoredPaper,
    samePaperSnapshot,
    currentStoredReadingList,
    fixture: Object.freeze({
      get selected() { return readingList; },
      set selected(value) { readingList = value; },
      get pendingChanges() { return pendingReadingListChanges; },
      set pendingChanges(value) { pendingReadingListChanges = value; },
      get pendingClear() { return pendingReadingListClear; },
      set pendingClear(value) { pendingReadingListClear = value; },
    }),
  });
}

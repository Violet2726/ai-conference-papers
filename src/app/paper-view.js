import { parsePaperId } from "../corpus.js";
import { bibtex, cleanLatex, escapeHTML as esc, highlight, renderRichText, ris } from "../paper-format.js";
import { $, $$, announce, closeDialog, enableLocalScroll, fmt, hasModalBelow, icon, makeButton, openDialog, plainClick, setDialogPane, wide, restoreDialogFocus, scrollToView } from "./ui.js";
import { displayCategoryValue, externalLink, metadata, sourceLinks } from "./paper-sources.js";

function readerSelectionOffsets(root) {
  const selection = window.getSelection();
  if (!selection?.rangeCount || !root || !root.contains(selection.anchorNode) || !root.contains(selection.focusNode)) return null;
  const range = selection.getRangeAt(0);
  const start = document.createRange();
  const end = document.createRange();
  start.selectNodeContents(root);
  end.selectNodeContents(root);
  start.setEnd(range.startContainer, range.startOffset);
  end.setEnd(range.endContainer, range.endOffset);
  return { start: start.toString().length, end: end.toString().length };
}

function readerTextPoint(root, offset) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let remaining = offset;
  let node;
  let last = null;
  while ((node = walker.nextNode())) {
    last = node;
    const length = node.textContent.length;
    if (remaining <= length) return [node, remaining];
    remaining -= length;
  }
  return last ? [last, last.textContent.length] : null;
}

function restoreReaderSelection(root, offsets) {
  if (!root || !offsets) return;
  const start = readerTextPoint(root, offsets.start);
  const end = readerTextPoint(root, offsets.end);
  if (!start || !end) return;
  try {
    const range = document.createRange();
    range.setStart(start[0], start[1]);
    range.setEnd(end[0], end[1]);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  } catch { /* content may have changed while a paper refresh was in flight */ }
}

export function createPaperViews({
  corpus, state, getView, getScope, queryState, corpusFilters, searchKeys, stateUrl,
  requestSearch, syncFilterControls, syncDocumentTitle, setView,
  getLastPage, getSuccessfulSearch, getStaleSearch, followReaderPosition,
  getManifest, getManifestLoading, getManifestError, getLoaded, getBatch, getFailedLoads,
  setPendingReaderClose, getLibrary, comparison, exporter, paintToggle,
  retryFailedLoads, startBatch, loadManifest, shardLabel, shardForId,
  getReaderFocus, setReaderFocus,
  getReaderPosition, setReaderPosition,
  getSummaryTranslation, getAbstractLang, setAbstractLang, recordViewed, isRead,
  getNote, setNote, setNoteSync,
}) {
  let rowNumber = 0;
  const readerUiState = new Map();
  function saveReaderUiState(id, value) {
    readerUiState.delete(id);
    readerUiState.set(id, value);
    while (readerUiState.size > 100) readerUiState.delete(readerUiState.keys().next().value);
  }
function localPaperLink(paper, q = "") {
  return `<a data-detail="${esc(paper.id)}" href="#paper=${encodeURIComponent(paper.id)}">${renderRichText(paper.title, q, false, 0, "title")}</a>`;
}
// 337 authors would bury the abstract (focus mode included): past the
// limit the reader line collapses behind a toggle; cards keep the tail.
const READER_AUTHOR_LIMIT = 12;
function authorLine(paper, limit, expandable = false) {
  const line = document.createElement("div");
  line.className = "authors";
  const total = paper.authors.length;
  let expanded = expandable && !!readerUiState.get(paper.id)?.authorsExpanded;
  const paint = () => {
    line.replaceChildren();
    paper.authors.slice(0, expanded ? total : limit).forEach((author, index) => {
      if (index) line.append(", ");
      line.append(makeButton(author, () => findAuthor(author), "author-link"));
    });
    if (total <= limit) return;
    if (!expandable) { line.append(` 等 ${total} 位作者`); return; }
    const toggle = makeButton(expanded ? "收起作者" : `等 ${total} 位作者 · 显示全部`, () => {
      expanded = !expanded;
      saveReaderUiState(paper.id, { ...readerUiState.get(paper.id), authorsExpanded: expanded });
      paint();
      line.querySelector("[data-authors-toggle]")?.focus({ preventScroll: true });
    }, "author-link authors-toggle");
    toggle.dataset.authorsToggle = "";
    toggle.setAttribute("aria-expanded", String(expanded));
    line.append(", ", toggle);
  };
  paint();
  return line;
}
function findAuthor(author) {
  if (readerId !== null) {
    // Ordinary navigation: the author search stacks on the reader chain,
    // so Back returns to the paper being read. The close handler must not
    // traverse the chain away underneath the new entry.
    readerCloseForNavigation = true;
    // No return landing: the author search below takes focus itself,
    // and a native restore to the opening card would be a spurious
    // intermediate jump on the way there.
    closeDialog($("#modal"), { target: null });
  }
  setView("search", { focus: true });
  // setView only focuses on a view change; from the search view the
  // author search still starts at its title, where the scroll goes.
  $("#search-title")?.focus({ preventScroll: true });
  state.author = author;
  syncFilterControls();
  // The pushed search entry must not inherit the reader's #paper= hash:
  // Forward into it would reopen the paper instead of the search.
  requestSearch({ url: "push", hash: "" });
  scrollToView($("#search-title"));
}
// Card controls in DOM order: the title link is the only Tab stop, the
// rest are reached with Left/Right (app.js). Abstract content links and
// popover links are not card controls; they keep their natural Tab order.
const CARD_CONTROL_SELECTOR = ".paper-title a, .author-link, .abstract-toggle, .card-actions > .row > a, [data-list], [data-compare], .action-menu > summary";
function cardControls(card) {
  return $$(CARD_CONTROL_SELECTOR, card);
}
function paintRead(card) {
  card.classList.add("read");
  const meta = $(".paper-meta", card);
  if (meta && !$(".read-mark", meta)) {
    const mark = document.createElement("span");
    mark.className = "read-mark";
    mark.textContent = "已读";
    meta.prepend(mark);
  }
}
function unpaintRead(card) {
  card.classList.remove("read");
  $(".read-mark", card)?.remove();
}
// The paper open in the reader is the list's current selection, marked
// on every rendered copy (results, reading list) for as long as the
// reader is open. Read state alone cannot carry this: it only recedes,
// so after prev/next inside the reader the current paper was
// indistinguishable from the ones already passed, and often below the
// fold entirely once the docked pane reflowed the stream narrower.
function paintCurrentCards() {
  for (const card of $$(".card[data-id]")) {
    const current = readerId !== null && card.dataset.id === readerId;
    card.classList.toggle("is-current", current);
    if (current) card.setAttribute("aria-current", "true");
    else card.removeAttribute("aria-current");
  }
}
function currentCard() {
  return $$(".card[data-id]").find((card) =>
    card.dataset.id === readerId && card.getClientRects().length);
}
// Keep the current paper in view in the stream. A click-open leaves a
// partially visible card where the researcher put it; only a card the
// pane reflow pushed wholly off-screen is brought back. Peeking and
// prev/next navigation are scanning acts, so a partially clipped card
// is revealed whole there.
function revealCurrentCard({ revealPartial = false } = {}) {
  const card = currentCard();
  if (!card) return;
  const rect = card.getBoundingClientRect();
  const outside = rect.bottom < 0 || rect.top > innerHeight;
  const partial = rect.top < 0 || rect.bottom > innerHeight;
  if (outside || (revealPartial && partial))
    card.scrollIntoView({ block: "nearest", behavior: "instant" });
}
// A cached translation puts its Chinese title + 已译 mark on every card,
// so triage uses the language the reader already paid to produce.
function paintTranslated(card, translation) {
  unpaintTranslated(card);
  if (!translation?.title) return;
  const line = document.createElement("p");
  line.className = "card-title-translation";
  line.lang = "zh-CN";
  line.innerHTML = renderRichText(translation.title, "", false);
  $(".paper-title", card)?.after(line);
  const meta = $(".paper-meta", card);
  if (meta) {
    const mark = document.createElement("span");
    mark.className = "translated-mark";
    mark.textContent = "已译";
    const read = $(".read-mark", meta);
    if (read) read.after(mark);
    else meta.prepend(mark);
  }
}
function unpaintTranslated(card) {
  $(".card-title-translation", card)?.remove();
  $(".translated-mark", card)?.remove();
}
// The card shows the note mark + opening for triage; full text lives
// in the reader's note editor.
function paintNote(card, text) {
  unpaintNote(card);
  if (!text?.trim()) return;
  const line = document.createElement("p");
  line.className = "card-note";
  line.textContent = text.replace(/\s+/g, " ").trim();
  $(".card-actions", card)?.before(line);
  const meta = $(".paper-meta", card);
  if (meta) {
    const mark = document.createElement("span");
    mark.className = "note-mark";
    mark.textContent = "笔记";
    const prior = $(".translated-mark", meta) || $(".read-mark", meta);
    if (prior) prior.after(mark);
    else meta.prepend(mark);
  }
}
function unpaintNote(card) {
  $(".card-note", card)?.remove();
  $(".note-mark", card)?.remove();
}
// Card element -> paper, so a translation synced from another tab
// repaints through the same digest-verified lookup.
const cardPapers = new WeakMap();
const cardSummaryLookupRevisions = new WeakMap();
function summaryLookupIsCurrent(revision, currentRevision, paper, currentPaper) {
  return revision === currentRevision && currentPaper === paper;
}
function lookupCardSummaryTranslation(card, paper) {
  const revision = (cardSummaryLookupRevisions.get(card) || 0) + 1;
  cardSummaryLookupRevisions.set(card, revision);
  Promise.resolve(getSummaryTranslation?.(paper))
    .then((translation) => {
      if (summaryLookupIsCurrent(
        revision, cardSummaryLookupRevisions.get(card), paper, cardPapers.get(card),
      ) && card.isConnected) {
        paintTranslated(card, translation || null);
      }
    })
    .catch(() => {});
}
function invalidateCardSummaryLookup(card) {
  cardSummaryLookupRevisions.set(card, (cardSummaryLookupRevisions.get(card) || 0) + 1);
}
function paperCard(paper, q) {
  const card = document.createElement("article");
  card.className = "card";
  card.dataset.id = paper.id;
  cardPapers.set(card, paper);
  const id = `abstract-${++rowNumber}`;
  const opened = comparison.isAbstractExpanded(paper.id);
  const links = sourceLinks(paper);
  const pdf = links.find(([label]) => label === "PDF");
  const extra = links.filter(([label]) => label !== "PDF");
  card.innerHTML = `<h2 class="paper-title" lang="en">${localPaperLink(paper, q)}</h2>
    <div class="paper-meta">${metadata(paper)}</div>
    ${paper.abstract ? `<div id="${id}" class="paper-abstract${opened ? " expanded" : ""}" lang="en">${renderRichText(paper.abstract, q, opened, 0, "abstract")}</div>` : ""}
    <div class="card-actions">
      <div class="row">${paper.abstract ? `<button class="text-btn abstract-toggle" type="button" aria-expanded="${opened}" aria-controls="${id}" aria-label="${opened ? "收起摘要" : "展开摘要"}：${esc(cleanLatex(paper.title))}">${opened ? "收起摘要" : "展开摘要"}${icon("down", true)}</button>` : ""}
        ${pdf ? externalLink(...pdf) : ""}
      </div>
      <div class="row paper-tools">
        <button class="btn quiet" type="button" data-list="${esc(paper.id)}"></button>
        <button class="btn quiet" type="button" data-compare="${esc(paper.id)}"></button>
        <details class="action-menu"><summary class="icon-btn" aria-label="更多论文操作：${esc(cleanLatex(paper.title))}" title="更多论文操作">${icon("more")}</summary>
          <div class="popover menu-panel">${extra.map(([label, href]) => externalLink(label, href)).join("")}<button type="button" data-bib aria-label="复制 BibTeX：${esc(cleanLatex(paper.title))}">复制 BibTeX</button><button type="button" data-ris aria-label="复制 RIS：${esc(cleanLatex(paper.title))}">复制 RIS</button></div>
        </details>
      </div>
    </div>`;
  if (isRead(paper.id)) paintRead(card);
  // A list re-rendered while the reader is open (new search beside the
  // pane) recreates cards; the current mark is part of the card, not
  // of the render that happened to precede the open.
  if (readerId === paper.id) {
    card.classList.add("is-current");
    card.setAttribute("aria-current", "true");
  }
  paintNote(card, getNote?.(paper.id));
  if (paper.authors.length) $(".paper-title", card).after(authorLine(paper, 5));
  // Digest-verified lookup; a translation for changed source text never
  // paints. A newer lookup supersedes an earlier one for this card.
  lookupCardSummaryTranslation(card, paper);
  $("[data-detail]", card).onclick = (event) => {
    if (!plainClick(event)) return;
    event.preventDefault();
    openReader(paper.id, { from: getView(), seed: paper, origin: event.currentTarget });
  };
  const toggle = $(".abstract-toggle", card);
  if (toggle) toggle.onclick = () => {
    const nowOpen = toggle.getAttribute("aria-expanded") !== "true";
    for (const row of $$(".card").filter((element) => element.dataset.id === paper.id)) {
      const content = $(".paper-abstract", row);
      const button = $(".abstract-toggle", row);
      const search = row.closest("#results") ? getLastPage().q : "";
      content.classList.toggle("expanded", nowOpen);
      content.innerHTML = renderRichText(paper.abstract, search, nowOpen, 0, "abstract");
      // Re-evaluate on both expand and collapse: a formula that was a Tab
      // stop while expanded loses it again once the abstract is clipped.
      enableLocalScroll(content);
      button.setAttribute("aria-expanded", String(nowOpen));
      button.setAttribute("aria-label", (nowOpen ? "收起摘要：" : "展开摘要：") + cleanLatex(paper.title));
      button.innerHTML = (nowOpen ? "收起摘要" : "展开摘要") + icon("down", true);
    }
    comparison.setAbstractExpanded(paper.id, nowOpen);
  };
  const list = $("[data-list]", card), compareButton = $("[data-compare]", card);
  list.dataset.paperTitle = compareButton.dataset.paperTitle = cleanLatex(paper.title);
  paintToggle(list, getLibrary().has(paper.id), "list");
  paintToggle(compareButton, comparison.has(paper.id), "compare");
  list.onclick = () => getLibrary().toggle(paper);
  compareButton.onclick = () => comparison.toggle(paper);
  for (const [kind, formatter] of [["bib", bibtex], ["ris", ris]]) {
    $(`[data-${kind}]`, card).onclick = () => {
      const menu = $("details", card);
      menu.open = false;
      $("summary", menu).focus({ preventScroll: true });
      exporter.copyText(formatter(paper), kind === "bib" ? "BibTeX 已复制" : "RIS 已复制");
    };
  }
  // One Tab stop per card: the title link. The remaining controls are
  // reached with Left/Right inside the card; tabindex="-1" keeps them
  // focusable by script and visible to assistive tech.
  const controls = cardControls(card);
  controls[0].tabIndex = 0;
  for (const control of controls.slice(1)) control.tabIndex = -1;
  return card;
}

let readerId = null, readerPeek = false, readerFrom = "search", readerSeed = null, readerVersion = 0, readerNeighbors = {}, readerSearch = null;
// The list/comparison sequence the open reader last anchored to, so a
// change under it re-anchors once and unrelated renders stay free.
let readerSequenceKey = null;
// Which paper the result stream has already followed to its page, and
// whether a result-set change under the open reader owes it a follow.
let readerFollowedId = null, readerFollowPending = false;
let readerRenderedPaper = null, readerOrigin = null;
let readerSummaryLookupRevision = 0;
// Each paper opened in the reader is its own history entry (Back retraces
// a related chain); readerDepth counts entries above the pre-reader page,
// 0 for a deep-link root. Seeds ride in readerUiState for unloaded shards.
let readerDepth = 0;
let readerCloseForNavigation = false;
// Fragment of the pre-reader entry (#main via the skip link), if any:
// closing traverses back to it and the browser moves focus to the
// fragment target, so the return landing defers until after
// traversal instead of landing, being stolen, and landing again.
let readerReturnFragment = null;
// Reader focus mode (anthropic.com's "Enter focus mode"): chrome leaves,
// only the abstract remains; the bar keeps Close and this toggle. The
// preference persists and is re-applied on every open.
function applyReaderFocus() {
  const dialog = $("#modal");
  const on = getReaderFocus();
  if (on) dialog.dataset.focus = "true";
  else delete dialog.dataset.focus;
  const button = $("#modal-focus");
  button.setAttribute("aria-pressed", String(on));
  button.setAttribute("aria-label", on ? "退出专注阅读" : "专注阅读");
  button.setAttribute("title", on ? "退出专注阅读" : "专注阅读");
}
function toggleReaderFocus() {
  setReaderFocus(!getReaderFocus());
  applyReaderFocus();
}
// Reading place per paper (Apple Books): lastReaderScrollTop updates on
// every scroll so close saves the exact position; the timer covers the
// tab closing with the reader open. Note autosave flushes on switching
// papers, closing, blur, or pagehide — never lost to navigation.
let pendingNote = null;
let noteFlushInFlight = null;
let noteTimer = null;
// Cross-tab note state: `base` is the last stored text, `conflict` a
// different version another tab saved over this unsaved draft. Drafts
// never auto-save over conflicts; clean editors adopt the other version.
let noteBase = "";
let noteConflict = null;
// Unresolved conflicts survive leaving the paper: the draft, its base
// and the other tab's version are kept per paper and restored when the
// researcher returns, instead of being silently dropped on navigation.
const noteDrafts = new Map();
function noteStatusElement() {
  return $("[data-note-status]", $("#modal-body"));
}
// Where a noted paper can be found again, stated from actual list
// membership — never promised for a paper the list does not hold
// (removed after noting, list full, or a pagehide save). A successful
// note save ensures membership (see flushNote), so the not-in-list
// wording is the honest residue, not the normal path.
function noteHomeText(id) {
  return getLibrary().has(id)
    ? "可在阅读清单中按笔记找到这篇论文"
    : "尚未加入阅读清单，收藏后可在清单中按笔记找到";
}
function paintNoteConflict() {
  const box = $("[data-note-conflict]", $("#modal-body"));
  if (!box) return;
  box.hidden = noteConflict === null;
  if (noteConflict !== null) {
    $("[data-note-conflict-text]", box).textContent =
      noteConflict.trim() ? noteConflict : "（另一标签页已清空这篇笔记）";
    const status = noteStatusElement();
    if (status) status.textContent =
      "另一标签页已修改这篇笔记。当前草稿尚未保存，选择保留哪个版本后才会继续自动保存。";
  }
}
function enterNoteConflict(remote) {
  noteConflict = remote;
  clearTimeout(noteTimer);
  noteTimer = null;
  paintNoteConflict();
}
function paintNoteCards(id, text) {
  for (const card of $$(".card").filter((element) => element.dataset.id === id)) {
    paintNote(card, text);
  }
}
function flushNote(leaving = false) {
  clearTimeout(noteTimer);
  noteTimer = null;
  if (!pendingNote) return;
  if (noteConflict !== null) {
    if (leaving) {
      noteDrafts.set(pendingNote.id, {
        text: pendingNote.text, base: noteBase, conflict: noteConflict,
      });
      pendingNote = null;
    }
    return;
  }
  const { id, text, paper } = pendingNote;
  pendingNote = null;
  const base = noteBase;
  // Advance the base to the in-flight text now, so typing on while it
  // waits for the lock flushes against it, not the stale base.
  noteBase = text;
  // Paint now; closing must not wait on the async write to unmark.
  paintNoteCards(id, text);
  const flight = { id, text, base };
  noteFlushInFlight = flight;
  Promise.resolve(setNote?.(id, text, base)).then(async (result) => {
    if (noteFlushInFlight === flight) noteFlushInFlight = null;
    if (result?.conflict) {
      if (readerRenderedPaper?.id === id && noteBase === text) noteBase = base;
      // Another tab saved first; keep the draft and let the researcher
      // choose instead of overwriting silently — in the editor if this
      // paper is still open, otherwise stashed for their return.
      if (readerRenderedPaper?.id === id) {
        pendingNote = { id, text: $("#reader-note-text", $("#modal-body"))?.value ?? text, paper };
        enterNoteConflict(result.current ?? "");
      } else {
        noteDrafts.set(id, { text, base, conflict: result.current ?? "" });
      }
      paintNoteCards(id, getNote?.(id));
      return;
    }
    if (result?.saved === false) {
      paintNoteCards(id, getNote?.(id));
      if (readerRenderedPaper?.id === id && noteBase === text) noteBase = base;
    }
    // A saved note keeps its paper in the reading list, so the status
    // promise below is true by construction. Runs even when the reader
    // has moved on; only the status line is reader-local.
    let kept = null;
    if (result?.saved !== false && text.trim() && paper) {
      kept = await getLibrary().ensure(paper).catch(() => null);
    }
    if (readerRenderedPaper?.id !== id) return;
    // Adopt unless a newer draft already advanced the base past it.
    if (result?.saved !== false && (noteBase === base || noteBase === text)) noteBase = text;
    const status = noteStatusElement();
    if (status && !pendingNote) {
      status.textContent = !text.trim()
        ? "笔记只保存在当前浏览器"
        : result?.saved === false ? "笔记未能保存，请重试"
        : kept?.added ? "已保存到本机 · 已加入阅读清单，可在清单中按笔记找到这篇论文"
        : kept?.refused ? "笔记已保存到本机 · 阅读清单已满，未能加入清单"
        : "已保存到本机 · " + noteHomeText(id);
    }
  }).catch(() => {});
}
// Closing the tab cannot wait for the cross-tab lock, and an unresolved
// conflict must not overwrite the other tab's saved version on the way
// out: the conflict warning was already shown in the editor.
window.addEventListener("pagehide", () => {
  clearTimeout(noteTimer);
  noteTimer = null;
  // Sync-write outstanding work; an in-flight write plus a newer
  // draft of the same note converge to one write of the latest text
  // against the in-flight base, never a false self-conflict.
  const flight = noteFlushInFlight;
  noteFlushInFlight = null;
  if (flight && pendingNote?.id === flight.id && noteConflict === null) {
    const { text } = pendingNote;
    pendingNote = null;
    setNoteSync?.(flight.id, text, flight.base);
    return;
  }
  if (flight) setNoteSync?.(flight.id, flight.text, flight.base);
  if (!pendingNote || noteConflict !== null) return;
  const { id, text } = pendingNote;
  pendingNote = null;
  setNoteSync?.(id, text, noteBase);
});
let lastReaderScrollTop = 0;
let readerPositionTimer = null;
function saveReaderPosition() {
  if (readerId === null) return;
  setReaderPosition(readerId, lastReaderScrollTop);
}
function paperHash() {
  const match = /^#paper=(.*)$/.exec(location.hash);
  if (!match) return null;
  try {
    const raw = decodeURIComponent(match[1]);
    // A pasted deep link may carry an uppercase venue slug; fold it to the
    // canonical ID so the reader and the URL agree on one form.
    return parsePaperId(raw)?.id || raw;
  } catch { return ""; }
}
// The reader's form follows the current viewport, not the width at
// open time: widening past the breakpoint docks the modal as the
// inspector pane, narrowing below it makes the pane modal again.
// Without this the pane's CSS vanished on shrink while the dialog
// stayed non-modal — an absolutely positioned sheet below the results
// (or covering them, page still scrolling behind) — and a modal
// opened narrow stayed modal, full-width and inert-backed, on wide
// screens. When another modal sits above the reader (translation,
// settings), conversion defers until it closes rather than jumping
// over the dialog in use.
let readerModeDeferred = false;
// Docked only when wide and no modal sits below (comparison): a pane
// under a modal is covered and inert, unreachable by pointer or keys.
const readerPane = () => wide.matches && !hasModalBelow($("#modal"));
function syncReaderMode() {
  const dialog = $("#modal");
  if (!dialog.open || readerId === null) { readerModeDeferred = false; return; }
  const focusInReader = dialog.contains(document.activeElement);
  if (!setDialogPane(dialog, readerPane())) { readerModeDeferred = true; return; }
  readerModeDeferred = false;
  if (!readerPane()) {
    // A peek keeps focus in the stream only while the pane is docked;
    // as a modal the reader owns focus, starting at the title when
    // focus was outside, as on a fresh open.
    readerPeek = false;
    if (!focusInReader)
      ($("#paper-title") || $("#modal-close"))?.focus({ preventScroll: true });
  }
}
wide.addEventListener("change", syncReaderMode);
// Close does not bubble; capture sees every dialog close, including
// the one that was deferring the reader's conversion.
document.addEventListener("close", () => {
  if (readerModeDeferred) syncReaderMode();
}, true);
function syncReaderFromHash() {
  const id = paperHash();
  // Traversal inside the open reader keeps its origin context.
  if (id !== null && (readerId !== id || !$("#modal").open))
    openReader(id, { from: $("#modal").open ? readerFrom : getView(), sync: false });
  else if (id === null && $("#modal").open) {
    // Traversal already landed; the fragment deferral no longer
    // applies and the return landing happens now.
    delete $("#modal").dataset.deferFocusRestore;
    closeDialog($("#modal"), { getView });
  }
}
function openReader(id, { from = readerFrom, seed = null, sync = true, origin, peek = false } = {}) {
  readerPeek = peek && readerPane();
  const dialog = $("#modal");
  if (!dialog.open) {
    readerSearch = getSuccessfulSearch() || getStaleSearch();
    // A #paper= hash at open is a Forward re-entry or deep link: keep
    // the fragment recorded for the chain (depth decides below).
    if (!location.hash.startsWith("#paper="))
      readerReturnFragment = location.hash ? location.hash.slice(1) : null;
  }
  // The reader body is replaced with the loading placeholder below, so a
  // previously rendered paper must not survive the reopen: refreshReader
  // short-circuits when readerRenderedPaper still matches, and that would
  // leave the placeholder on screen forever. (The close listener also
  // clears it, but the close event can land after the next open.)
  readerRenderedPaper = null;
  // Switching papers: save the old paper's place before the id changes.
  const switching = dialog.open && readerId !== null && readerId !== id;
  if (switching) { saveReaderPosition(); flushNote(true); }
  if (seed) saveReaderUiState(id, { ...readerUiState.get(id), seed });
  if (sync) {
    readerDepth = !dialog.open ? 1 : switching ? readerDepth + 1 : readerDepth;
    history[dialog.open && readerId === id ? "replaceState" : "pushState"](
      { acpReader: true, depth: readerDepth }, "",
      stateUrl(getView(), getScope(), "#paper=" + encodeURIComponent(id))
    );
  } else if (history.state?.acpReader) {
    readerDepth = history.state.depth || 0;
  } else {
    // Deep link or hand-edited hash: mark the entry for chain traversal.
    readerDepth = switching ? readerDepth + 1 : 0;
    history.replaceState({ acpReader: true, depth: readerDepth }, "", location.href);
  }
  readerFrom = from;
  readerId = id;
  readerSeed = seed;
  // Closing traverses the chain only above a pre-reader entry; only
  // then can a fragment there steal the landing (see above).
  if (readerReturnFragment && readerDepth > 0) dialog.dataset.deferFocusRestore = "true";
  else delete dialog.dataset.deferFocusRestore;
  syncDocumentTitle();
  readerNeighbors = {};
  $("#modal-prev").disabled = true;
  $("#modal-next").disabled = true;
  $("#reader-context").textContent = "论文详情";
  $("#modal-body").innerHTML = '<h2 id="paper-title" tabindex="-1">正在打开论文…</h2>';
  // Record the opener: ui.js drops its origin entry before our close
  // listener runs. In-dialog navigation passes no origin and keeps the
  // original opener; an explicit external opener (card click, peek,
  // comparison) re-anchors the return target even when the pane is
  // already open beside the results.
  if (origin) readerOrigin = origin;
  else if (!dialog.open) readerOrigin = document.activeElement;
  // Prev/next (and related-paper) navigation moves the current paper;
  // the return target moves with it, so closing lands on the paper
  // last read, not the one first opened. Only when that paper has a
  // card in a list — from comparison the opener stays authoritative:
  // the comparison modal is still open above the results at close, so
  // a results card there is inert and cannot take the landing.
  if (switching && !origin && readerFrom !== "comparison") {
    const link = $$("#results [data-detail], #reading-list [data-detail]")
      .find((candidate) => candidate.dataset.detail === id && candidate.getClientRects().length);
    if (link) readerOrigin = link;
  }
  const originList = readerOrigin?.closest?.("#results, #reading-list");
  const resultOriginId = readerOrigin?.matches?.("[data-detail]") && originList ? readerOrigin.dataset.detail : null;
  const compareOriginId = readerOrigin?.dataset?.compareReader || null;
  const resolveOrigin = resultOriginId ? () => {
    const list = getView() === "list" ? "#reading-list" : "#results";
    return $$(`${list} [data-detail]`).find((link) => link.dataset.detail === resultOriginId);
  } : compareOriginId ? () =>
    // The comparison renders desktop and mobile layouts; the title
    // the reader was opened from may be the hidden one by close.
    $$("[data-compare-reader]").find((link) =>
      link.dataset.compareReader === compareOriginId && link.getClientRects().length)
  : null;
  openDialog(dialog, readerOrigin, resolveOrigin, { pane: readerPane() });
  paintCurrentCards();
  revealCurrentCard({ revealPartial: switching || readerPeek });
  applyReaderFocus();
  // Already open in the other form (viewport crossed while a modal
  // above deferred conversion): opening a paper re-syncs the form.
  syncReaderMode();
  // renderReader restores the saved place once content is on screen.
  refreshReader();
}
$("#modal").addEventListener("close", () => {
  if ($("#modal").open) return;
  flushNote(true);
  clearTimeout(readerPositionTimer);
  readerPositionTimer = null;
  saveReaderPosition();
  readerVersion++;
  readerId = null;
  paintCurrentCards();
  readerSeed = null;
  readerRenderedPaper = null;
  readerSearch = null;
  readerFollowedId = null;
  readerFollowPending = false;
  readerNeighbors = {};
  readerSequenceKey = null;
  syncDocumentTitle();
  if (readerCloseForNavigation) {
    readerCloseForNavigation = false;
    readerDepth = 0;
    delete $("#modal").dataset.deferFocusRestore;
    return;
  }
  if (paperHash() === null) {
    delete $("#modal").dataset.deferFocusRestore;
    return;
  }
  const depth = history.state?.depth ?? readerDepth;
  const searchUrl = stateUrl(getView(), getScope(), "");
  readerDepth = 0;
  if (history.state?.acpReader && depth > 0) {
    const dialog = $("#modal");
    const previousHash = location.hash;
    dialog.dataset.deferFocusRestore = "true";
    setPendingReaderClose(searchUrl);
    // Focus already landed synchronously at close (closeDialog),
    // unless the pre-reader entry carries a fragment: traversal
    // moves focus to the fragment target, so that landing was
    // deferred (deferFocusRestore, set at open) and the target is
    // inert for the traversal so it is not announced on the way.
    // Repair only a lost landing or off-screen target; never steal
    // focus the user has since moved.
    // The pre-reader entry also predates any page the stream followed
    // to while reading; landing there would undo the follow and lose
    // the last-read paper, so the page at close is restored over it.
    const origin = readerOrigin;
    readerOrigin = null;
    let fragmentTarget = null, fragmentInert = false, fragmentTabIndex = null;
    if (readerReturnFragment) {
      try { fragmentTarget = document.getElementById(decodeURIComponent(readerReturnFragment)); }
      catch { fragmentTarget = document.getElementById(readerReturnFragment); }
    }
    if (fragmentTarget) {
      fragmentInert = fragmentTarget.inert;
      fragmentTabIndex = fragmentTarget.getAttribute("tabindex");
      fragmentTarget.inert = true;
      fragmentTarget.removeAttribute("tabindex");
    }
    const returnPage = readerFrom === "search" ? state.page : null;
    const returnPaperId = origin?.dataset?.detail || null;
    const focusLost = () => {
      const current = document.activeElement;
      return !current || !current.isConnected || current === document.body ||
        current === dialog || dialog.contains(current) || current === $("#main");
    };
    let restoreTimer, restored = false;
    const restoreAfterTraversal = () => {
      if (restored) return;
      restored = true;
      clearTimeout(restoreTimer);
      window.removeEventListener("hashchange", restoreAfterTraversal);
      delete dialog.dataset.deferFocusRestore;
      if (fragmentTarget) {
        fragmentTarget.inert = fragmentInert;
        if (fragmentTabIndex !== null) fragmentTarget.setAttribute("tabindex", fragmentTabIndex);
      }
      if (returnPage !== null && getView() === "search" && state.page !== returnPage) {
        state.page = returnPage;
        requestSearch({ reset: false, url: "replace", preserveFocus: false }).then(() => {
          const link = returnPaperId && $$("#results [data-detail]")
            .find((candidate) => candidate.dataset.detail === returnPaperId);
          // The re-render replaced the card focus had landed on;
          // land on its successor unless the user has moved on.
          if (link && (focusLost() || document.activeElement.closest?.("#results"))) {
            link.focus({ preventScroll: true });
            link.scrollIntoView({ block: "nearest", behavior: "instant" });
          } else if (!link && focusLost()) restoreDialogFocus(dialog, origin, getView, null, { force: true });
        });
        return;
      }
      if (focusLost()) {
        restoreDialogFocus(dialog, origin, getView, null, { force: true });
        return;
      }
      // Landed and still focused: traversal scroll restoration may
      // have left the target off-screen. Correct the scroll only —
      // refocusing would announce the same landing a second time.
      const current = document.activeElement;
      if (returnPaperId && current.dataset?.detail === returnPaperId) {
        const rect = current.getBoundingClientRect();
        if (rect.bottom < 0 || rect.top > innerHeight)
          current.scrollIntoView({ block: "nearest", behavior: "instant" });
      }
    };
    window.addEventListener("popstate", () => {
      if (location.hash !== previousHash) {
        window.addEventListener("hashchange", restoreAfterTraversal, { once: true });
        restoreTimer = setTimeout(restoreAfterTraversal, 100);
      } else restoreAfterTraversal();
    }, { once: true });
    // Traversal that never reports back must not leave the fragment
    // target inert or the deferred landing unmade.
    restoreTimer = setTimeout(restoreAfterTraversal, 1000);
    history.go(-depth);
  }
  else {
    delete $("#modal").dataset.deferFocusRestore;
    history.replaceState(null, "", searchUrl);
  }
});
function readerSequenceIds() {
  return readerFrom === "list" ? getLibrary().visiblePapers().map((paper) => paper.id)
    : readerFrom === "comparison" ? comparison.ids() : null;
}
async function refreshReader() {
  if (readerId === null || !$("#modal").open) return;
  const version = ++readerVersion;
  const id = readerId;
  let result;
  try {
    const adjacent = readerSequenceIds();
    readerSequenceKey = adjacent ? readerFrom + ":" + adjacent.join(",") : null;
    result = await corpus("detail", { id, filters: corpusFilters(readerSearch?.filters || queryState(), readerSearch?.readIds, readerSearch?.notedIds), keys: readerSearch?.keys || searchKeys(), adjacent, savedPaper: readerSeed || readerUiState.get(id)?.seed || getLibrary().get(id) });
  } catch (error) {
    if (version !== readerVersion) return;
    showMissingReader(id, error.message);
    return;
  }
  if (version !== readerVersion) return;
  if (!result.paper) { showMissingReader(id); return; }
  if (readerRenderedPaper?.id === id && JSON.stringify(readerRenderedPaper) === JSON.stringify(result.paper)) {
    updateReaderRecoveryNotice();
    updateReaderNavigation(result);
    return;
  }
  renderReader(result, { focusTitle: !readerPeek && readerRenderedPaper?.id !== id });
}
function showMissingReader(id, engineError = "") {
  const entry = shardForId(id);
  const downloading = !!entry && getBatch()?.keys.includes(entry.key) && !getLoaded().has(entry.key);
  let message;
  if (engineError) message = engineError;
  else if (getManifestLoading() || (!getManifest() && !getManifestError())) message = "正在读取论文目录…";
  else if (getManifestError()) message = "论文目录暂时无法读取，可重试后定位这篇论文。";
  else if (!entry) message = "无法定位这篇论文。请检查链接，或按论文标题检索。";
  else if (getLoaded().has(entry.key)) message = `已加载 ${shardLabel(entry)}，该届数据中找不到这篇论文。`;
  else if (downloading) message = getBatch()?.paused ? "该届数据在已暂停的加载队列中。" : `正在加载 ${shardLabel(entry)}…`;
  else if (getFailedLoads().has(entry.key)) message = `${shardLabel(entry)} 加载失败。${getFailedLoads().get(entry.key).message}。`;
  else message = `加载 ${shardLabel(entry)} 后即可查看这篇论文。`;
  const body = $("#modal-body");
  body.innerHTML = `<h2 id="paper-title" tabindex="-1">打开论文</h2><p role="status">${esc(message)}</p><div class="row" id="reader-load-actions"></div>`;
  const buttons = $("#reader-load-actions");
  if (getManifestError()) buttons.append(makeButton("重试读取目录", loadManifest));
  else if (downloading && getBatch()?.paused) buttons.append(makeButton("继续加载", () => { $("#pause-btn").click(); refreshReader(); }));
  else if (entry && !getLoaded().has(entry.key) && !downloading && !engineError) {
    buttons.append(makeButton(getFailedLoads().has(entry.key) ? `重试 ${shardLabel(entry)}` : `仅加载 ${shardLabel(entry)}`, () => {
      startBatch([entry.key], "加载论文所在范围");
      refreshReader();
    }, "btn primary"));
  }
  if (document.activeElement === document.body || document.activeElement === $("#modal")) $("#modal-close").focus({ preventScroll: true });
}
function updateReaderNavigation({ paper, position, length, previous, next }) {
  readerNeighbors = { previous, next };
  document.title = cleanLatex(paper.title) + " · AI Conference Papers";
  $("#modal-prev").disabled = !previous;
  $("#modal-next").disabled = !next;
  $("#reader-context").textContent = position >= 0 ? "第 " + fmt(position + 1) + " / " + fmt(length) + " 篇" : "论文详情";
  // The stream follows the paper being read across page boundaries, so
  // the current mark and the return anchor exist for every paper in
  // the sequence, not only the page first opened. Following is keyed
  // to the reader changing paper (or the result set changing under
  // it), never to the list rendering: paging the stream by hand
  // beside the pane must not be yanked back.
  if (readerFrom !== "search" || position < 0) { readerFollowPending = false; return; }
  if (readerFollowedId === readerId && !readerFollowPending) return;
  readerFollowedId = readerId;
  readerFollowPending = false;
  const id = readerId;
  followReaderPosition?.(position)?.then(() => {
    if (readerId !== id || !$("#modal").open) return;
    paintCurrentCards();
    revealCurrentCard({ revealPartial: true });
    const link = $$("#results [data-detail]")
      .find((candidate) => candidate.dataset.detail === id && candidate.getClientRects().length);
    if (link && (!readerOrigin?.isConnected || readerOrigin.closest?.("#results")))
      readerOrigin = link;
  });
}
// A search completed beside the open reader re-anchors its sequence to
// the result set now on screen: position, neighbours and the page the
// stream shows all describe the same set, and a paper the new set no
// longer contains stays readable with no sequence claimed for it.
// Page-only changes (manual paging, the follow above) keep the anchor.
function onSearchApplied(search) {
  if (readerId === null || !$("#modal").open || readerFrom !== "search" || !search) return;
  const identity = (value) => JSON.stringify(value && [value.filters, value.keys, value.scopeKeys, value.per]);
  if (identity(search) === identity(readerSearch)) return;
  readerFollowPending = JSON.stringify([search.filters, search.per]) !==
    JSON.stringify([readerSearch?.filters, readerSearch?.per]);
  readerSearch = search;
  refreshReader();
}
// The same re-anchor for the other two sequences: removing the paper
// being read from the list/comparison, filtering the list beside the
// pane, or a cross-tab change moves the sequence under the reader;
// without this the header kept claiming a position in a set the paper
// had left. Keyed by the sequence itself, so duplicate change signals
// and no-op renders cost no refresh.
function onSequenceChanged() {
  if (readerId === null || !$("#modal").open) return;
  const adjacent = readerSequenceIds();
  if (!adjacent) return;
  if (readerFrom + ":" + adjacent.join(",") === readerSequenceKey) return;
  refreshReader();
}
function readerRecoveryText() {
  // Once a retry has confirmed the directory is current, claiming it "may
  // have updated" is false; say the files are missing from this deployment.
  const failures = [...getFailedLoads().values()];
  const confirmed = failures.some((failure) => failure.status === 404) &&
    failures.every((failure) => failure.status !== 404 || failure.confirmedCurrent);
  return confirmed ? "当前目录已是最新，但有论文数据仍无法读取。 " : "有论文数据无法读取，目录可能已更新。 ";
}
function buildReaderRecoveryNotice() {
  const notice = document.createElement("p");
  notice.className = "notice";
  notice.dataset.readerRecovery = "";
  notice.setAttribute("role", "status");
  notice.append(readerRecoveryText());
  const refreshButton = makeButton("更新目录并恢复此论文", retryFailedLoads, "text-btn");
  refreshButton.dataset.refreshCorpus = "";
  notice.append(refreshButton);
  return notice;
}
function updateReaderRecoveryNotice() {
  const body = $("#modal-body");
  const existing = $("[data-reader-recovery]", body);
  const stale = [...getFailedLoads().values()].some((failure) => failure.status === 404);
  if (!stale) { existing?.remove(); return; }
  if (existing) {
    const current = readerRecoveryText();
    if (existing.firstChild?.nodeType === Node.TEXT_NODE && existing.firstChild.textContent !== current) existing.firstChild.textContent = current;
    return;
  }
  $(".reader-heading", body)?.append(buildReaderRecoveryNotice());
}
// One abstract surface, two languages: a cached translation leads, the
// 中文 / 原文 / 对照 switch persists across papers. 对照 keeps the complete
// Chinese translation and English source in separate blocks; sentence count
// cannot establish semantic alignment. No translation, original alone.
function applyAbstractLang(body) {
  const section = $(".reader-abstract", body);
  if (!section) return;
  const translated = section.dataset.translated === "true";
  const lang = translated ? ($("[name=abstract-lang]:checked", body)?.value || "zh") : "en";
  section.dataset.lang = lang;
  const bilingual = $(".bilingual-abstract", body);
  const showingBilingual = lang === "both" && bilingual.childElementCount > 0;
  bilingual.hidden = !showingBilingual;
  $("#reader-abstract-translation-text", body).hidden = lang === "en" || showingBilingual;
  $("#reader-translation-quality", body).hidden = lang === "en";
  $(".full-abstract", body).hidden = lang === "zh" || showingBilingual;
  $(".abstract-lang", body).hidden = !translated;
}

function renderSummaryTranslation(paper, translation) {
  if (readerRenderedPaper !== paper) return;
  const body = $("#modal-body");
  const title = $("#paper-title-translation", body);
  const section = $(".reader-abstract", body);
  const abstract = $("#reader-abstract-translation-text", body);
  const quality = $("#reader-translation-quality", body);
  const button = $("[data-translate-summary]", body);
  const summary = $(".reader-translation-controls summary", body);
  const hasTitleOnlyTranslation = Boolean(translation?.title?.trim()) &&
    !paper.abstract?.trim();
  // Title/abstract verify independently; stale fields are named, not
  // silently reverted to 开始翻译.
  title.innerHTML = translation?.title ? renderRichText(translation.title, "", false) : "";
  title.hidden = !translation?.title;
  if (!translation?.abstract) {
    const status = $("[data-summary-status]", body);
    if (status?.dataset.kind === "success" && !button?.disabled) {
      status.textContent = "";
      status.hidden = true;
      delete status.dataset.kind;
    }
    section.dataset.translated = "false";
    abstract.textContent = "";
    $(".bilingual-abstract", body).replaceChildren();
    quality.textContent = translation?.stale
      ? "原文已更新，旧译文已失效；重新翻译将按当前原文生成。"
      : "";
    if (button) {
      button.textContent = translation?.stale
        ? "重新翻译"
        : hasTitleOnlyTranslation ? "重新翻译标题" : "开始翻译";
      button.dataset.summaryForce = String(hasTitleOnlyTranslation);
    }
    if (summary) {
      summary.textContent = translation?.stale
        ? "重新翻译标题与摘要"
        : hasTitleOnlyTranslation ? "重新翻译标题" : "翻译标题与摘要";
    }
    applyAbstractLang(body);
    quality.hidden = !quality.textContent;
    return;
  }
  abstract.innerHTML = renderRichText(translation.abstract, "", false);
  $(".bilingual-abstract", body).innerHTML = `
    <section class="abstract-language-block" lang="zh-CN" aria-label="中文译文">
      <h4 class="abstract-language-label">中文译文</h4>
      <div class="abstract-language-text">${renderRichText(translation.abstract, "", false)}</div>
    </section>
    <section class="abstract-language-block" lang="en" aria-label="英文原文">
      <h4 class="abstract-language-label">英文原文</h4>
      <div class="abstract-language-text">${paper.abstract ? renderRichText(paper.abstract, "", false) : '<p class="muted">数据源未提供摘要。</p>'}</div>
    </section>`;
  quality.textContent =
    translation.review_note || "机器完整性检查通过；语义忠实度仍需对照原文审阅。";
  section.dataset.translated = "true";
  if (button) {
    button.textContent = "重新翻译";
    button.dataset.summaryForce = "true";
  }
  if (summary) summary.textContent = "重新翻译标题与摘要";
  // The request that opened the controls is done; fold them away so the
  // reading surface is the translation, not the form that produced it.
  $(".reader-translation-controls", body).open = false;
  applyAbstractLang(body);
  enableLocalScroll(abstract);
}

function lookupReaderSummaryTranslation(paper) {
  const revision = ++readerSummaryLookupRevision;
  Promise.resolve(getSummaryTranslation?.(paper))
    .then((translation) => {
      if (summaryLookupIsCurrent(
        revision, readerSummaryLookupRevision, paper, readerRenderedPaper,
      )) {
        renderSummaryTranslation(paper, translation || null);
      }
    })
    .catch(() => {});
}

function renderReader({ paper, position, length, previous, next, related }, { focusTitle = true } = {}) {
  recordViewed(paper);
  // The card behind the dialog (and its reading-list twin) shows the read
  // mark as soon as the reader closes, without waiting for a re-search.
  for (const card of $$(".card").filter((element) => element.dataset.id === paper.id)) paintRead(card);
  updateReaderNavigation({ paper, position, length, previous, next });
  const body = $("#modal-body");
  const dialog = $("#modal");
  const oldFocus = body.contains(document.activeElement) ? document.activeElement : null;
  const savedUiState = readerUiState.get(paper.id) || {};
  const focusedSelector = oldFocus?.dataset.copyCite ? "[data-copy-cite=\"" + oldFocus.dataset.copyCite + "\"]"
    : oldFocus?.hasAttribute("data-list") ? "[data-list]"
    : oldFocus?.hasAttribute("data-compare") ? "[data-compare]" : "";
  const focusKey = focusedSelector ||
    ([dialog, body, document.body].includes(document.activeElement) ? savedUiState.focusKey || "" : "");
  const openCitations = Array.isArray(savedUiState.citations)
    ? savedUiState.citations
    : $$(".citation", body).map((details) => details.open);
  // A note being typed must survive a re-render of the same paper
  // (corpus refresh); the saved value is the fallback for a fresh open.
  const noteField = $("#reader-note-text", body);
  const noteDraft = readerRenderedPaper?.id === paper.id && noteField &&
    (document.activeElement === noteField || pendingNote?.id === paper.id)
    ? noteField.value : null;
  const selectionOffsets = readerRenderedPaper?.id === paper.id &&
    readerRenderedPaper.abstract === paper.abstract
    ? readerSelectionOffsets($(".full-abstract", body))
    : null;
  const scrollTop = dialog.scrollTop;
  const savedPosition = getReaderPosition(paper.id);
  const links = sourceLinks(paper);
  const additionalLinks = links.slice(1);
  const directoryMayBeStale = [...getFailedLoads().values()].some((failure) => failure.status === 404);
  body.innerHTML = `<header class="reader-heading">
     <h2 id="paper-title" lang="en" tabindex="-1">${renderRichText(paper.title, "", false)}</h2>
    <p id="paper-title-translation" class="reader-title-translation" hidden></p>
    <div class="paper-meta">${metadata(paper)}</div>
    <div class="row reader-actions"><button class="btn primary" type="button" data-list="${esc(paper.id)}"></button><button class="btn" type="button" data-compare="${esc(paper.id)}"></button><button class="btn" type="button" data-translate-paper>翻译 PDF</button>${links[0] ? externalLink(...links[0]) : ""}</div>
  </header>
  <section class="reader-section reader-abstract" aria-labelledby="abstract-title" data-translated="false" data-lang="en">
    <div class="reader-abstract-head"><h3 id="abstract-title">摘要</h3>
      <details class="reader-translation-controls">
        <summary>翻译标题与摘要</summary>
        <label class="checkbox"><input type="checkbox" data-summary-rights> 我有权将此论文标题与摘要提交到你连接的翻译服务和所选模型服务。</label>
        <button class="btn" type="button" data-translate-summary>开始翻译</button>
      </details>
      <div class="segmented abstract-lang" role="radiogroup" aria-label="摘要语言" hidden>
        <label><input type="radio" name="abstract-lang" value="zh">中文</label>
        <label><input type="radio" name="abstract-lang" value="en">原文</label>
        <label><input type="radio" name="abstract-lang" value="both">对照</label>
      </div>
    </div>
    <p class="muted reader-translation-status" data-summary-status role="status" aria-live="polite" hidden></p>
    <div id="reader-abstract-translation-text" class="translated-abstract" lang="zh-CN" hidden></div>
    <div class="bilingual-abstract" hidden></div>
    <p id="reader-translation-quality" class="muted reader-translation-quality" hidden></p>
    <div class="full-abstract"${paper.abstract ? ' lang="en"' : ""}>${paper.abstract ? renderRichText(paper.abstract) : '<p class="muted">数据源未提供摘要。</p>'}</div>
  </section>
  <section class="reader-section reader-note" aria-labelledby="reader-note-title">
    <h3 id="reader-note-title">我的笔记</h3>
    <textarea id="reader-note-text" rows="3" maxlength="4000" placeholder="记录这篇论文对你的价值、方法要点或待查问题…" aria-label="这篇论文的笔记"></textarea>
    <p class="muted reader-note-status" data-note-status role="status" aria-live="polite"></p>
    <div class="reader-note-conflict" data-note-conflict hidden>
      <p class="muted">另一标签页保存的版本：</p>
      <p class="reader-note-conflict-text" data-note-conflict-text></p>
      <div class="row">
        <button class="btn" type="button" data-note-keep-mine>保留我的版本</button>
        <button class="btn" type="button" data-note-use-remote>使用另一标签页的版本</button>
      </div>
    </div>
  </section>
  <section id="reader-translation-tasks-section" class="reader-section" aria-labelledby="reader-translation-tasks-title" hidden>
    <h3 id="reader-translation-tasks-title">PDF 翻译任务</h3>
    <div id="reader-translation-tasks" class="translation-tasks" aria-live="polite"></div>
  </section>
  ${additionalLinks.length || !links.length ? `<section class="reader-section" aria-labelledby="paper-links-title"><h3 id="paper-links-title">论文来源</h3>
    ${additionalLinks.length ? `<div class="row source-links">${additionalLinks.map(([label, href]) => externalLink(label, href)).join("")}</div>` : '<p class="muted">数据源未提供原文链接。</p>'}
  </section>` : ""}
  <section class="reader-section" aria-labelledby="citations-title"><h3 id="citations-title">引用</h3>
    <details class="citation"><summary>BibTeX</summary><button class="btn" type="button" data-copy-cite="bib">复制 BibTeX</button><pre tabindex="0" aria-label="BibTeX 引用文本">${esc(bibtex(paper))}</pre></details>
    <details class="citation"><summary>RIS</summary><button class="btn" type="button" data-copy-cite="ris">复制 RIS</button><pre tabindex="0" aria-label="RIS 引用文本">${esc(ris(paper))}</pre></details>
  </section>
  ${related.length ? `<section class="reader-section" aria-labelledby="related-title"><h3 id="related-title">相关论文</h3><p class="muted">来自已加载论文，按标题与作者相关性排序</p>
    <ul class="related-list">${related.map((item) => `<li>${localPaperLink(item)}<span>${item.sameAuthor ? "同作者 · " : ""}${esc(item.venue)} · ${item.year}</span></li>`).join("")}</ul>
  </section>` : ""}`;
  if (directoryMayBeStale) $(".reader-heading", body).append(buildReaderRecoveryNotice());
  if (paper.authors.length) $("#paper-title-translation").after(authorLine(paper, READER_AUTHOR_LIMIT, true));
  enableLocalScroll(body);
  const list = $("[data-list]", body), compareButton = $("[data-compare]", body);
  paintToggle(list, getLibrary().has(paper.id), "list");
  paintToggle(compareButton, comparison.has(paper.id), "compare");
  $("[data-translate-paper]", body).onclick = (event) => {
    document.dispatchEvent(
      new CustomEvent("acp:translate-open", { detail: { paper, origin: event.currentTarget } }),
    );
  };
  $("[data-translate-summary]", body).onclick = (event) => {
    if (!$("[data-summary-rights]", body).checked) {
      const status = $("[data-summary-status]", body);
      status.textContent = "请先确认你有权提交此论文标题与摘要。";
      status.hidden = false;
      status.dataset.kind = "error";
      return;
    }
    document.dispatchEvent(new CustomEvent("acp:translate-summary", {
      detail: {
        paper,
        origin: event.currentTarget,
        force: event.currentTarget.dataset.summaryForce === "true",
      },
    }));
    $(`[data-summary-rights]`, body).checked = false;
  };
  for (const input of $$("[name=abstract-lang]", body)) {
    input.checked = input.value === getAbstractLang();
    input.onchange = () => { setAbstractLang(input.value); applyAbstractLang(body); };
  }
  const noteText = $("#reader-note-text", body);
  const noteStatus = $("[data-note-status]", body);
  let restoredDraft = null;
  if (noteDraft === null) {
    // Fresh paper in the editor: the stored text is the base any later
    // cross-tab change is compared against — unless an unresolved
    // conflict draft was stashed for this paper, which resumes as-is.
    const stashed = noteDrafts.get(paper.id);
    if (stashed) {
      restoredDraft = stashed.text;
      noteBase = stashed.base;
      noteConflict = stashed.conflict;
      pendingNote = { id: paper.id, text: stashed.text, paper };
    } else {
      noteBase = getNote?.(paper.id) ?? "";
      noteConflict = null;
    }
  }
  noteText.value = noteDraft ?? restoredDraft ?? noteBase;
  const paintNoteStatus = (saved) => {
    noteStatus.textContent = !noteText.value.trim()
      ? "笔记只保存在当前浏览器"
      : (saved ? "已保存到本机 · " : "笔记保存在当前浏览器 · ") + noteHomeText(paper.id);
  };
  paintNoteStatus(false);
  paintNoteConflict();
  noteText.addEventListener("input", () => {
    pendingNote = { id: paper.id, text: noteText.value, paper };
    if (noteConflict !== null) return;
    noteStatus.textContent = "正在保存…";
    clearTimeout(noteTimer);
    noteTimer = setTimeout(flushNote, 600);
  });
  noteText.addEventListener("blur", () => flushNote());
  $("[data-note-keep-mine]", body).onclick = () => {
    // Adopt the other tab's version as the base so the compare-and-swap
    // passes, then save the draft the researcher chose to keep.
    noteBase = noteConflict ?? noteBase;
    noteConflict = null;
    noteDrafts.delete(paper.id);
    paintNoteConflict();
    pendingNote = { id: paper.id, text: noteText.value, paper };
    noteStatus.textContent = "正在保存…";
    flushNote();
  };
  $("[data-note-use-remote]", body).onclick = () => {
    const remote = noteConflict ?? "";
    noteConflict = null;
    noteDrafts.delete(paper.id);
    noteBase = remote;
    pendingNote = null;
    noteText.value = remote;
    paintNoteConflict();
    noteStatus.textContent = remote.trim()
      ? "已使用另一标签页保存的版本 · " + noteHomeText(paper.id)
      : "已使用另一标签页保存的版本";
  };
  list.onclick = () => getLibrary().toggle(paper);
  compareButton.onclick = () => comparison.toggle(paper);
  $("[data-copy-cite=bib]", body).onclick = async (event) => {
    const button = event.currentTarget;
    try {
      await navigator.clipboard.writeText(bibtex(paper));
      button.textContent = "已复制";
      setTimeout(() => { if (button.isConnected) button.textContent = "复制 BibTeX"; }, 2000);
      announce("BibTeX 已复制");
    } catch { exporter.copyText(bibtex(paper), "BibTeX 已复制"); }
  };
  $("[data-copy-cite=ris]", body).onclick = () => exporter.copyText(ris(paper), "RIS 已复制");
  for (const link of $$("[data-detail]", body)) link.onclick = (event) => {
    if (!plainClick(event)) return;
    event.preventDefault();
    openReader(link.dataset.detail);
  };
  $$(".citation", body).forEach((details, index) => {
    details.open = openCitations[index] ?? details.open;
    $("summary", details).addEventListener("click", () => {
      const current = readerUiState.get(paper.id) || {};
      current.citations = $$(".citation", body).map((item) => item.open);
      current.citations[index] = !details.open;
      saveReaderUiState(paper.id, current);
    });
    details.addEventListener("toggle", () => {
      const current = readerUiState.get(paper.id) || {};
      current.citations = $$(".citation", body).map((item) => item.open);
      saveReaderUiState(paper.id, current);
    });
  });
  body.addEventListener("focusin", (event) => {
    const target = event.target;
    const current = readerUiState.get(paper.id) || {};
    current.focusKey = target?.dataset?.copyCite
      ? `[data-copy-cite="${target.dataset.copyCite}"]`
      : target?.hasAttribute?.("data-list") ? "[data-list]"
        : target?.hasAttribute?.("data-compare") ? "[data-compare]" : "";
    saveReaderUiState(paper.id, current);
  });
  readerRenderedPaper = paper;
  document.dispatchEvent(new CustomEvent("acp:reader-paper-rendered", { detail: { paper } }));
  lookupReaderSummaryTranslation(paper);
  if (!focusTitle && readerPeek && readerOrigin?.isConnected &&
      (document.activeElement === dialog || dialog.contains(document.activeElement) || document.activeElement === document.body)) {
    // Peek: the stream keeps the keyboard; the pane only shows.
    readerOrigin.focus({ preventScroll: true });
  }
  if (focusTitle) {
    $("#paper-title").focus({ preventScroll: true });
    // A fresh render of a paper read before returns to its saved place;
    // a paper never read opens at the top. The dialog clamps a value
    // beyond the current content (e.g. focus mode shortened the page).
    const savedPosition = getReaderPosition(paper.id) ?? 0;
    dialog.scrollTop = savedPosition;
    lastReaderScrollTop = dialog.scrollTop;
    // WebKit may reset a dialog's scroll during its opening animation after
    // the focused title has been laid out. Reapply at animation end, with a
    // short fallback for reduced-motion styles where no animation event fires.
    if (savedPosition > 0) {
      let userInteracted = false;
      let restoreTimer;
      const restoreEvents = new AbortController();
      const cleanupRestore = () => {
        dialog.removeEventListener("animationend", finishRestore);
        clearTimeout(restoreTimer);
        restoreEvents.abort();
      };
      const restore = () => {
        if (!userInteracted && dialog.open && readerId === paper.id && dialog.scrollTop !== savedPosition) {
          dialog.scrollTop = savedPosition;
          lastReaderScrollTop = dialog.scrollTop;
        }
      };
      const finishRestore = (event) => {
        if (event && event.target !== dialog) return;
        cleanupRestore();
        restore();
      };
      const cancelRestore = () => {
        userInteracted = true;
        cleanupRestore();
      };
      dialog.addEventListener("animationend", finishRestore);
      for (const type of ["wheel", "touchmove", "pointerdown", "keydown"]) {
        dialog.addEventListener(type, cancelRestore, { once: true, signal: restoreEvents.signal });
      }
      restoreTimer = setTimeout(finishRestore, 250);
      requestAnimationFrame(restore);
    }
  }
  else {
    if (focusKey) $(focusKey, body)?.focus({ preventScroll: true });
    dialog.scrollTop = readerPositionTimer === null && savedPosition !== null ? savedPosition : scrollTop;
    restoreReaderSelection($(".full-abstract", body), selectionOffsets);
  }
}
function repaintSummaryTranslations(paperId = null) {
  const readerPaper = readerRenderedPaper;
  if (readerPaper && (!paperId || readerPaper.id === paperId)) {
    lookupReaderSummaryTranslation(readerPaper);
  }
  for (const card of $$(".card").filter((element) =>
    !paperId || element.dataset.id === paperId)) {
    const paper = cardPapers.get(card);
    if (!paper) continue;
    lookupCardSummaryTranslation(card, paper);
  }
}
document.addEventListener("acp:summary-translation-ready", (event) => {
  // Re-read by the current source fingerprints. A result for an older
  // version of the same paper ID must not be painted as current.
  repaintSummaryTranslations(event.detail?.paperId);
});
document.addEventListener("acp:catalog-source-changed", () => {
  // A fresh directory can invalidate a still-young loaded shard. Withdraw
  // cached labels immediately, then repaint only sources that revalidate.
  readerSummaryLookupRevision++;
  for (const card of $$(".card")) {
    invalidateCardSummaryLookup(card);
    unpaintTranslated(card);
  }
  if (readerRenderedPaper) renderSummaryTranslation(readerRenderedPaper, null);
  repaintSummaryTranslations();
});
// Read marks changed in another tab: repaint every visible card from
// the refreshed set (a clear there unpaints here too).
document.addEventListener("acp:read-changed", () => {
  for (const card of $$(".card")) {
    if (card.dataset.id && isRead(card.dataset.id)) paintRead(card);
    else unpaintRead(card);
  }
});
document.addEventListener("acp:notes-changed", (event) => {
  const { paperId } = event.detail || {};
  if (paperId) paintNoteCards(paperId, getNote?.(paperId));
  else for (const card of $$(".card")) paintNote(card, getNote?.(card.dataset.id));
  // paperId set means this tab's own write; only a remote change
  // (paperId null, from a storage event) syncs the open editor.
  if (paperId || !readerRenderedPaper) return;
  const field = $("#reader-note-text", $("#modal-body"));
  if (!field) return;
  const stored = getNote?.(readerRenderedPaper.id) || "";
  if (stored === noteBase) return;
  if (field.value === stored) {
    // Both tabs converged on the same text.
    noteBase = stored;
    noteConflict = null;
    paintNoteConflict();
    return;
  }
  if (field.value === noteBase &&
      (pendingNote?.id !== readerRenderedPaper.id || pendingNote.text === noteBase)) {
    // Clean editor, focused or not: adopt the other tab's version
    // instead of leaving a stale note on screen to be typed over.
    if (pendingNote?.id === readerRenderedPaper.id) pendingNote = null;
    const selection = [field.selectionStart, field.selectionEnd];
    field.value = stored;
    noteBase = stored;
    if (document.activeElement === field && selection[0] !== null) {
      field.setSelectionRange(
        Math.min(selection[0], stored.length), Math.min(selection[1], stored.length));
    }
    const status = noteStatusElement();
    if (status) status.textContent = stored.trim()
      ? "已同步另一标签页的笔记修改 · " + noteHomeText(readerRenderedPaper.id)
      : "已同步另一标签页的笔记修改";
    return;
  }
  // Unsaved draft here, different version saved there: hold autosave
  // and let the researcher choose which version stands.
  if (!pendingNote) pendingNote = { id: readerRenderedPaper.id, text: field.value, paper: readerRenderedPaper };
  enterNoteConflict(stored);
});
document.addEventListener("acp:summary-translations-cleared", () => {
  readerSummaryLookupRevision++;
  for (const card of $$(".card")) {
    invalidateCardSummaryLookup(card);
    unpaintTranslated(card);
  }
  if (readerRenderedPaper) renderSummaryTranslation(readerRenderedPaper, null);
});
// Another tab changed the summary-translation cache: repaint cards and
// the open reader from the fresh cache instead of showing this tab's
// stale 已译 state (or missing a translation already paid for there).
document.addEventListener("acp:summary-translations-synced", () => {
  repaintSummaryTranslations();
});
document.addEventListener("acp:translation-tasks-updated", (event) => {
  const { paperId, html = "" } = event.detail || {};
  if (!readerRenderedPaper || readerRenderedPaper.id !== paperId) return;
  const section = $("#reader-translation-tasks-section");
  const list = $("#reader-translation-tasks");
  if (!section || !list) return;
  list.innerHTML = html;
  section.hidden = !html;
  if (html) enableLocalScroll(list);
});

document.addEventListener("acp:translation-summary-state", (event) => {
  const {
    paperId, sourceTitle, sourceAbstract, message = "", busy = false, error = false,
  } = event.detail || {};
  if (!readerRenderedPaper || readerRenderedPaper.id !== paperId ||
      readerRenderedPaper.title !== sourceTitle ||
      (readerRenderedPaper.abstract || "") !== sourceAbstract) return;
  const status = $("[data-summary-status]", $("#modal-body"));
  const button = $("[data-translate-summary]", $("#modal-body"));
  if (!status || !button) return;
  status.textContent = message;
  status.hidden = !message;
  button.disabled = busy;
  if (busy) button.setAttribute("aria-busy", "true");
  else button.removeAttribute("aria-busy");
  if (error) status.dataset.kind = "error";
  else if (busy) status.dataset.kind = "busy";
  else if (message) status.dataset.kind = "success";
  else delete status.dataset.kind;
});
$("#modal-focus").onclick = toggleReaderFocus;
$("#modal").addEventListener("scroll", () => {
  const dialog = $("#modal");
  // WebKit resets a closed dialog's scrollTop to zero. Do not let that
  // native reset overwrite the position saved by the close handler.
  if (!dialog.open) return;
  lastReaderScrollTop = dialog.scrollTop;
  clearTimeout(readerPositionTimer);
  readerPositionTimer = setTimeout(() => {
    readerPositionTimer = null;
    if (dialog.open) saveReaderPosition();
  }, 250);
});
$("#modal-prev").onclick = () => { if (readerNeighbors.previous) openReader(readerNeighbors.previous); };
$("#modal-next").onclick = () => { if (readerNeighbors.next) openReader(readerNeighbors.next); };

  window.addEventListener("hashchange", syncReaderFromHash);
  return Object.freeze({
    paperCard,
    cardControls,
    renderRichText,
    cleanLatex,
    bibtex,
    ris,
    highlight,
    sourceLinks,
    externalLink,
    metadata,
    displayCategoryValue,
    localPaperLink,
    authorLine,
    findAuthor,
    paperHash,
    shardForId,
    syncFromHash: syncReaderFromHash,
    onSearchApplied,
    onSequenceChanged,
    open: openReader,
    readerState: () => ({ id: readerId, peek: readerPeek, open: $("#modal").open }),
    refresh: refreshReader,
    render: renderReader,
    updateRecoveryNotice: updateReaderRecoveryNotice,
    isOpen: () => readerId !== null,
    get id() { return readerId; },
    get titlePaper() { return readerSeed || getLibrary().get(readerId) || getLastPage().papers.find((item) => item.id === readerId); },
    fixture: Object.freeze({
      get readerId() { return readerId; }, set readerId(value) { readerId = value; },
      get readerFrom() { return readerFrom; }, set readerFrom(value) { readerFrom = value; },
      get readerSeed() { return readerSeed; }, set readerSeed(value) { readerSeed = value; },
      get readerVersion() { return readerVersion; }, set readerVersion(value) { readerVersion = value; },
      get readerNeighbors() { return readerNeighbors; }, set readerNeighbors(value) { readerNeighbors = value; },
      get readerSearch() { return readerSearch; }, set readerSearch(value) { readerSearch = value; },
      get readerRenderedPaper() { return readerRenderedPaper; }, set readerRenderedPaper(value) { readerRenderedPaper = value; },
      get rowNumber() { return rowNumber; }, set rowNumber(value) { rowNumber = value; },
    }),
  });
}

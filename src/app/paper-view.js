import { parsePaperId } from "../corpus.js";
import { bibtex, cleanLatex, escapeHTML as esc, highlight, renderRichText, ris } from "../paper-format.js";
import { $, $$, announce, enableLocalScroll, fmt, icon, makeButton, openDialog, plainClick, restoreDialogFocus, scrollToView } from "./ui.js";
import { displayCategoryValue, externalLink, metadata, sourceLinks } from "./paper-sources.js";

export function createPaperViews({
  corpus, state, getView, getScope, queryState, searchKeys, stateUrl,
  requestSearch, syncFilterControls, syncDocumentTitle, setView,
  getLastPage, getSuccessfulSearch, getStaleSearch,
  getManifest, getManifestLoading, getManifestError, getLoaded, getBatch, getFailedLoads,
  setPendingReaderClose, getLibrary, comparison, exporter, paintToggle,
  retryFailedLoads, startBatch, loadManifest, shardLabel, shardForId,
  getReaderFocus, setReaderFocus,
  getReaderPosition, setReaderPosition,
}) {
  let rowNumber = 0;
function localPaperLink(paper, q = "") {
  return `<a data-detail="${esc(paper.id)}" href="#paper=${encodeURIComponent(paper.id)}">${renderRichText(paper.title, q, false)}</a>`;
}
function authorLine(paper, limit) {
  const line = document.createElement("div");
  line.className = "authors";
  for (const [index, author] of paper.authors.slice(0, limit).entries()) {
    if (index) line.append(", ");
    line.append(makeButton(author, () => findAuthor(author), "author-link"));
  }
  if (paper.authors.length > limit) line.append(` 等 ${paper.authors.length} 位作者`);
  return line;
}
function findAuthor(author) {
  if (readerId !== null) {
    history.replaceState(null, "", stateUrl(getView(), getScope(), ""));
    $("#modal").close();
  }
  setView("search", { focus: true });
  state.author = author;
  syncFilterControls();
  requestSearch({ url: "push" });
  scrollToView($("#search-title"));
}
// The card's focusable controls in DOM order. The title link is the card's
// only Tab stop; the rest are reached with Left/Right inside the card (see
// app.js). Content links inside an expanded abstract are not card controls:
// they stay in the Tab order like any other links in running text. Links
// inside the "more actions" popover are not card controls either: they are
// hidden until the menu opens, and Tab reaches them from the summary once
// it is open. Only the PDF link sits in the card's own action row.
const CARD_CONTROL_SELECTOR = ".paper-title a, .author-link, .abstract-toggle, .card-actions > .row > a, [data-list], [data-compare], .action-menu > summary";
function cardControls(card) {
  return $$(CARD_CONTROL_SELECTOR, card);
}
function paperCard(paper, q) {
  const card = document.createElement("article");
  card.className = "card";
  card.dataset.id = paper.id;
  const id = `abstract-${++rowNumber}`;
  const opened = comparison.isAbstractExpanded(paper.id);
  const links = sourceLinks(paper);
  const pdf = links.find(([label]) => label === "PDF");
  const extra = links.filter(([label]) => label !== "PDF");
  card.innerHTML = `<h2 class="paper-title">${localPaperLink(paper, q)}</h2>
    <div class="paper-meta">${metadata(paper)}</div>
    ${paper.abstract ? `<div id="${id}" class="paper-abstract${opened ? " expanded" : ""}">${renderRichText(paper.abstract, q, opened)}</div>` : ""}
    <div class="card-actions">
      <div class="row">${paper.abstract ? `<button class="text-btn abstract-toggle" type="button" aria-expanded="${opened}" aria-controls="${id}">${opened ? "收起摘要" : "展开摘要"}${icon("down", true)}</button>` : ""}
        ${pdf ? externalLink(...pdf) : ""}
      </div>
      <div class="row paper-tools">
        <button class="btn quiet" type="button" data-list="${esc(paper.id)}"></button>
        <button class="btn quiet" type="button" data-compare="${esc(paper.id)}"></button>
        <details class="action-menu"><summary class="icon-btn" aria-label="更多论文操作" title="更多论文操作">${icon("more")}</summary>
          <div class="popover menu-panel">${extra.map(([label, href]) => externalLink(label, href)).join("")}<button type="button" data-bib>复制 BibTeX</button><button type="button" data-ris>复制 RIS</button></div>
        </details>
      </div>
    </div>`;
  if (paper.authors.length) $(".paper-title", card).after(authorLine(paper, 5));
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
      content.innerHTML = renderRichText(paper.abstract, search, nowOpen);
      // Re-evaluate on both expand and collapse: a formula that was a Tab
      // stop while expanded loses it again once the abstract is clipped.
      enableLocalScroll(content);
      button.setAttribute("aria-expanded", String(nowOpen));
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

let readerId = null, readerFrom = "search", readerSeed = null, readerVersion = 0, readerNeighbors = {}, readerSearch = null;
let readerRenderedPaper = null, readerOrigin = null;
// Reader focus mode (adapted from anthropic.com's article "Enter focus
// mode": the chrome leaves and only the text remains). Here the abstract
// is the reading text, so the mode hides the metadata line, the action
// row, every section after the abstract, and the prev/next navigation;
// the dialog bar keeps Close and this toggle. The preference persists
// like the other appearance settings and is re-applied on every open.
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
// Reading place, per paper (Apple Books: "place saved automatically").
// lastReaderScrollTop is updated synchronously on every scroll event so
// the close handler can save the exact position even when the debounced
// write has not fired yet; the timer covers the tab closing while the
// reader is still open.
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
function syncReaderFromHash() {
  const id = paperHash();
  if (id !== null && (readerId !== id || !$("#modal").open)) openReader(id, { from: getView(), sync: false });
  else if (id === null && $("#modal").open) $("#modal").close();
}
function openReader(id, { from = readerFrom, seed = null, sync = true, origin } = {}) {
  const dialog = $("#modal");
  if (!dialog.open) readerSearch = getSuccessfulSearch() || getStaleSearch();
  // The reader body is replaced with the loading placeholder below, so a
  // previously rendered paper must not survive the reopen: refreshReader
  // short-circuits when readerRenderedPaper still matches, and that would
  // leave the placeholder on screen forever. (The close listener also
  // clears it, but the close event can land after the next open.)
  readerRenderedPaper = null;
  // Switching papers inside the open dialog (prev/next) leaves the old
  // paper's reading place behind; save it before the id changes. A fresh
  // open needs no save: the close handler already saved it.
  if (dialog.open && readerId !== null && readerId !== id) saveReaderPosition();
  if (sync) history[dialog.open ? "replaceState" : "pushState"](
    { acpReader: true }, "", stateUrl(getView(), getScope(), "#paper=" + encodeURIComponent(id))
  );
  readerFrom = from;
  readerId = id;
  readerSeed = seed;
  syncDocumentTitle();
  readerNeighbors = {};
  $("#modal-prev").disabled = true;
  $("#modal-next").disabled = true;
  $("#reader-context").textContent = "论文详情";
  $("#modal-body").innerHTML = '<h2 id="paper-title" tabindex="-1">正在打开论文…</h2>';
  // Remember what opened the reader: the dialog-close handler in ui.js
  // runs before this module's own close listener and already drops the
  // dialogOrigins entry, so the origin cannot be read back at close time.
  // Only record a fresh origin when the dialog is actually opening;
  // prev/next navigation reuses the open dialog and keeps the original.
  if (!dialog.open) readerOrigin = origin ?? document.activeElement;
  openDialog(dialog, origin);
  applyReaderFocus();
  // No scrollTop = 0 here: the content is not rendered yet (the loading
  // placeholder is short, so any value would clamp to 0). renderReader
  // restores the saved place once the paper is on screen.
  refreshReader();
}
$("#modal").addEventListener("close", () => {
  if ($("#modal").open) return;
  clearTimeout(readerPositionTimer);
  readerPositionTimer = null;
  saveReaderPosition();
  readerVersion++;
  readerId = null;
  readerSeed = null;
  readerRenderedPaper = null;
  readerSearch = null;
  readerNeighbors = {};
  syncDocumentTitle();
  if (paperHash() === null) return;
  if (history.state?.acpReader) {
    const dialog = $("#modal");
    const previousHash = location.hash;
    dialog.dataset.deferFocusRestore = "true";
    setPendingReaderClose(stateUrl(getView(), getScope(), ""));
    // history.back() lands on the pre-reader entry; when that entry
    // carries a fragment (e.g. #main from the skip link) the browser
    // moves focus to the fragment target after the dialog's own focus
    // restore has already run. Re-assert the origin once the traversal
    // completes, through the same guarded restore the dialog close uses.
    const origin = readerOrigin;
    readerOrigin = null;
    let restoreTimer;
    const restoreAfterTraversal = () => {
      clearTimeout(restoreTimer);
      window.removeEventListener("hashchange", restoreAfterTraversal);
      delete dialog.dataset.deferFocusRestore;
      restoreDialogFocus(dialog, origin, getView);
    };
    window.addEventListener("popstate", () => {
      if (location.hash !== previousHash) {
        window.addEventListener("hashchange", restoreAfterTraversal, { once: true });
        restoreTimer = setTimeout(restoreAfterTraversal, 100);
      } else restoreAfterTraversal();
    }, { once: true });
    history.back();
  }
  else history.replaceState(null, "", stateUrl(getView(), getScope(), ""));
});
async function refreshReader() {
  if (readerId === null || !$("#modal").open) return;
  const version = ++readerVersion;
  const id = readerId;
  let result;
  try {
    const adjacent = readerFrom === "list" ? getLibrary().papers().map((paper) => paper.id) : null;
    result = await corpus("detail", { id, filters: readerSearch?.filters || queryState(), keys: readerSearch?.keys || searchKeys(), adjacent, savedPaper: readerSeed || getLibrary().get(id) });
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
  renderReader(result, { focusTitle: readerRenderedPaper?.id !== id });
}
function showMissingReader(id, engineError = "") {
  const entry = shardForId(id);
  const downloading = !!entry && getBatch()?.keys.includes(entry.key) && !getLoaded().has(entry.key);
  let message;
  if (engineError) message = engineError;
  else if (getManifestLoading() || (!getManifest() && !getManifestError())) message = "正在读取论文目录…";
  else if (getManifestError()) message = "论文目录暂时无法读取，可重试后定位这篇论文。";
  else if (!entry) message = "无法从论文 ID 和当前目录定位对应的会议年份。请检查链接，或按论文标题检索。";
  else if (getLoaded().has(entry.key)) message = `已加载 ${shardLabel(entry)}，该届数据中找不到此论文 ID。`;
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
function renderReader({ paper, position, length, previous, next, related }, { focusTitle = true } = {}) {
  updateReaderNavigation({ paper, position, length, previous, next });
  const body = $("#modal-body");
  const dialog = $("#modal");
  const oldFocus = body.contains(document.activeElement) ? document.activeElement : null;
  const focusKey = oldFocus?.dataset.copyCite ? "[data-copy-cite=\"" + oldFocus.dataset.copyCite + "\"]"
    : oldFocus?.hasAttribute("data-list") ? "[data-list]"
    : oldFocus?.hasAttribute("data-compare") ? "[data-compare]" : "";
  const openCitations = $$(".citation", body).map((details) => details.open);
  const scrollTop = dialog.scrollTop;
  const links = sourceLinks(paper);
  const directoryMayBeStale = [...getFailedLoads().values()].some((failure) => failure.status === 404);
  const relatedLists = [["同会议与轨道", related.venueTrack], ["同作者", related.author], ["同研究方向", related.topic]];
  body.innerHTML = `<header class="reader-heading">
    <h2 id="paper-title" tabindex="-1">${renderRichText(paper.title, "", false)}</h2>
    <div class="paper-meta">${metadata(paper)}</div>
    <div class="row reader-translation"><button class="btn primary" type="button" data-translate-paper>翻译</button></div>
    <div class="row reader-actions">${links[0] ? externalLink("查看原文", links[0][1]) : ""}<button class="btn" type="button" data-copy-cite="bib">复制 BibTeX</button><button class="btn" type="button" data-list="${esc(paper.id)}"></button><button class="btn" type="button" data-compare="${esc(paper.id)}"></button></div>
  </header>
  <section class="reader-section" aria-labelledby="abstract-title"><h3 id="abstract-title">摘要</h3>
    <div class="full-abstract">${paper.abstract ? renderRichText(paper.abstract) : '<p class="muted">数据源未提供摘要。</p>'}</div>
  </section>
  <section class="reader-section" aria-labelledby="paper-links-title"><h3 id="paper-links-title">论文来源</h3>
    <p class="muted paper-id">论文 ID <code>${esc(paper.id)}</code></p>
    ${links.length ? `<div class="row source-links">${links.map(([label, href]) => externalLink(label, href)).join("")}</div>` : '<p class="muted">数据源未提供原文链接。</p>'}
  </section>
  <section class="reader-section" aria-labelledby="citations-title"><h3 id="citations-title">引用</h3>
    <details class="citation" open><summary>BibTeX</summary><pre tabindex="0" aria-label="BibTeX 引用文本">${esc(bibtex(paper))}</pre></details>
    <details class="citation"><summary>RIS</summary><button class="btn" type="button" data-copy-cite="ris">复制 RIS</button><pre tabindex="0" aria-label="RIS 引用文本">${esc(ris(paper))}</pre></details>
  </section>
  ${relatedLists.some(([, list]) => list.length) ? `<section class="reader-section" aria-labelledby="related-title"><h3 id="related-title">相关论文</h3><p class="muted">来自已加载论文</p>
    ${relatedLists.filter(([, list]) => list.length).map(([title, list]) => `<details class="related"><summary>${title} · ${list.length} 篇</summary><ul>${list.map((item) => `<li>${localPaperLink(item)}<span>${esc(item.venue)} · ${item.year}</span></li>`).join("")}</ul></details>`).join("")}
  </section>` : ""}`;
  if (directoryMayBeStale) $(".reader-heading", body).append(buildReaderRecoveryNotice());
  if (paper.authors.length) $("#paper-title").after(authorLine(paper, Infinity));
  enableLocalScroll(body);
  const list = $("[data-list]", body), compareButton = $("[data-compare]", body);
  paintToggle(list, getLibrary().has(paper.id), "list");
  paintToggle(compareButton, comparison.has(paper.id), "compare");
  $("[data-translate-paper]", body).onclick = (event) => {
    document.dispatchEvent(
      new CustomEvent("acp:translate-open", { detail: { paper, origin: event.currentTarget } }),
    );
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
  $$(".citation", body).forEach((details, index) => { details.open = openCitations[index] ?? details.open; });
  readerRenderedPaper = paper;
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
      const restore = () => {
        if (dialog.open && readerId === paper.id && dialog.scrollTop === 0) {
          dialog.scrollTop = savedPosition;
          lastReaderScrollTop = dialog.scrollTop;
        }
      };
      let restoreTimer;
      const finishRestore = (event) => {
        if (event && event.target !== dialog) return;
        dialog.removeEventListener("animationend", finishRestore);
        clearTimeout(restoreTimer);
        restore();
      };
      dialog.addEventListener("animationend", finishRestore);
      restoreTimer = setTimeout(finishRestore, 250);
      requestAnimationFrame(restore);
    }
  }
  else {
    if (focusKey) $(focusKey, body)?.focus({ preventScroll: true });
    dialog.scrollTop = scrollTop;
  }
}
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
    open: openReader,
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

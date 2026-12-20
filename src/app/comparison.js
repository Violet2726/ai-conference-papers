import { $, $$, announce, closeDialog, csvCell, dialogOrigins, download, enableLocalScroll, icon, openDialog, plainClick } from "./ui.js";
import { escapeHTML as esc, cleanLatex, firstSentence, renderRichText } from "../paper-format.js";
import { externalLink, sourceLinks, displayCategoryValue } from "./paper-sources.js";
import { validStoredPaper as validPaper } from "./storage.js";

export const COMPARE_LIMIT = 5;

const FIELDS = Object.freeze([
  ["会议", "venue"], ["年份", "year"], ["轨道", "track"],
  ["报告形式", "presentation"], ["研究方向", "topic"], ["作者", "authors"],
]);

function comparisonSourceSnapshot(paper) {
  return {
    id: paper.id,
    title: paper.title || "",
    abstract: paper.abstract || "",
  };
}

function beginComparisonTranslationLookup(revisions, paperId) {
  const revision = (revisions.get(paperId) || 0) + 1;
  revisions.set(paperId, revision);
  return revision;
}

function refreshComparisonPaper(selected, revisions, translations, paper) {
  if (!selected.has(paper.id)) return false;
  selected.set(paper.id, paper);
  beginComparisonTranslationLookup(revisions, paper.id);
  translations.delete(paper.id);
  return true;
}

function lookupComparisonTranslation({
  paper, source, revision, selected, revisions, getTranslation, apply,
}) {
  return Promise.resolve()
    .then(() => getTranslation?.(paper))
    .then((translation) => {
      if (revisions.get(source.id) !== revision ||
          selected.get(source.id) !== paper ||
          paper.id !== source.id || (paper.title || "") !== source.title ||
          (paper.abstract || "") !== source.abstract) return null;
      const current = translation || null;
      apply(current);
      return current;
    })
    .catch(() => null);
}

export function createComparison({ store, getView, onChange, openReader, getSummaryTranslation, getAbstractLang, setAbstractLang, getNote }) {
  // A working set assembled across searches, like the reading list: it
  // persists as paper snapshots (at most five, ~10 KB), so a reload or
  // a second tab keeps the papers instead of discarding the selection.
  const key = store.keys.compare;
  const selected = new Map(store.readArray(key, validPaper)
    .slice(0, COMPARE_LIMIT).map((paper) => [paper.id, paper]));
  const expandedAbstracts = new Set();
  const translationLookupRevisions = new Map();
  // Digest-verified cached translations, filled as they resolve. The
  // comparison abstract is the same bilingual reading surface as the
  // reader's — same 中文 / 原文 / 对照 choice, persisted in one place —
  // so a paper translated for reading stays translated for comparing.
  const translations = new Map();
  let abstractLang = "zh";

  // limit truncates authors for display only; exports and same-field
  // detection call without it and keep the complete list.
  function values(paper, field, limit = Infinity) {
    if (field !== "authors") return paper[field] == null ? "" : String(paper[field]);
    const shown = paper.authors.slice(0, limit).join(", ");
    return paper.authors.length > limit ? `${shown}, 等 ${paper.authors.length} 位作者` : shown;
  }

  function abstractBlocks(paper, opened) {
    const translated = translations.get(paper.id)?.abstract;
    const zh = translated && abstractLang !== "en"
      ? `<div class="compare-abstract-text" lang="zh-CN">${renderRichText(translated, "", opened)}</div>` : "";
    const en = paper.abstract && (!translated || abstractLang !== "zh")
      ? `<div class="compare-abstract-text" lang="en">${renderRichText(paper.abstract, "", opened)}</div>` : "";
    return zh + en;
  }

  // Repaint abstracts in place: language switches and late-arriving
  // translations must not reset scroll, focus, or expanded state.
  function paintAbstracts(paperId = null) {
    const region = $("#compare-body");
    const oldScroll = [region.scrollLeft, region.scrollTop];
    const focused = document.activeElement;
    let focusRestore = null;
    for (const paper of selected.values()) {
      if (paperId && paper.id !== paperId) continue;
      const opened = expandedAbstracts.has(paper.id);
      for (const element of $$(`.compare-abstract[data-paper-id="${CSS.escape(paper.id)}"], .compare-mobile-abstract-text[data-paper-id="${CSS.escape(paper.id)}"]`, region)) {
        const localScroll = [element.scrollLeft, element.scrollTop];
        if (!focusRestore && element.contains(focused)) {
          const link = focused.closest?.("a");
          if (link) {
            focusRestore = {
              element,
              href: link.getAttribute("href"),
              target: link.getAttribute("target"),
            };
          }
        }
        element.innerHTML = abstractBlocks(paper, opened);
        enableLocalScroll(element);
        element.scrollTo(localScroll[0], localScroll[1]);
      }
    }
    const anyTranslated = [...selected.keys()].some((id) => translations.get(id)?.abstract);
    $(".compare-abstract-lang").hidden = !anyTranslated;
    for (const input of $$("[name=compare-abstract-lang]")) input.checked = input.value === abstractLang;
    if (focusRestore && !focused.isConnected) {
      const replacement = $$("a", focusRestore.element).find((link) =>
        link.getAttribute("href") === focusRestore.href &&
        link.getAttribute("target") === focusRestore.target);
      replacement?.focus({ preventScroll: true });
    }
    region.scrollTo(oldScroll[0], oldScroll[1]);
  }

  function applyComparisonTranslation(paper, translation) {
    if (selected.get(paper.id) !== paper) return;
    const oldAbstract = translations.get(paper.id)?.abstract || "";
    const oldScroll = [$("#compare-body").scrollLeft, $("#compare-body").scrollTop];
    if (translation?.abstract || translation?.title) translations.set(paper.id, translation);
    else translations.delete(paper.id);
    const region = $("#compare-body");
    for (const link of $$(`.compare-paper-title[data-compare-reader="${CSS.escape(paper.id)}"]`, region)) {
      let line = link.nextElementSibling;
      if (!line?.classList.contains("compare-title-translation")) line = null;
      if (!translation?.title) {
        line?.remove();
        continue;
      }
      if (!line) {
        line = document.createElement("p");
        line.className = "compare-title-translation";
        line.lang = "zh-CN";
        line.dataset.paperId = paper.id;
        link.after(line);
      }
      line.innerHTML = renderRichText(translation.title, "", false);
    }
    if (oldAbstract !== (translation?.abstract || "")) paintAbstracts(paper.id);
    region.scrollTo(oldScroll[0], oldScroll[1]);
  }

  function refreshComparisonTranslations(papers) {
    for (const paper of papers) {
      const source = comparisonSourceSnapshot(paper);
      const revision = beginComparisonTranslationLookup(
        translationLookupRevisions, paper.id,
      );
      lookupComparisonTranslation({
        paper, source, revision, selected, revisions: translationLookupRevisions,
        getTranslation: getSummaryTranslation,
        apply: (translation) => applyComparisonTranslation(paper, translation),
      });
    }
  }

  // Mutations are intents applied to the last committed value under
  // the storage lock: two tabs picking different papers merge, and the
  // cap is judged against the committed set, not this tab's stale
  // view. Painting is optimistic; on settle this tab adopts the
  // committed set, carrying any change another tab made meanwhile.
  const fullMessage = `最多可同时比较 ${COMPARE_LIMIT} 篇论文。请先取消一篇。`;
  let persistSeq = 0;
  let pendingPersists = 0;
  function adoptCommitted(addedId = "") {
    if (!store.isTemporary(key)) store.forget(key);
    const committed = store.readArray(key, validPaper).slice(0, COMPARE_LIMIT);
    const ids = [...selected.keys()];
    if (committed.length === ids.length && committed.every((paper, index) => paper.id === ids[index])) {
      for (const paper of committed) selected.set(paper.id, paper);
      return;
    }
    const rejected = addedId && !committed.some((paper) => paper.id === addedId);
    selected.clear();
    for (const paper of committed) selected.set(paper.id, paper);
    onChange();
    renderTray();
    if ($("#compare-modal").open) {
      if (selected.size < 2) $("#compare-modal").close();
      else render();
    }
    if (rejected) announce(fullMessage);
  }
  function persist(mutate, addedId = "") {
    const seq = ++persistSeq;
    pendingPersists++;
    store.updateArray(key, validPaper, mutate)
      .then(() => { if (seq === persistSeq) adoptCommitted(addedId); })
      .catch(() => {})
      .finally(() => { pendingPersists--; });
  }
  // Follow another tab's change; while a write here is in flight, its
  // settle adopts the freshest committed value instead.
  window.addEventListener("storage", (event) => {
    if (event.key !== key && event.key !== null) return;
    if (event.key && store.isTemporary(event.key)) return;
    if (!pendingPersists) adoptCommitted();
  });

  const persistRemove = (id) => persist((stored) => stored.filter((item) => item.id !== id));
  function toggle(paper) {
    // Announce like the reading-list toggle: the X key and the card
    // buttons change state away from the focused control, and the tray
    // count alone never reaches a screen reader.
    let added;
    if (selected.has(paper.id)) {
      selected.delete(paper.id);
      persistRemove(paper.id);
      added = false;
    } else if (selected.size === COMPARE_LIMIT) {
      announce(fullMessage);
      return;
    } else {
      selected.set(paper.id, paper);
      persist((stored) => stored.some((item) => item.id === paper.id) || stored.length >= COMPARE_LIMIT
        ? stored : [...stored, paper], paper.id);
      added = true;
    }
    onChange();
    renderTray();
    announce(`${added ? "已加入比较" : "已移出比较"}（已选 ${selected.size}/${COMPARE_LIMIT} 篇）`);
  }

  document.addEventListener("acp:results-rendered", () => renderTray());
  document.addEventListener("acp:view-changed", () => renderTray());
  function renderTray() {
    $("#compare-tray").hidden = selected.size === 0;
    $("#compare-count").textContent = selected.size;
    // Selection survives paging; say how much of it is on this results
    // page so the set never feels lost between pages. That count only
    // means something in the search view: in the reading list or browse
    // view the results DOM is hidden, and counting it there reported
    // "本页 0 篇" while the selected papers sat visible in the list.
    // Outside search the tray states the total alone.
    const onPage = getView?.() === "search"
      ? $$("#results .card").filter((card) => selected.has(card.dataset.id)).length
      : null;
    $("#compare-page-count").textContent = selected.size && onPage !== null ? ` · 本页 ${onPage} 篇` : "";
    $("#compare-open-btn").disabled = selected.size < 2;
  }

  function render() {
    const lang = getAbstractLang?.();
    if (["zh", "en", "both"].includes(lang)) abstractLang = lang;
    const papers = [...selected.values()];
    const region = $("#compare-body");
    const oldScroll = [region.scrollLeft, region.scrollTop];
    $("#compare-title").textContent = `比较 ${papers.length} 篇论文`;
    const sameFields = FIELDS.filter(([, field]) => new Set(papers.map((paper) => values(paper, field))).size === 1);
    const showIdentical = $("#show-identical").checked;
    $("#show-identical").disabled = sameFields.length === 0;
    $("#compare-same-note").textContent = sameFields.length ? (showIdentical ? "相同项已显示。" : "相同项已收起。") : "所选论文的元数据存在差异。";
    const sharedFields = sameFields.filter(([, field]) => field === "venue" || field === "year");
    const sharedContext = !showIdentical && sharedFields.length
      ? `<p class="compare-shared">共同信息：${sharedFields.map(([label, field]) => `${label} ${esc(values(papers[0], field))}`).join(" · ")}</p>` : "";
    const renderCells = (label, cells, same = false) => `<tr${same ? ' class="same-attribute"' : ""}><th scope="row">${label}</th>${cells.map((value) => `<td>${value || '<span class="muted">未提供</span>'}</td>`).join("")}</tr>`;
    region.innerHTML = `${sharedContext}<table class="compare-table" style="--columns:${papers.length}">
       <thead><tr><th scope="col">论文</th>${papers.map((paper) => `<th scope="col"><a class="compare-paper-title" lang="en" data-compare-reader="${esc(paper.id)}" href="#paper=${encodeURIComponent(paper.id)}" title="在阅读器中打开">${renderRichText(paper.title, "", false)}</a><button class="text-btn" type="button" data-drop="${esc(paper.id)}" aria-label="移出比较：${esc(cleanLatex(paper.title))}">移出比较</button></th>`).join("")}</tr></thead>
      <tbody>${FIELDS.map(([label, field]) => {
        const same = sameFields.some(([, key]) => key === field);
        return same && !showIdentical ? "" : renderCells(label, papers.map((paper) => esc(displayCategoryValue(values(paper, field, 12)))), same);
      }).join("")}</tbody>
      <tbody><tr><th scope="row">摘要</th>${papers.map((paper) => {
        // Same progressive disclosure as the result card: the abstract is
        // clipped to two lines with a per-cell toggle. A full abstract per
        // column made this row ~500px tall and pushed every row below it
        // out of the dialog; the comparison is a scanning task, the full
        // text belongs in the reader one click away. The toggle reads and
        // writes the same expandedAbstracts store the card uses, so one
        // paper's abstract has one expanded state everywhere.
        const opened = expandedAbstracts.has(paper.id);
        return `<td>${paper.abstract
          ? `<div id="compare-abstract-${esc(paper.id)}" class="compare-abstract${opened ? " expanded" : ""}" data-paper-id="${esc(paper.id)}">${abstractBlocks(paper, opened)}</div><button class="text-btn compare-abstract-toggle" type="button" data-paper-id="${esc(paper.id)}" aria-expanded="${opened}" aria-controls="compare-abstract-${esc(paper.id)}" aria-label="${opened ? "收起摘要全文" : "展开摘要全文"}：${esc(cleanLatex(paper.title))}">${opened ? "收起" : "展开全文"}${icon("down", true)}</button>`
          : '<span class="muted">未提供</span>'}</td>`;
      }).join("")}</tr></tbody>
      ${papers.some((paper) => getNote?.(paper.id)) ? `<tbody>${renderCells("我的笔记", papers.map((paper) => getNote?.(paper.id) ? esc(getNote(paper.id)).replace(/\n/g, "<br>") : ""))}</tbody>` : ""}
      <tbody>${renderCells("原文链接", papers.map((paper) => sourceLinks(paper).map(([label, href]) => externalLink(label, href)).join("")))}</tbody></table>
      <div class="compare-mobile">
        <section class="compare-mobile-field compare-mobile-papers"><h3>摘要</h3>${papers.map((paper, index) => {
          const opened = expandedAbstracts.has(paper.id);
          const abstractId = `compare-mobile-abstract-${paper.id}`;
           return `<article class="compare-mobile-abstract" data-paper-id="${esc(paper.id)}"><div class="compare-mobile-paper-head"><p class="compare-mobile-paper-index">论文 ${index + 1}</p><button class="icon-btn compare-mobile-remove" type="button" data-drop="${esc(paper.id)}" aria-label="移出比较：${esc(cleanLatex(paper.title))}" title="移出比较">${icon("close")}</button></div><a class="compare-mobile-title compare-paper-title" lang="en" data-compare-reader="${esc(paper.id)}" href="#paper=${encodeURIComponent(paper.id)}" title="在阅读器中打开">${renderRichText(paper.title, "", false)}</a><div id="${esc(abstractId)}" class="compare-mobile-abstract-text${opened ? " expanded" : ""}" data-paper-id="${esc(paper.id)}">${paper.abstract ? abstractBlocks(paper, opened) : '<span class="muted">未提供摘要。</span>'}</div>${paper.abstract ? `<button class="text-btn compare-mobile-abstract-toggle" type="button" data-paper-id="${esc(paper.id)}" aria-expanded="${opened}" aria-controls="${esc(abstractId)}" aria-label="${opened ? "收起摘要全文" : "展开摘要全文"}：${esc(cleanLatex(paper.title))}">${opened ? "收起" : "展开全文"}${icon("down", true)}</button>` : ""}</article>`;
        }).join("")}</section>
        ${FIELDS.map(([label, field]) => {
          const same = sameFields.some(([, key]) => key === field);
          if (same && !showIdentical) return "";
          return `<section class="compare-mobile-field"><h3>${label}</h3>${papers.map((paper, index) => `<div><strong>论文 ${index + 1}</strong><p>${esc(displayCategoryValue(values(paper, field, 12))) || "未提供"}</p></div>`).join("")}</section>`;
        }).join("")}
        ${papers.some((paper) => getNote?.(paper.id)) ? `<section class="compare-mobile-field"><h3>我的笔记</h3>${papers.map((paper, index) => `<div><strong>论文 ${index + 1}</strong><p>${getNote?.(paper.id) ? esc(getNote(paper.id)).replace(/\n/g, "<br>") : "未提供"}</p></div>`).join("")}</section>` : ""}
        <section class="compare-mobile-field"><h3>原文链接</h3>${papers.map((paper, index) => `<div><strong>论文 ${index + 1}</strong><p>${sourceLinks(paper).map(([label, href]) => externalLink(label, href)).join("") || "未提供"}</p></div>`).join("")}</section>
      </div>`;
    const shortLabels = papers.map((paper, index) => {
      const plain = cleanLatex(paper.title.trim().replace(/\s+/g, " "));
      return {
        text: `论文 ${index + 1}`,
        accessible: `论文 ${index + 1}：${plain}`,
      };
    });
    $$(".compare-mobile-field", region).forEach((section) => {
      $$(":scope > div", section).forEach((value, index) => {
        if (!shortLabels[index]) return;
        const label = $("strong", value);
        if (label) { label.textContent = shortLabels[index].text; label.setAttribute("aria-label", shortLabels[index].accessible); }
      });
    });
    // Cached translations title each column in Chinese too, matching the
    // cards and reader; digest-verified, so changed source text never paints.
    refreshComparisonTranslations(papers);
    paintAbstracts();
    region.scrollTo(oldScroll[0], oldScroll[1]);
    if ($("#compare-modal").open) enableLocalScroll(region);
    for (const link of $$(".compare-paper-title[data-compare-reader]", region)) link.onclick = (event) => {
      if (!plainClick(event)) return;
      event.preventDefault();
      const paper = selected.get(link.dataset.compareReader);
      if (paper) openReader?.(paper.id, { from: "comparison", seed: paper, origin: link });
    };
    for (const button of $$("[data-drop]", region)) button.onclick = () => {
      const removedId = button.dataset.drop;
      const oldIndex = papers.findIndex((paper) => paper.id === removedId);
      selected.delete(removedId);
      persistRemove(removedId);
      onChange();
      renderTray();
      if (selected.size < 2) {
        const trigger = $$(`[data-compare]`).find((item) => item.dataset.compare === removedId && item.getClientRects().length && !item.disabled)
          || $("#compare-clear-btn");
        dialogOrigins.set($("#compare-modal"), trigger);
        closeDialog($("#compare-modal"), { getView });
        return;
      }
      const remaining = [...selected.values()];
      const nextId = remaining[Math.min(oldIndex, remaining.length - 1)].id;
      render();
      const nextButton = $$(`[data-drop]`, region).find((item) => item.dataset.drop === nextId && item.getClientRects().length);
      nextButton?.focus({ preventScroll: true });
    };
    // Abstract toggles update in place (same pattern as the card toggle):
    // no full re-render, so scroll position and focus survive the click.
    // Both layouts are in the DOM at once (CSS picks one), so a toggle
    // paints the desktop cell and the mobile article together — resizing
    // across the breakpoint must not resurrect the other layout's stale
    // collapsed state while the shared store says expanded.
    for (const button of $$(".compare-abstract-toggle, .compare-mobile-abstract-toggle", region)) button.onclick = () => {
      const paper = selected.get(button.dataset.paperId);
      if (!paper?.abstract) return;
      const nowOpen = !expandedAbstracts.has(paper.id);
      if (nowOpen) expandedAbstracts.add(paper.id);
      else expandedAbstracts.delete(paper.id);
      for (const content of $$(`.compare-abstract[data-paper-id="${CSS.escape(paper.id)}"], .compare-mobile-abstract-text[data-paper-id="${CSS.escape(paper.id)}"]`, region)) {
        content.classList.toggle("expanded", nowOpen);
        content.innerHTML = abstractBlocks(paper, nowOpen);
        // Re-evaluate on both expand and collapse: a formula that was a Tab
        // stop while expanded loses it again once the abstract is clipped.
        enableLocalScroll(content);
      }
      for (const toggle of $$(`.compare-abstract-toggle[data-paper-id="${CSS.escape(paper.id)}"], .compare-mobile-abstract-toggle[data-paper-id="${CSS.escape(paper.id)}"]`, region)) {
        toggle.setAttribute("aria-expanded", String(nowOpen));
        toggle.setAttribute("aria-label", (nowOpen ? "收起摘要全文：" : "展开摘要全文：") + cleanLatex(paper.title));
        toggle.innerHTML = (nowOpen ? "收起" : "展开全文") + icon("down", true);
      }
    };
  }

  $("#compare-clear-btn").onclick = () => {
    selected.clear();
    persist(() => []);
    onChange();
    renderTray();
    $(`#${getView()}-title`)?.focus({ preventScroll: true });
    announce("已清空比较选择");
  };
  // One open path for the tray button and the card C key; the origin is
  // where focus returns on close, so keyboard triage resumes on its card
  // instead of landing on the tray.
  function open(origin) {
    if (selected.size < 2) return false;
    $("#show-identical").checked = false;
    render();
    openDialog($("#compare-modal"), origin);
    enableLocalScroll($("#compare-body"));
    $("#compare-body").scrollTo(0, 0);
    return true;
  }
  $("#compare-open-btn").onclick = (event) => { open(event.currentTarget); };
  $("#show-identical").onchange = render;
  document.addEventListener("acp:summary-translations-cleared", () => {
    translations.clear();
    for (const paperId of selected.keys()) {
      beginComparisonTranslationLookup(translationLookupRevisions, paperId);
    }
    for (const line of $$(".compare-title-translation")) line.remove();
    paintAbstracts();
  });
  document.addEventListener("acp:summary-translation-ready", (event) => {
    if (!$("#compare-modal").open) return;
    const paper = selected.get(event.detail?.paperId);
    if (paper) refreshComparisonTranslations([paper]);
  });
  document.addEventListener("acp:summary-translations-synced", () => {
    if ($("#compare-modal").open) {
      refreshComparisonTranslations([...selected.values()]);
    }
  });
  for (const input of $$("[name=compare-abstract-lang]")) {
    input.onchange = () => {
      abstractLang = input.value;
      setAbstractLang?.(abstractLang);
      paintAbstracts();
    };
  }
  $("#compare-export").onclick = async () => {
    const papers = [...selected.values()];
    // The export carries the same cached translations the dialog shows,
    // resolved fresh so a just-translated paper is not left behind.
    const resolved = new Map(await Promise.all(papers.map(async (paper) => {
      try { return [paper.id, await getSummaryTranslation?.(paper)]; }
      catch { return [paper.id, null]; }
    })));
    const rows = [["属性", ...papers.map((paper) => paper.title)]];
    if (papers.some((paper) => resolved.get(paper.id)?.title)) {
      rows.push(["中文标题", ...papers.map((paper) => resolved.get(paper.id)?.title || "")]);
    }
    for (const [label, field] of FIELDS) rows.push([label, ...papers.map((paper) => displayCategoryValue(values(paper, field)))]);
    rows.push(["摘要首句", ...papers.map((paper) => firstSentence(paper.abstract))]);
    if (papers.some((paper) => resolved.get(paper.id)?.abstract)) {
      rows.push(["中文摘要", ...papers.map((paper) => resolved.get(paper.id)?.abstract || "")]);
    }
    if (papers.some((paper) => getNote?.(paper.id))) {
      rows.push(["我的笔记", ...papers.map((paper) => getNote?.(paper.id) || "")]);
    }
    for (const [label, field] of [["完整摘要", "abstract"], ["论文 ID", "id"], ["论文主页", "url"], ["PDF", "pdf_url"], ["DOI", "doi"], ["OpenReview ID", "openreview_id"]]) {
      rows.push([label, ...papers.map((paper) => values(paper, field))]);
    }
    download("compare.csv", rows.map((row) => row.map(csvCell).join(",")).join("\n"), "text/csv;charset=utf-8");
  };

  return Object.freeze({
    has: (id) => selected.has(id),
    get: (id) => selected.get(id),
    ids: () => [...selected.keys()],
    values: () => [...selected.values()],
    size: () => selected.size,
    refresh: (papers) => {
      const updates = papers.filter((paper) => selected.has(paper.id));
      if (!updates.length) return;
      for (const paper of updates) {
        refreshComparisonPaper(
          selected, translationLookupRevisions, translations, paper,
        );
      }
      // Persist corrected snapshots too, or the next session restores
      // the stale metadata. Mapping over the committed set cannot
      // resurrect a paper another tab removed meanwhile.
      persist((stored) => stored.map((item) => updates.find((paper) => paper.id === item.id) || item));
    },
    toggle,
    open,
    render,
    renderTray,
    isAbstractExpanded: (id) => expandedAbstracts.has(id),
    setAbstractExpanded: (id, expanded) => expanded ? expandedAbstracts.add(id) : expandedAbstracts.delete(id),
    fixture: Object.freeze({ selected, expandedAbstracts }),
  });
}

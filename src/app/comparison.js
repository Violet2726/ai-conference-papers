import { csvCell, download } from "./export.js";
import { $, $$, announce, dialogOrigins, enableLocalScroll, icon, openDialog, plainClick } from "./ui.js";
import { escapeHTML as esc, cleanLatex, renderRichText } from "../paper-format.js";
import { externalLink, sourceLinks, displayCategoryValue } from "./paper-sources.js";

const FIELDS = Object.freeze([
  ["会议", "venue"], ["年份", "year"], ["轨道", "track"],
  ["报告形式", "presentation"], ["研究方向", "topic"], ["作者", "authors"],
]);

export function createComparison({ getView, onChange, openReader, getSummaryTranslation }) {
  const selected = new Map();
  const expandedAbstracts = new Set();

  function values(paper, field) {
    return field === "authors" ? paper.authors.join(", ") : (paper[field] == null ? "" : String(paper[field]));
  }

  function toggle(paper) {
    if (selected.has(paper.id)) selected.delete(paper.id);
    else if (selected.size === 5) { announce("最多可同时比较 5 篇论文。请先取消一篇。"); return; }
    else selected.set(paper.id, paper);
    onChange();
    renderTray();
  }

  function renderTray() {
    $("#compare-tray").hidden = selected.size === 0;
    $("#compare-count").textContent = selected.size;
    $("#compare-open-btn").disabled = selected.size < 2;
  }

  function render() {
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
      <thead><tr><th scope="col">论文</th>${papers.map((paper) => `<th scope="col"><a class="compare-paper-title" data-compare-reader="${esc(paper.id)}" href="#paper=${encodeURIComponent(paper.id)}" title="在阅读器中打开">${renderRichText(paper.title, "", false)}</a><button class="text-btn" type="button" data-drop="${esc(paper.id)}" aria-label="移出比较：${esc(cleanLatex(paper.title))}">移出比较</button></th>`).join("")}</tr></thead>
      <tbody>${FIELDS.map(([label, field]) => {
        const same = sameFields.some(([, key]) => key === field);
        return same && !showIdentical ? "" : renderCells(label, papers.map((paper) => esc(displayCategoryValue(values(paper, field)))), same);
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
          ? `<div id="compare-abstract-${esc(paper.id)}" class="compare-abstract${opened ? " expanded" : ""}">${renderRichText(paper.abstract, "", opened)}</div><button class="text-btn compare-abstract-toggle" type="button" data-paper-id="${esc(paper.id)}" aria-expanded="${opened}" aria-controls="compare-abstract-${esc(paper.id)}">${opened ? "收起" : "展开全文"}${icon("down", true)}</button>`
          : '<span class="muted">未提供</span>'}</td>`;
      }).join("")}</tr></tbody>
      <tbody>${renderCells("原文链接", papers.map((paper) => sourceLinks(paper).map(([label, href]) => externalLink(label, href)).join("")))}</tbody></table>
      <div class="compare-mobile">
        <section class="compare-mobile-field compare-mobile-papers"><h3>摘要</h3>${papers.map((paper, index) => {
          const opened = expandedAbstracts.has(paper.id);
          const abstractId = `compare-mobile-abstract-${paper.id}`;
          return `<article class="compare-mobile-abstract" data-paper-id="${esc(paper.id)}"><div class="compare-mobile-paper-head"><p class="compare-mobile-paper-index">论文 ${index + 1}</p><button class="icon-btn compare-mobile-remove" type="button" data-drop="${esc(paper.id)}" aria-label="移出比较：${esc(cleanLatex(paper.title))}" title="移出比较">${icon("close")}</button></div><a class="compare-mobile-title compare-paper-title" data-compare-reader="${esc(paper.id)}" href="#paper=${encodeURIComponent(paper.id)}" title="在阅读器中打开">${renderRichText(paper.title, "", false)}</a><div id="${esc(abstractId)}" class="compare-mobile-abstract-text${opened ? " expanded" : ""}">${paper.abstract ? renderRichText(paper.abstract, "", opened) : '<span class="muted">未提供摘要。</span>'}</div>${paper.abstract ? `<button class="text-btn compare-mobile-abstract-toggle" type="button" data-paper-id="${esc(paper.id)}" aria-expanded="${opened}" aria-controls="${esc(abstractId)}">${opened ? "收起" : "展开全文"}${icon("down", true)}</button>` : ""}</article>`;
        }).join("")}</section>
        ${FIELDS.map(([label, field]) => {
          const same = sameFields.some(([, key]) => key === field);
          if (same && !showIdentical) return "";
          return `<section class="compare-mobile-field"><h3>${label}</h3>${papers.map((paper, index) => `<div><strong>论文 ${index + 1}</strong><p>${esc(displayCategoryValue(values(paper, field))) || "未提供"}</p></div>`).join("")}</section>`;
        }).join("")}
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
    for (const paper of papers) {
      Promise.resolve(getSummaryTranslation?.(paper)).then((translation) => {
        if (!translation?.title) return;
        for (const link of $$(`.compare-paper-title[data-compare-reader="${CSS.escape(paper.id)}"]`, region)) {
          if (link.nextElementSibling?.classList.contains("compare-title-translation")) continue;
          const line = document.createElement("p");
          line.className = "compare-title-translation";
          line.lang = "zh-CN";
          line.dataset.paperId = paper.id;
          line.innerHTML = renderRichText(translation.title, "", false);
          link.after(line);
        }
      }).catch(() => {});
    }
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
      onChange();
      renderTray();
      if (selected.size < 2) {
        const trigger = $$(`[data-compare]`).find((item) => item.dataset.compare === removedId && item.getClientRects().length && !item.disabled)
          || $("#compare-clear-btn");
        dialogOrigins.set($("#compare-modal"), trigger);
        $("#compare-modal").close();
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
    for (const button of $$(".compare-abstract-toggle", region)) button.onclick = () => {
      const paper = selected.get(button.dataset.paperId);
      if (!paper?.abstract) return;
      const nowOpen = button.getAttribute("aria-expanded") !== "true";
      const content = button.closest("td").querySelector(".compare-abstract");
      content.classList.toggle("expanded", nowOpen);
      content.innerHTML = renderRichText(paper.abstract, "", nowOpen);
      // Re-evaluate on both expand and collapse: a formula that was a Tab
      // stop while expanded loses it again once the abstract is clipped.
      enableLocalScroll(content);
      button.setAttribute("aria-expanded", String(nowOpen));
      button.innerHTML = (nowOpen ? "收起" : "展开全文") + icon("down", true);
      if (nowOpen) expandedAbstracts.add(paper.id);
      else expandedAbstracts.delete(paper.id);
    };
    for (const button of $$(".compare-mobile-abstract-toggle", region)) button.onclick = () => {
      const paper = selected.get(button.dataset.paperId);
      if (!paper?.abstract) return;
      const nowOpen = button.getAttribute("aria-expanded") !== "true";
      const content = button.closest(".compare-mobile-abstract").querySelector(".compare-mobile-abstract-text");
      content.classList.toggle("expanded", nowOpen);
      content.innerHTML = renderRichText(paper.abstract, "", nowOpen);
      enableLocalScroll(content);
      button.setAttribute("aria-expanded", String(nowOpen));
      button.innerHTML = (nowOpen ? "收起" : "展开全文") + icon("down", true);
      if (nowOpen) expandedAbstracts.add(paper.id);
      else expandedAbstracts.delete(paper.id);
    };
  }

  $("#compare-clear-btn").onclick = () => {
    selected.clear();
    onChange();
    renderTray();
    $(`#${getView()}-title`)?.focus({ preventScroll: true });
    announce("已清空比较选择");
  };
  $("#compare-open-btn").onclick = (event) => {
    if (selected.size < 2) return;
    $("#show-identical").checked = false;
    render();
    openDialog($("#compare-modal"), event.currentTarget);
    enableLocalScroll($("#compare-body"));
    $("#compare-body").scrollTo(0, 0);
  };
  $("#show-identical").onchange = render;
  document.addEventListener("acp:summary-translations-cleared", () => {
    for (const line of $$(".compare-title-translation")) line.remove();
  });
  $("#compare-export").onclick = () => {
    const papers = [...selected.values()];
    const rows = [["属性", ...papers.map((paper) => paper.title)]];
    for (const [label, field] of FIELDS) rows.push([label, ...papers.map((paper) => values(paper, field))]);
    rows.push(["摘要首句", ...papers.map((paper) => (paper.abstract || "").split(/(?<=[.!?])\s/)[0])]);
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
      for (const paper of papers) if (selected.has(paper.id)) selected.set(paper.id, paper);
    },
    toggle,
    render,
    renderTray,
    isAbstractExpanded: (id) => expandedAbstracts.has(id),
    setAbstractExpanded: (id, expanded) => expanded ? expandedAbstracts.add(id) : expandedAbstracts.delete(id),
    fixture: Object.freeze({ selected, expandedAbstracts }),
  });
}

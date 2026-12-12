import { bibtex, provenanceHeader, ris } from "../paper-format.js";
import { $, announce, openDialog } from "./ui.js";
import { sourceLinks } from "./paper-sources.js";

export const csvCell = (value) => '"' + String(value ?? "").replace(/"/g, '""') + '"';

export function download(name, value, type = "text/plain;charset=utf-8") {
  try {
    const link = document.createElement("a");
    const url = URL.createObjectURL(new Blob(Array.isArray(value) ? value : [value], { type }));
    link.href = url;
    link.download = name;
    document.body.append(link);
    try { link.click(); }
    finally {
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      link.remove();
    }
    announce(`已发起下载 ${name}`);
  } catch {
    announce("无法创建下载文件，请重试。", "error");
  }
}

export function createExporter({
  corpus,
  getReadingList,
  getListFilter,
  getSuccessfulSearch,
  getLastPage,
  getStaleSearch,
  searchScopeComplete,
  searchProgress,
  getManifestByKey,
  getManifest,
  isManifestRefreshing,
  shardLabel,
  corpusFilters,
  getSummaryTranslation,
  getTranslationCount,
  getNote,
  getNoteCount,
}) {
  let selection = null;
  let activeTask = null;

  async function copyText(value, feedback) {
    try {
      await navigator.clipboard.writeText(value);
      announce(feedback);
    } catch {
      const field = $("#copy-value");
      field.value = value;
      openDialog($("#copy-dialog"));
      field.focus();
      field.select();
    }
  }

  // The facts that make an export reproducible: when it was made, from
  // which query, against which index version, and how many papers it holds.
  // The query URL is the live address-bar URL for a results export (it
  // already encodes query, scope, filters and sort); a reading list has no
  // query, so its source is the list view itself. The manifest may lack a
  // revision (tolerated, see P1-11) — provenanceHeader omits it then.
  function provenanceFor(selection) {
    const manifest = getManifest?.();
    return {
      exportedAt: new Date().toISOString(),
      queryUrl: selection.isList
        ? `${location.origin}${location.pathname}?view=list`
        : location.href,
      indexRevision: manifest?.revision ?? null,
      indexUpdated: manifest?.updated ?? null,
      count: selection.count,
    };
  }

  // Cached title/abstract translations and personal notes are the
  // researcher's own working content, so the note and data formats
  // (Markdown, CSV, JSON) carry them in clearly named fields. BibTeX and
  // RIS stay exactly the published record — a citation must never
  // silently absorb a machine translation or a private judgment.
  // Translations arrive digest-verified from the caller; papers without
  // either export exactly as before.
  function formatPapers(papers, kind, provenance = null, translations = new Map(), notes = new Map()) {
    switch (kind) {
      case "bib": return papers.map(bibtex).join("\n\n");
      case "ris": return papers.map(ris).join("\n");
      case "md": return papers.map((paper) => {
        const meta = [`${paper.venue} ${paper.year}`, paper.track, paper.presentation, paper.topic].filter(Boolean);
        const sources = sourceLinks(paper).map(([label, href]) => `${label}：${href}`);
        const translation = translations.get(paper.id);
        return [`## ${paper.title}`, "", `- ${meta.join(" · ")}`, `- 作者：${paper.authors.join(", ")}`,
          ...(translation?.title ? [`- 中文标题：${translation.title}`] : []),
          ...sources.map((source) => "- " + source), "",
          ...(notes.get(paper.id) ? ["**我的笔记**", "", notes.get(paper.id), ""] : []),
          ...(translation?.abstract ? ["**中文摘要**", "", translation.abstract, "", "**原文摘要**", ""] : []),
          paper.abstract || "", ""].join("\n");
      }).join("\n");
      case "csv": {
        const columns = ["id", "venue", "year", "title", "authors", "track", "topic", "presentation", "url", "pdf_url", "doi", "openreview_id", "abstract"];
        // CSV has no comment syntax and its first line must stay the header
        // row, so the provenance facts ride as trailing columns instead —
        // same values on every row, readable by DictReader/pandas as-is.
        // title_zh/abstract_zh are always present (empty when untranslated)
        // so the schema is stable across exports.
        const rows = papers.map((paper) => [...columns.map((field) => csvCell(field === "authors" ? paper.authors.join("; ") : paper[field])),
          csvCell(translations.get(paper.id)?.title || ""), csvCell(translations.get(paper.id)?.abstract || ""),
          csvCell(notes.get(paper.id) || ""),
          ...(provenance ? [csvCell(provenance.exportedAt), csvCell(provenance.indexRevision ?? ""), csvCell(provenance.queryUrl)] : [])].join(","));
        return rows.join("\n");
      }
      default: return papers.map((paper) => {
        const translation = translations.get(paper.id);
        const note = notes.get(paper.id);
        if (!translation?.title && !translation?.abstract && !note) return JSON.stringify(paper);
        return JSON.stringify({ ...paper,
          ...(translation?.title || translation?.abstract
            ? { title_zh: translation.title || "", abstract_zh: translation.abstract || "" } : {}),
          ...(note ? { note } : {}) });
      }).join(",\n");
    }
  }

  function closeMenu() {
    $("#results-menu").open = false;
    $("#results-menu summary").focus({ preventScroll: true });
  }

  function release(task) {
    if (!task.snapshotId || task.released) return;
    task.released = true;
    corpus("export-end", { id: task.snapshotId }).catch(() => {});
  }

  $("#export-dialog").addEventListener("close", () => {
    if (!activeTask || activeTask.finished) return;
    activeTask.cancelled = true;
    release(activeTask);
    activeTask = null;
  });

  function open(isList) {
    const papers = isList ? getReadingList() : null;
    const search = getSuccessfulSearch();
    const count = isList ? papers.length : getLastPage().total;
    if (!isList && (!search || !searchScopeComplete(search) || getStaleSearch())) {
      const progress = searchProgress(search);
      announce(progress
        ? `检索范围尚未完成：已检索 ${progress.searched}/${progress.total} 届${progress.failed ? `，${progress.failed} 届加载失败` : ""}。`
        : "请先完成当前范围的检索。", "error");
      return;
    }
    if (!count) { announce("当前范围没有匹配结果，无法导出。"); return; }
    const scopeKeys = isList ? [] : [...search.scopeKeys];
    const manifestByKey = getManifestByKey();
    const scopeLabel = isList ? "" : `检索范围：${scopeKeys.map((key) => manifestByKey.get(key)).filter(Boolean).map(shardLabel).join("、")}。`;
    const sortLabel = { relevance: "相关度", "year-desc": "最新优先", "year-asc": "最旧优先", title: "标题 A–Z" }[isList ? "" : search.filters.sort] || "清单顺序";
    selection = {
      isList, papers, count, scopeLabel, sortLabel,
      // Export the search as shown: the read set frozen with it, so
      // papers read since do not shrink the export below its stated count.
      filters: search ? corpusFilters(search.filters, search.readIds, search.translations, search.notes) : null,
      keys: search ? [...search.keys] : [],
      scopeKeys,
    };
    if (activeTask) {
      activeTask.cancelled = true;
      release(activeTask);
      activeTask = null;
    }
    $("#export-download").disabled = false;
    $("#export-title").textContent = isList ? "导出阅读清单" : "导出匹配结果";
    // Name the index version up front: the file header carries it too, but
    // json has no in-file provenance, so its users only see it here.
    const manifest = getManifest?.();
    const indexNote = manifest?.revision
      ? `数据版本：${manifest.revision.slice(0, 7)}${manifest.updated ? `（${manifest.updated} 更新）` : ""}。` : "";
    const listFilter = isList ? getListFilter?.() : "";
    const filterLabel = listFilter ? `仅含阅读清单中${listFilter}的论文。` : "";
    const translationNote = getTranslationCount?.()
      ? "Markdown、CSV 与 JSON 会带上本机已缓存的中文标题与摘要（如有）；BibTeX 与 RIS 保持原文。" : "";
    const personalNote = getNoteCount?.()
      ? "Markdown、CSV 与 JSON 会带上你的论文笔记（如有）；BibTeX 与 RIS 不带笔记。" : "";
    $("#export-description").textContent = `导出 ${Number(count).toLocaleString("en-US")} 篇论文。${filterLabel}${scopeLabel}排序：${sortLabel}。${indexNote}${translationNote}${personalNote}`;
    openDialog($("#export-dialog"));
  }

  $("#export-results-btn").onclick = () => { closeMenu(); open(false); };
  $("#export-list-btn").onclick = () => open(true);
  $("#export-form").onsubmit = async (event) => {
    event.preventDefault();
    const fixedSelection = selection;
    if (!fixedSelection) return;
    const task = { selection: fixedSelection, snapshotId: null, released: false, cancelled: false, finished: false };
    activeTask = task;
    const isCurrent = () => activeTask === task && selection === fixedSelection && $("#export-dialog").open && !task.cancelled;
    const button = $("#export-download");
    const kind = $("#export-kind").value;
    let snapshotOpen = false;
    let snapshotId = null;
    button.disabled = true;
    try {
      const list = fixedSelection.isList ? fixedSelection.papers : null;
      // A directory revalidation applies the new manifest first and evicts
      // changed editions one by one; while it runs, the catalog and the
      // corpus disagree about which index version the loaded papers belong
      // to, so no snapshot taken now could be stamped honestly. Refuse and
      // let the user retry once it settles — a refresh is seconds at most.
      // Reading-list exports are exempt: their papers are saved snapshots,
      // not the current index, so a refresh cannot change what they hold.
      if (!list && isManifestRefreshing?.()) {
        announce("论文目录正在更新，请稍后再试。", "error");
        return;
      }
      // Capture the provenance before export-start, not after it resolves:
      // the stamp must describe the corpus state the snapshot is taken
      // from. Reading it after the await would let a refresh that lands
      // while export-start is in flight stamp the file with the new
      // revision while its rows are still the old build's.
      const provenance = provenanceFor(fixedSelection);
      const snapshot = list ? null : await corpus("export-start", fixedSelection);
      const count = list ? list.length : snapshot.count;
      snapshotId = snapshot?.id ?? null;
      snapshotOpen = !list;
      task.snapshotId = snapshotId;
      if (!isCurrent()) return;
      if (!count) { announce("当前没有可导出的论文。"); return; }
      if (count !== fixedSelection.count) throw new Error("导出快照与窗口显示的篇数不一致，请重新打开导出窗口。");
      const parts = [];
      parts.push(provenanceHeader(kind, provenance));
      if (kind === "json") parts.push("[\n");
      if (kind === "csv") parts.push("id,venue,year,title,authors,track,topic,presentation,url,pdf_url,doi,openreview_id,abstract,title_zh,abstract_zh,note,exported_at,index_revision,query_url\n");
      const separator = kind === "json" ? ",\n" : kind === "bib" ? "\n\n" : "\n";
      for (let offset = 0; offset < count; offset += 500) {
        if (!$("#export-dialog").open || fixedSelection !== selection) return;
        const papers = list ? list.slice(offset, offset + 500) : await corpus("export-batch", { id: snapshotId, offset, size: 500 });
        if (!isCurrent()) return;
        if (offset) parts.push(separator);
        let translations = new Map();
        if (["md", "csv", "json"].includes(kind) && getSummaryTranslation && getTranslationCount?.()) {
          translations = new Map((await Promise.all(papers.map(async (paper) => {
            try { return [paper.id, await getSummaryTranslation(paper)]; }
            catch { return [paper.id, null]; }
          }))).filter(([, translation]) => translation?.title || translation?.abstract));
          if (!isCurrent()) return;
        }
        const notes = ["md", "csv", "json"].includes(kind) && getNote && getNoteCount?.()
          ? new Map(papers.map((paper) => [paper.id, getNote(paper.id)]).filter(([, note]) => note))
          : new Map();
        parts.push(formatPapers(papers, kind, provenance, translations, notes));
        $("#export-description").textContent = `正在准备 ${Number(Math.min(offset + papers.length, count)).toLocaleString("en-US")} / ${Number(count).toLocaleString("en-US")} 篇论文…`;
        await new Promise((resolve) => setTimeout(resolve, 0));
      }
      if (!isCurrent()) return;
      if (kind === "json") parts.push("\n]");
      task.finished = true;
      $("#export-dialog").close();
      const type = { csv: "text/csv;charset=utf-8", json: "application/json", md: "text/markdown;charset=utf-8" }[kind];
      download(`${fixedSelection.isList ? "reading-list" : "results"}.${kind}`, parts, type);
    } catch (error) {
      if (isCurrent()) announce(error.message || "导出失败，请重试。", "error");
    } finally {
      if (snapshotOpen) release(task);
      if (activeTask === task) {
        if (fixedSelection === selection) button.disabled = false;
        activeTask = null;
      }
    }
  };

  return Object.freeze({
    open,
    cancel: () => { if (activeTask) { activeTask.cancelled = true; release(activeTask); activeTask = null; } },
    closeMenu,
    copyText,
    csvCell,
    download,
    formatPapers,
    fixture: Object.freeze({ get selection() { return selection; }, get task() { return activeTask; } }),
  });
}

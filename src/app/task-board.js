// The service task board: task state, history paging, polling, and
// task-card rendering. Services is the only authority for task state;
// this module keeps no browser-local task references and recovers
// everything from service history. The workbench closure owns the
// connection and form UI and injects them here.
import { cleanLatex, escapeHTML, safeHref } from "../paper-format.js";
import {
  delay, isLiveTask, serviceErrorText, stageLabel, taskLabel, usageText,
} from "./translation-service.js";

export function createTaskBoard({
  taskList, taskSection, historyMoreButton, servicesStatus,
  link, getFrontendVersion, getReaderPaper,
  isConnected, getCapabilities, errorMessage, status, announce, onTerminal,
}) {
  const tasks = new Map();
  const polling = new Set();
  let recentTasksInFlight = null;
  let lastRecentTasksAt = 0;
  // Keyset cursor into the service's task history: the (created_at, id)
  // of the oldest server page item fetched so far. Refreshing the first
  // page never moves it, so paging deeper survives progress refreshes;
  // it resets only on disconnect.
  let historyCursor = null;
  let historyExhausted = false;
  let historyLoading = false;
  const HISTORY_PAGE_SIZE = 20;

  function taskReaderPaperId(task) {
    return task?.source?.type === "paper"
      ? task.source.paper_id
      : task?.source?.reader_paper_id || "";
  }

  function taskBelongsToPaper(task, paper) {
    if (!paper?.id || taskReaderPaperId(task) !== paper.id) return false;
    const source = task.source || {};
    if (source.type === "paper") {
      if (source.manifest_sha256 && getFrontendVersion()?.manifest_sha256 &&
          source.manifest_sha256 !== getFrontendVersion().manifest_sha256) return false;
      if (source.title && cleanLatex(source.title) !== cleanLatex(paper.title)) return false;
      if (source.venue && source.venue !== paper.venue) return false;
      if (source.year && Number(source.year) !== Number(paper.year)) return false;
      return true;
    }
    const readerTitle = task.source?.reader_paper_title;
    return !readerTitle || cleanLatex(readerTitle) === cleanLatex(paper.title);
  }

  function renderReaderTasks(paper = getReaderPaper()) {
    if (!paper?.id) return;
    const html = [...tasks.values()]
      .filter((task) => taskBelongsToPaper(task, paper))
      .sort((a, b) => String(b.updated_at || b.created_at).localeCompare(String(a.updated_at || a.created_at)))
      .map(renderTask)
      .join("");
    document.dispatchEvent(new CustomEvent("acp:translation-tasks-updated", {
      detail: { paperId: paper.id, html },
    }));
  }


  function artifactFilename(task, kind) {
    const source = task.source || {};
    const title = cleanLatex(source.title || String(source.file_name || "uploaded-paper").replace(/\.pdf$/i, ""));
    const scope = task.requested_page_range
      ? `pp-${task.requested_page_range.start}-${task.requested_page_range.end}`
      : "full";
    const prefix = [source.venue, source.year, title]
      .filter(Boolean)
      .join("_")
      .normalize("NFKC")
      .replace(/[<>:"/\\|?*\u0000-\u001f]/g, "-")
      .replace(/\s+/g, "_")
      .replace(/_+/g, "_")
      .replace(/[. ]+$/g, "")
      .slice(0, 112) || "translated-paper";
    return `${prefix}_${scope}_${String(task.id || "").slice(0, 8)}_${kind}.pdf`;
  }

  function renderTask(task) {
    const percent = Math.max(0, Math.min(100, Number(task.progress?.percent || 0)));
    const source = task.source || {};
    const sourceName = cleanLatex(source.title || String(source.file_name || "上传的 PDF").replace(/\.pdf$/i, ""));
    const range = task.requested_page_range
      ? `第 ${task.requested_page_range.start}–${task.requested_page_range.end} 页`
      : "全文";
    const updated = task.updated_at ? new Date(task.updated_at).toLocaleString("zh-CN", { hour12: false }) : "";
    const expires = task.expires_at ? new Date(task.expires_at).toLocaleString("zh-CN", { hour12: false }) : "";
    const venueYear = [source.venue, source.year].filter(Boolean).join(" · ");
    const sourceType = source.type === "paper" ? "论文库 PDF" : "上传 PDF";
    const readerContext = source.type !== "paper" && source.reader_paper_title
      ? ` · 阅读上下文「${escapeHTML(source.reader_paper_title)}」`
      : "";
    const sourceHref = safeHref(source.landing_page || "");
    const sourceLink = sourceHref
      ? `<a href="${escapeHTML(sourceHref)}" target="_blank" rel="noopener noreferrer">原论文来源</a>`
      : "";
    // Losing contact is not a task failure, but it also does not prove
    // the task is still running: say when the shown progress was last
    // confirmed and that polling resumes on its own.
    const error = task.error
      ? `<p class="notice error">${escapeHTML(serviceErrorText(task.error.code, task.error.message))}</p>`
      : task._reconnect_needed && isLiveTask(task)
        ? `<p class="notice">与服务连接中断，进度截至${updated ? ` ${escapeHTML(updated)}` : "上次刷新"}；连接恢复后自动刷新。</p>` : "";
    const completedPages = task.progress?.page_count;
    const progressStage = task.status === "succeeded" && completedPages
      ? "全部页面已完成"
      : stageLabel(task.progress?.stage);
    // The engine reports no page until it reaches one; "第 0 / N 页" would
    // claim a position that does not exist, so show the percent instead.
    const currentPage = task.status === "succeeded" ? completedPages : task.progress?.page;
    const progress = [progressStage, completedPages && currentPage >= 1
      ? `第 ${currentPage} / ${completedPages} 页`
      : `${percent.toFixed(0)}%`].filter(Boolean).join(" · ");
    const usage = usageText(task.usage);
    const actions = [];
    if (isLiveTask(task)) {
      actions.push(`<button class="btn" type="button" data-task-cancel="${escapeHTML(task.id)}">取消</button>`);
      actions.push(`<button class="btn" type="button" data-task-refresh="${escapeHTML(task.id)}">刷新进度</button>`);
    }
    if (task.status === "succeeded") {
      const available = task.available_outputs ?? [];
      const missing = (task.outputs || []).filter((output) => !available.includes(output));
      if (missing.length) {
        actions.push(`<p class="muted translation-task-quality">${missing.map((output) => (output === "bilingual" ? "双语" : "中文")).join("、")} PDF 文件已不可用${available.length ? "；其余产物仍可下载。" : "。"}</p>`);
      }
      // One quality state from the service; reasons accumulate instead of
      // overwriting each other, and page numbers arrive already mapped to
      // the source paper.
      const review = task.quality_review || {};
      const reasons = Array.isArray(review.reasons) ? review.reasons : [];
      const pageList = (reason) => {
        const source = (reason.source_pages || []).filter(Number.isInteger);
        const output = (reason.output_pages || []).filter(Number.isInteger);
        // Whole-paper tasks flag most pages at once; a run of pages is
        // one range to the reader, not thirteen page names. Mapped
        // (selected-page) lists keep their per-page correspondence.
        if (source.length > 2 && source.every((page, i) => !output[i] || output[i] === page)) {
          const ranges = [];
          for (const page of [...source].sort((a, b) => a - b)) {
            const last = ranges[ranges.length - 1];
            if (last && page === last[1] + 1) last[1] = page;
            else if (!last || page !== last[1]) ranges.push([page, page]);
          }
          const labels = ranges.map(([from, to]) => from === to
            ? `第 ${from} 页` : `第 ${from}–${to} 页`);
          return `：${labels.join("、")}`;
        }
        const labels = source.map((page, i) => output[i] && output[i] !== page
          ? `原文第 ${page} 页（输出 PDF 第 ${output[i]} 页）` : `第 ${page} 页`);
        return labels.length ? `：${labels.join("、")}` : "";
      };
      // Alignment wording follows the magnitude the service measured.
      // The contract's two numbers have different scopes: the block
      // count is summed over every listed page (source plus output),
      // while the share is the worst single page's. Severity therefore
      // follows the share alone — a whole-paper task accumulating
      // twenty small fragments across many pages is not "broadly
      // unproven", and one broad page must not label every listed
      // page broad. The service already graded materiality before
      // listing a page; this wording only scopes what it measured.
      // Missing magnitude (an older service) keeps the plain wording
      // rather than guessing a size.
      const alignmentNote = (reason) => {
        const count = reason.unverified_block_count;
        const share = reason.unverified_source_char_share;
        const pageCount = (reason.source_pages || reason.output_pages || [])
          .filter(Number.isInteger).length;
        if (!Number.isInteger(count) || typeof share !== "number") {
          return `对齐未经自动验证${pageList(reason)}，建议抽查${pageCount > 1 ? "这些页" : "该页"}排版与对应关系。`;
        }
        // Below half a percent the reason was driven by the output
        // side, so naming a source share would mislead.
        const sharePercent = Math.max(1, Math.round(share * 100));
        if (pageCount > 1) {
          const shareText = share >= 0.005
            ? `，其中单页最高约占原文 ${sharePercent}%` : "";
          const scope = share >= 0.2 ? "" : "部分内容";
          return `${scope}对齐未经自动验证${pageList(reason)}（共 ${pageCount} 页、${count} 个文本块${shareText}），建议抽查这些页的排版与对应关系。`;
        }
        const shareText = share >= 0.005 ? `，约占原文 ${sharePercent}%` : "";
        if (share >= 0.2) {
          return `大面积对齐未经自动验证${pageList(reason)}（共 ${count} 个文本块${shareText}），建议抽查该页排版与对应关系。`;
        }
        return `部分内容对齐未经自动验证${pageList(reason)}（共 ${count} 个文本块${shareText}），建议抽查该页排版与对应关系。`;
      };
      // Terminology drift names terms, not pages: the validated-row
      // corpus has no page attribution. An agreed rendering appearing
      // in a minority of its recurring rows is a prompt to look, not
      // proof of error — a synonym or pronominalised mention can be
      // faithful — so the wording reports the measured counts and
      // leaves the verdict to the reader.
      const terminologyNote = (reason) => {
        const terms = (Array.isArray(reason.terminology_terms) ? reason.terminology_terms : [])
          .filter((term) => term && typeof term.src === "string" && term.src &&
            typeof term.tgt === "string" && term.tgt &&
            Number.isInteger(term.source_rows) && Number.isInteger(term.rendered_rows))
          .slice(0, 10);
        const count = Number.isInteger(reason.terminology_term_count) &&
          reason.terminology_term_count > 0
          ? reason.terminology_term_count : terms.length;
        if (!count) return "部分术语的约定译法使用不一致，建议抽查术语一致性。";
        const listed = terms.map((term) =>
          `${escapeHTML(term.src)} → ${escapeHTML(term.tgt)}（${term.rendered_rows}/${term.source_rows} 处）`);
        const scope = terms.length && count > terms.length
          ? `，以下为其中 ${terms.length} 个` : "";
        const detail = listed.length ? `${scope}：${listed.join("；")}` : "";
        return `有 ${count} 个术语的约定译法仅在少数出现处使用${detail}。同义或代词化表达也可能是忠实翻译，建议抽查术语一致性。`;
      };
      // An unrecognized reason code is still a review flag from the
      // service; name it generically instead of silently dropping it.
      const notes = reasons.map((reason) => ({
        possible_untranslated: `图轴、公式标注或算法伪代码等短文本可能保留英文${pageList(reason)}。`,
        alignment_unverified: alignmentNote(reason),
        identifier_fidelity: `arXiv 编号、DOI 或链接等标识符在输出 PDF 中缺失或变形${pageList(reason)}，建议对照原文页核对。`,
        upstream_fallback_used: "有段落经回退处理。",
        pdf_links_not_fully_preserved: "部分 PDF 链接未能保留。",
        pdf_text_not_fully_searchable: `部分页面的中文无法通过 PDF 搜索定位${pageList(reason)}，阅读不受影响。`,
        pdf_rule_collision: `算法框边框等保留横线穿过译文文字${pageList(reason)}，文字本身未缺失，建议查看对应页面排版。`,
        terminology_inconsistent: terminologyNote(reason),
        no_translatable_content: "所选页均为按政策保留原文的内容（如参考文献），未产生中文译文。",
      }[reason.code] || `自动检查标记了需复核项（${escapeHTML(String(reason.code || "未知"))}）${pageList(reason)}。`));
      // Each reason is its own list item: a content flag on one page
      // (possible untranslated text) must stay findable next to a
      // checker-limitation note spanning many pages, not dissolve
      // into one paragraph of equal-weight sentences. The structural
      // check and the semantic disclaimer are separate lines again —
      // they state what ran and what was never claimed, not findings.
      const validationNote = {
        passed: "PDF 结构与页数检查通过。",
        failed: "PDF 结构与页数检查未通过。",
        not_run: "未运行 PDF 结构自动检查。",
        pending: "PDF 结构检查尚未完成。",
      }[task.pdf_validation_status] || "";
      const qualityLines = [];
      if (validationNote) qualityLines.push(`<p>${validationNote}</p>`);
      if (notes.length) {
        qualityLines.push(`<ul>${notes.map((note) => `<li>${note}</li>`).join("")}</ul>`);
      } else if (review.level === "ok") {
        qualityLines.push("<p>自动检查未发现需复核项。</p>");
      }
      if (review.level !== "retained_only") {
        qualityLines.push("<p>语义忠实度尚未验证；请对照原文审阅。</p>");
      }
      actions.push(`<div class="muted translation-task-quality">${qualityLines.join("")}</div>`);
      for (const output of available) {
        const retained = review.level === "retained_only" ? "（保留原文）" : "";
        actions.push(`<button class="btn" type="button" data-task-download="${escapeHTML(task.id)}" data-kind="${escapeHTML(output)}">下载${output === "bilingual" ? "双语" : "中文"} PDF${retained}</button>`);
      }
    }
    if (!isLiveTask(task)) {
      actions.push(`<button class="btn" type="button" data-task-retry="${escapeHTML(task.id)}">按原设置再次翻译</button>`);
      actions.push(`<button class="btn quiet" type="button" data-task-delete="${escapeHTML(task.id)}">删除任务文件</button>`);
    }
    const heading = task.status === "succeeded"
      ? { review: "已完成，需复核", retained_only: "已完成，未产生译文" }[task.quality_review?.level] || "已完成"
      : taskLabel(task.status);
    return `<article class="translation-task" data-task="${escapeHTML(task.id)}">
      <div class="translation-heading"><h4>${escapeHTML(sourceName)} · ${escapeHTML(range)}</h4><span>${escapeHTML(heading)}</span></div>
      <p class="muted translation-task-source">${escapeHTML(sourceType)}${venueYear ? ` · ${escapeHTML(venueYear)}` : ""}${readerContext}${sourceLink ? ` · ${sourceLink}` : ""}</p>
      ${isLiveTask(task) ? `<div class="translation-task-progress" role="progressbar" aria-label="翻译进度" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent.toFixed(0)}"><span style="width:${percent}%"></span></div>
      <p class="muted">${escapeHTML(progress)}${updated ? ` · 更新于 ${escapeHTML(updated)}` : ""}</p>` : ""}
      ${expires && task.status !== "expired" ? `<p class="muted">文件保留至 ${escapeHTML(expires)}。</p>` : ""}
      <details class="translation-task-usage"><summary>用量与质量记录</summary><p class="muted">${escapeHTML(usage)}${updated ? ` · 更新于 ${escapeHTML(updated)}` : ""}</p><p class="muted">源文件 SHA-256：${escapeHTML(task.source_sha256 || "未提供")}</p></details>${error}
      <div class="translation-task-actions">${actions.join("")}</div>
    </article>`;
  }

  function renderTasks() {
    const recent = [...tasks.values()]
      .sort((a, b) => String(b.updated_at).localeCompare(String(a.updated_at)))
      .map(renderTask);
    taskList.innerHTML = recent.join("");
    taskSection.hidden = recent.length === 0;
    // Older history is offered only when the connected service
    // advertises cursor paging; older services keep the recent window
    // plus locally referenced tasks, with no dead button.
    const canPageHistory = isConnected() &&
      getCapabilities()?.translations?.task_history_cursor === true &&
      historyCursor && !historyExhausted;
    historyMoreButton.hidden = !canPageHistory;
    historyMoreButton.disabled = historyLoading;
    historyMoreButton.textContent = historyLoading ? "正在加载…" : "加载更早任务";
  }

  function storeTask(task, connection) {
    if (!link.isCurrent(connection) || !task?.id) return;
    tasks.set(task.id, task);
    renderTasks();
    renderReaderTasks();
    if (isLiveTask(task)) pollTask(task.id, connection);
  }

  async function refreshRecentTasks(connection = link.snapshot()) {
    if (!link.isCurrent(connection)) return;
    if (recentTasksInFlight) return recentTasksInFlight;
    if (Date.now() - lastRecentTasksAt < 2500) return;
    recentTasksInFlight = (async () => {
    try {
      const recent = await link.request(connection, `/v1/translations?limit=${HISTORY_PAGE_SIZE}`);
      if (!link.isCurrent(connection)) return;
      if (!historyCursor && Array.isArray(recent) && recent.length) {
        const oldest = recent[recent.length - 1];
        historyCursor = { created_at: oldest.created_at, id: oldest.id };
        historyExhausted = recent.length < HISTORY_PAGE_SIZE;
      }
      for (const task of recent || []) tasks.set(task.id, task);
      lastRecentTasksAt = Date.now();
      renderTasks();
      renderReaderTasks();
      for (const task of recent || []) {
        if (isLiveTask(task)) pollTask(task.id, connection);
      }
    } catch (error) {
      if (!link.isCurrent(connection)) return;
      status(servicesStatus, errorMessage(error), "error");
    } finally {
      if (link.isCurrent(connection)) recentTasksInFlight = null;
    }
    })();
    return recentTasksInFlight;
  }

  async function loadOlderTasks(connection = link.snapshot()) {
    if (!link.isCurrent(connection) || historyLoading || !historyCursor || historyExhausted) return;
    if (connection.capabilities?.translations?.task_history_cursor !== true) return;
    historyLoading = true;
    renderTasks();
    try {
      const query = new URLSearchParams({
        limit: String(HISTORY_PAGE_SIZE),
        before_created_at: historyCursor.created_at,
        before_id: historyCursor.id,
      });
      const page = await link.request(connection, `/v1/translations?${query}`);
      if (!link.isCurrent(connection)) return;
      const items = Array.isArray(page) ? page : [];
      for (const task of items) {
        if (!tasks.has(task.id)) tasks.set(task.id, task);
      }
      if (items.length) {
        const oldest = items[items.length - 1];
        historyCursor = { created_at: oldest.created_at, id: oldest.id };
      }
      historyExhausted = items.length < HISTORY_PAGE_SIZE;
      renderTasks();
      renderReaderTasks();
      for (const task of items) {
        if (isLiveTask(task)) pollTask(task.id, connection);
      }
    } catch (error) {
      if (!link.isCurrent(connection)) return;
      status(servicesStatus, errorMessage(error), "error");
    } finally {
      if (link.isCurrent(connection)) {
        historyLoading = false;
        renderTasks();
      }
    }
  }

  // A paper's older tasks come from the service history filtered by
  // paper_id, not from browser-local references.
  async function loadPaperTasks(paper, connection = link.snapshot()) {
    if (!paper?.id || !link.isCurrent(connection)) return;
    if (connection.capabilities?.translations?.reader_paper_context !== true) return;
    try {
      const query = new URLSearchParams({ limit: "20", paper_id: paper.id });
      const items = await link.request(connection, `/v1/translations?${query}`);
      if (!link.isCurrent(connection)) return;
      for (const task of Array.isArray(items) ? items : []) {
        if (!tasks.has(task.id)) tasks.set(task.id, task);
        if (isLiveTask(task)) pollTask(task.id, connection);
      }
      renderReaderTasks(paper);
    } catch (error) {
      if (link.isCurrent(connection)) status(servicesStatus, errorMessage(error), "error");
    }
  }


  async function pollTask(id, connection = link.snapshot(), immediate = false) {
    if (!link.isCurrent(connection)) return;
    const pollId = `${connection.generation}:${id}`;
    if (polling.has(pollId)) return;
    polling.add(pollId);
    let waitMs = immediate ? 0 : 1000;
    let failures = 0;
    try {
      while (link.isCurrent(connection) && document.visibilityState !== "hidden") {
        await delay(waitMs);
        if (!link.isCurrent(connection) || document.visibilityState === "hidden") break;
        try {
          const task = await link.request(connection, `/v1/translations/${encodeURIComponent(id)}`);
          if (!link.isCurrent(connection)) break;
          tasks.set(id, task);
          renderTasks();
          renderReaderTasks();
          failures = 0;
          if (!isLiveTask(task)) {
            if (task.status === "succeeded") {
              announce(task.quality_review?.level === "review"
                ? "PDF 翻译已完成，有需复核项。" : "PDF 翻译已完成。");
            }
            else if (task.status === "failed") announce(serviceErrorText(task.error?.code, task.error?.message), "error");
            // The workbench status line still says "submitted" unless
            // the terminal state replaces it; the card alone is below
            // the form and easy to miss on return.
            onTerminal?.(task);
            break;
          }
          waitMs = 1500;
        } catch (error) {
          if (!link.isCurrent(connection)) break;
          // A 4xx answer is the service speaking, not a lost
          // connection: retrying cannot change it. A task that no
          // longer exists leaves the board instead of posing as a
          // running task behind a reconnect notice.
          if (error?.status >= 400 && error.status < 500 &&
              ![408, 429].includes(error.status)) {
            const task = tasks.get(id);
            if (error.code === "TASK_NOT_FOUND") {
              tasks.delete(id);
              renderTasks();
              renderReaderTasks();
              if (task) onTerminal?.({ ...task, status: "expired" });
            }
            status(servicesStatus, errorMessage(error), "error");
            announce(errorMessage(error), "error");
            break;
          }
          failures++;
          // One failed poll already makes the shown progress unconfirmed;
          // the card says so while polling retries with backoff. Polling
          // does not give up: a restarted service is picked up again
          // without the user hunting for a refresh button.
          const task = tasks.get(id);
          if (task && !task._reconnect_needed) {
            task._reconnect_needed = true;
            renderTasks();
            renderReaderTasks();
          }
          if (failures === 6) {
            status(servicesStatus, "与服务连接中断，进度可能过期；连接恢复后自动刷新。", "error");
            announce("与服务连接中断，进度可能过期；连接恢复后自动刷新。");
          }
          waitMs = Math.min(15000, 1000 * 2 ** failures);
        }
      }
    } finally {
      polling.delete(pollId);
    }
  }


  // Polling pauses while hidden; returning or coming online resumes it.
  function resumeLive() {
    if (document.visibilityState === "hidden") return;
    const snapshot = link.snapshot();
    if (!snapshot) return;
    for (const task of tasks.values()) {
      if (isLiveTask(task)) pollTask(task.id, snapshot, true);
    }
    void refreshRecentTasks(snapshot);
  }

  function reset() {
    recentTasksInFlight = null;
    lastRecentTasksAt = 0;
    tasks.clear();
    historyCursor = null;
    historyExhausted = false;
    historyLoading = false;
    renderTasks();
    renderReaderTasks();
  }

  return Object.freeze({
    get: (id) => tasks.get(id),
    values: () => tasks.values(),
    remove(id) {
      tasks.delete(id);
      renderTasks();
      renderReaderTasks();
    },
    reset,
    forgetRefreshThrottle: () => { lastRecentTasksAt = 0; },
    render: renderTasks,
    renderReader: renderReaderTasks,
    store: storeTask,
    refreshRecent: refreshRecentTasks,
    loadOlder: loadOlderTasks,
    loadPaper: loadPaperTasks,
    poll: pollTask,
    resumeLive,
    artifactFilename,
    renderTask,
    belongsToPaper: taskBelongsToPaper,
  });
}

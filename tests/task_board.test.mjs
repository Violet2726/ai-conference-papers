// Behavioural tests for the service task board (src/app/task-board.js):
// Services is the only authority for task state, so belonging is read
// from the task record, downloads follow per-kind availability, history
// paging walks the keyset cursor without moving it on refresh, and
// polling stops at a terminal state.
import { strict as assert } from "node:assert";
import test from "node:test";
import { createTaskBoard } from "../src/app/task-board.js";

const element = () => ({ innerHTML: "", hidden: false, disabled: false, textContent: "" });

function makeBoard({ pages = {}, capabilities = null } = {}) {
  const requests = [];
  let connection = { generation: 1, capabilities };
  const board = createTaskBoard({
    taskList: element(),
    taskSection: element(),
    historyMoreButton: element(),
    servicesStatus: element(),
    link: {
      snapshot: () => connection,
      isCurrent: (candidate) => candidate === connection,
      request: async (_connection, path) => {
        requests.push(path);
        const page = pages[path];
        if (page instanceof Error) throw page;
        return page ?? [];
      },
    },
    getFrontendVersion: () => ({ manifest_sha256: "abc" }),
    getReaderPaper: () => null,
    isConnected: () => true,
    getCapabilities: () => capabilities,
    errorMessage: (error) => error.message,
    status: () => {},
    announce: () => {},
  });
  return { board, connection, requests, reconnect() { connection = { generation: 2, capabilities }; } };
}

const task = (overrides = {}) => ({
  id: "task-1",
  status: "succeeded",
  source: { type: "upload", file_name: "paper.pdf" },
  outputs: ["bilingual", "monolingual"],
  available_outputs: ["bilingual", "monolingual"],
  progress: { percent: 100, page_count: 8 },
  updated_at: "2026-12-14T00:00:00Z",
  created_at: "2026-12-14T00:00:00Z",
  ...overrides,
});

test("belonging is read from the task record, not local refs", () => {
  const { board } = makeBoard();
  const paper = { id: "p1", title: "Attention", venue: "NeurIPS", year: 2017 };
  assert.equal(board.belongsToPaper(task({
    source: { type: "paper", paper_id: "p1", title: "Attention", venue: "NeurIPS", year: 2017, manifest_sha256: "abc" },
  }), paper), true);
  // A different data snapshot or title means it is not this paper's task.
  assert.equal(board.belongsToPaper(task({
    source: { type: "paper", paper_id: "p1", title: "Attention", manifest_sha256: "other" },
  }), paper), false);
  assert.equal(board.belongsToPaper(task({
    source: { type: "upload", reader_paper_id: "p1", reader_paper_title: "Attention" },
  }), paper), true);
  assert.equal(board.belongsToPaper(task({
    source: { type: "upload", reader_paper_id: "p2" },
  }), paper), false);
});

test("downloads follow per-kind availability, missing kinds are named", () => {
  const { board } = makeBoard();
  const html = board.renderTask(task({ available_outputs: ["monolingual"] }));
  assert.ok(html.includes('data-kind="monolingual"'));
  assert.ok(!html.includes('data-kind="bilingual"'), "lost output must not offer a dead download");
  assert.ok(html.includes("双语 PDF 文件已不可用"));
});

test("a translation fallback is visible in the completed task quality note", () => {
  const { board } = makeBoard();
  const html = board.renderTask(task({
    quality_review: { level: "review", reasons: [{ code: "upstream_fallback_used" }] },
  }));
  assert.ok(html.includes("有段落经回退处理"));
  assert.ok(html.includes("语义忠实度尚未验证"));
});

test("retained pseudocode or formula annotation pages are named in the completed task quality note", () => {
  const { board } = makeBoard();
  const html = board.renderTask(task({
    quality_review: { level: "review", reasons: [
      { code: "possible_untranslated", source_pages: [11, 13], output_pages: [11, 13] },
    ] },
  }));
  assert.ok(html.includes("图轴、公式标注或算法伪代码等短文本可能保留英文：第 11 页、第 13 页"));
  assert.ok(html.includes("语义忠实度尚未验证；请对照原文审阅"));
});

test("selected-page quality notes map output pages back to the source paper", () => {
  const { board } = makeBoard();
  const html = board.renderTask(task({
    quality_review: { level: "review", reasons: [
      { code: "possible_untranslated", source_pages: [19], output_pages: [1] },
      { code: "alignment_unverified", source_pages: [20], output_pages: [2] },
    ] },
  }));
  assert.ok(html.includes("原文第 19 页（输出 PDF 第 1 页）"));
  assert.ok(html.includes("语义忠实度尚未验证；请对照原文审阅"));
  // Alignment is its own note; it neither hides nor is hidden by the
  // untranslated-page note.
  assert.ok(html.includes("对齐未经自动验证：原文第 20 页（输出 PDF 第 2 页）"));
});

test("whole-paper quality notes compress page runs into ranges", () => {
  const { board } = makeBoard();
  const pages = [1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14];
  const html = board.renderTask(task({
    quality_review: { level: "review", reasons: [
      { code: "alignment_unverified", source_pages: pages, output_pages: pages },
    ] },
  }));
  assert.ok(html.includes("对齐未经自动验证：第 1–9 页、第 11–14 页"));
});

test("alignment notes are worded by the magnitude the service measured", () => {
  const { board } = makeBoard();
  // A few blocks covering part of a page: named as partial, with size.
  // The block count sums over the listed pages while the share is the
  // worst single page's; both scopes are named as such.
  const partial = board.renderTask(task({
    quality_review: { level: "review", reasons: [
      { code: "alignment_unverified", source_pages: [12, 13], output_pages: [12, 13],
        unverified_block_count: 7, unverified_source_char_share: 0.0596 },
    ] },
  }));
  assert.ok(partial.includes("部分内容对齐未经自动验证：第 12 页、第 13 页（共 2 页、7 个文本块，其中单页最高约占原文 6%）"));
  assert.ok(!partial.includes("大面积"));
  // One broad page among several must not label the whole set broad:
  // the contract cannot say how many listed pages are broad.
  const mixed = board.renderTask(task({
    quality_review: { level: "review", reasons: [
      { code: "alignment_unverified", source_pages: [4, 5], output_pages: [4, 5],
        unverified_block_count: 38, unverified_source_char_share: 0.5702 },
    ] },
  }));
  assert.ok(mixed.includes("对齐未经自动验证：第 4 页、第 5 页（共 2 页、38 个文本块，其中单页最高约占原文 57%），建议抽查这些页"));
  assert.ok(!mixed.includes("大面积"));
  assert.ok(!mixed.includes("逐页"));
  // A single broadly unproven page still reads as broad, not a fragment.
  const broad = board.renderTask(task({
    quality_review: { level: "review", reasons: [
      { code: "alignment_unverified", source_pages: [4], output_pages: [4],
        unverified_block_count: 38, unverified_source_char_share: 0.5702 },
    ] },
  }));
  assert.ok(broad.includes("大面积对齐未经自动验证：第 4 页（共 38 个文本块，约占原文 57%），建议抽查该页"));
  // Output-driven reasons carry a near-zero source share; naming it
  // would mislead, so only the block count is shown.
  const outputSide = board.renderTask(task({
    quality_review: { level: "review", reasons: [
      { code: "alignment_unverified", source_pages: [12], output_pages: [12],
        unverified_block_count: 2, unverified_source_char_share: 0 },
    ] },
  }));
  assert.ok(outputSide.includes("部分内容对齐未经自动验证：第 12 页（共 2 个文本块）"));
  assert.ok(!outputSide.includes("约占原文"));
});

test("a whole-paper alignment aggregate does not drown the content flag", () => {
  const { board } = makeBoard();
  // Shape of the real Adam full-paper task: one possible-untranslated
  // page, alignment unverified on six pages totalling 47 blocks with
  // the worst page at 23%, plus an upstream fallback. The aggregate
  // block count must not escalate the alignment note to "broad /
  // check every page", and each reason stays its own list item so
  // the page-8 content flag remains findable.
  const html = board.renderTask(task({
    pdf_validation_status: "passed",
    quality_review: { level: "review", reasons: [
      { code: "possible_untranslated", source_pages: [8], output_pages: [8] },
      { code: "alignment_unverified", source_pages: [2, 4, 5, 12, 13, 14],
        output_pages: [2, 4, 5, 12, 13, 14],
        unverified_block_count: 47, unverified_source_char_share: 0.2304 },
      { code: "upstream_fallback_used", source_pages: [], output_pages: [] },
    ] },
  }));
  assert.ok(html.includes(
    "<li>图轴、公式标注或算法伪代码等短文本可能保留英文：第 8 页。</li>"));
  assert.ok(html.includes(
    "<li>对齐未经自动验证：第 2 页、第 4–5 页、第 12–14 页（共 6 页、47 个文本块，其中单页最高约占原文 23%），建议抽查这些页的排版与对应关系。</li>"));
  assert.ok(html.includes("<li>有段落经回退处理。</li>"));
  assert.ok(!html.includes("大面积"), "aggregate blocks must not read as broad");
  assert.ok(!html.includes("逐页"), "no every-page alarm from an aggregate");
  // Structural check and semantic disclaimer are lines of their own,
  // outside the findings list.
  assert.ok(html.includes("<p>PDF 结构与页数检查通过。</p>"));
  assert.ok(html.includes("<p>语义忠实度尚未验证；请对照原文审阅。</p>"));
});

test("deformed identifiers are named with mapped pages, never as a raw code", () => {
  const { board } = makeBoard();
  const html = board.renderTask(task({
    quality_review: { level: "review", reasons: [
      { code: "identifier_fidelity", source_pages: [1, 19], output_pages: [1, 2] },
    ] },
  }));
  assert.ok(html.includes(
    "arXiv 编号、DOI 或链接等标识符在输出 PDF 中缺失或变形：第 1 页、原文第 19 页（输出 PDF 第 2 页），建议对照原文页核对。"));
  assert.ok(!html.includes("identifier_fidelity"), "raw reason code must not reach the card");
  // Retained-only selections surface the same flag; the service maps
  // pages even when no Chinese was produced.
  const retained = board.renderTask(task({
    quality_review: { level: "retained_only", reasons: [
      { code: "no_translatable_content", source_pages: [], output_pages: [] },
      { code: "identifier_fidelity", source_pages: [10], output_pages: [1] },
    ] },
  }));
  assert.ok(retained.includes("标识符在输出 PDF 中缺失或变形：原文第 10 页（输出 PDF 第 1 页）"));
  assert.ok(!retained.includes("identifier_fidelity"));
});

test("unsearchable-text pages are named without failing the task", () => {
  const { board } = makeBoard();
  const html = board.renderTask(task({
    quality_review: { level: "review", reasons: [
      { code: "pdf_text_not_fully_searchable", source_pages: [10], output_pages: [10] },
    ] },
  }));
  assert.ok(html.includes("部分页面的中文无法通过 PDF 搜索定位：第 10 页"));
});

test("a retained rule striking through translated text names its pages, never a raw code", () => {
  const { board } = makeBoard();
  const html = board.renderTask(task({
    quality_review: { level: "review", reasons: [
      { code: "pdf_rule_collision", source_pages: [20], output_pages: [2] },
    ] },
  }));
  assert.ok(html.includes(
    "算法框边框等保留横线穿过译文文字：原文第 20 页（输出 PDF 第 2 页），文字本身未缺失，建议查看对应页面排版。"));
  assert.ok(!html.includes("pdf_rule_collision"), "raw reason code must not reach the card");
});

test("terminology drift names the terms and counts, without inventing pages", () => {
  const { board } = makeBoard();
  const html = board.renderTask(task({
    quality_review: { level: "review", reasons: [
      { code: "terminology_inconsistent", source_pages: [], output_pages: [],
        terminology_term_count: 2,
        terminology_terms: [
          { src: "attention head", tgt: "注意力头", source_rows: 6, rendered_rows: 1 },
          { src: "embedding", tgt: "嵌入", source_rows: 5, rendered_rows: 2 },
        ] },
    ] },
  }));
  assert.ok(html.includes(
    "有 2 个术语的约定译法仅在少数出现处使用：attention head → 注意力头（1/6 处）；embedding → 嵌入（2/5 处）。" +
    "同义或代词化表达也可能是忠实翻译，建议抽查术语一致性。"));
  assert.ok(!html.includes("terminology_inconsistent"), "raw reason code must not reach the card");
  assert.ok(!html.includes("第  页"), "the row corpus has no page attribution to name");
  // More drifted terms than the bounded worst list: the count stays
  // the service's, and the listed subset is named as a subset.
  const terms = Array.from({ length: 10 }, (_, i) => ({
    src: `term-${i}`, tgt: `译法-${i}`, source_rows: 4, rendered_rows: 1,
  }));
  const many = board.renderTask(task({
    quality_review: { level: "review", reasons: [
      { code: "terminology_inconsistent", terminology_term_count: 12, terminology_terms: terms },
    ] },
  }));
  assert.ok(many.includes("有 12 个术语的约定译法仅在少数出现处使用，以下为其中 10 个：term-0 → 译法-0（1/4 处）"));
  assert.ok(many.includes("term-9 → 译法-9（1/4 处）"));
  // Term text is service data, not markup; a malformed reason from an
  // older service still reads as a review prompt instead of crashing.
  const hostile = board.renderTask(task({
    quality_review: { level: "review", reasons: [
      { code: "terminology_inconsistent", terminology_term_count: 1,
        terminology_terms: [{ src: "<script>x</script>", tgt: "<b>译</b>", source_rows: 3, rendered_rows: 0 }] },
      { code: "terminology_inconsistent" },
      { code: "future_flag", terminology_terms: "nope" },
      {},
    ] },
  }));
  assert.ok(!hostile.includes("<script>x</script>"));
  assert.ok(hostile.includes("&lt;script&gt;x&lt;/script&gt; → &lt;b&gt;译&lt;/b&gt;（0/3 处）"));
  assert.ok(hostile.includes("部分术语的约定译法使用不一致，建议抽查术语一致性。"));
  assert.ok(hostile.includes("需复核项（future_flag）"));
  assert.ok(hostile.includes("需复核项（未知）"));
});

test("retained-only tasks say no Chinese was produced, without a review nag", () => {
  const { board } = makeBoard();
  const html = board.renderTask(task({
    quality_review: { level: "retained_only", reasons: [{ code: "no_translatable_content" }] },
  }));
  assert.ok(html.includes("未产生中文译文"));
  assert.ok(!html.includes("语义忠实度尚未验证"));
});

test("artifact filename carries venue, scope, and task prefix", () => {
  const { board } = makeBoard();
  const name = board.artifactFilename(task({
    id: "1234567890",
    source: { type: "paper", title: "Attention Is All You Need", venue: "NeurIPS", year: 2017 },
    requested_page_range: { start: 1, end: 3 },
  }), "bilingual");
  assert.equal(name, "NeurIPS_2017_Attention_Is_All_You_Need_pp-1-3_12345678_bilingual.pdf");
});

test("history paging walks the cursor; refresh does not move it", async () => {
  const first = Array.from({ length: 20 }, (_, i) => task({
    id: `t${i}`, created_at: `2026-12-14T00:${String(59 - i).padStart(2, "0")}:00Z`,
  }));
  const older = [task({ id: "old-1", created_at: "2026-12-13T00:00:00Z" })];
  const cursorQuery = `/v1/translations?limit=20&before_created_at=${encodeURIComponent(first[19].created_at)}&before_id=t19`;
  const { board, requests } = makeBoard({
    pages: { "/v1/translations?limit=20": first, [cursorQuery]: older },
    capabilities: { translations: { task_history_cursor: true } },
  });
  await board.refreshRecent();
  await board.loadOlder();
  assert.deepEqual(requests, ["/v1/translations?limit=20", cursorQuery]);
  assert.equal(board.get("old-1")?.id, "old-1");
  // Exhausted after a short page: no further paging request.
  await board.loadOlder();
  assert.equal(requests.length, 2);
});

test("reset clears tasks and history for the next connection", async () => {
  const { board } = makeBoard({
    pages: { "/v1/translations?limit=20": [task()] },
  });
  await board.refreshRecent();
  assert.equal(board.get("task-1")?.id, "task-1");
  board.reset();
  assert.equal(board.get("task-1"), undefined);
});

test("a disconnected history request cannot block or replace the next session", async () => {
  const path = "/v1/translations?limit=20";
  let release;
  const pages = { [path]: new Promise((resolve) => { release = resolve; }) };
  const { board, requests, reconnect } = makeBoard({ pages });
  const old = board.refreshRecent();
  reconnect();
  board.reset();
  pages[path] = [task({ id: "new" })];
  const current = board.refreshRecent();
  release([task({ id: "old" })]);
  await Promise.all([old, current]);
  assert.equal(requests.length, 2);
  assert.deepEqual([...board.values()].map(({ id }) => id), ["new"]);
});

test("progress bar belongs to live tasks only; terminal state is not a percent", () => {
  const { board } = makeBoard();
  const live = board.renderTask(task({
    status: "running", progress: { percent: 42, stage: "Translate Paragraphs", page: 3, page_count: 8 },
  }));
  assert.ok(live.includes('role="progressbar"'));
  assert.ok(live.includes("正在翻译段落 · 第 3 / 8 页"));
  for (const status of ["succeeded", "failed", "cancelled"]) {
    const html = board.renderTask(task({
      status, progress: { percent: 99, page_count: 8 },
      ...(status === "failed" ? { error: { code: "TRANSLATION_COVERAGE_FAILED", message: "x" } } : {}),
    }));
    assert.ok(!html.includes('role="progressbar"'), `${status} must not show a progress bar`);
  }
});

test("losing contact states the last confirmed update, not a failure", () => {
  const { board } = makeBoard();
  const html = board.renderTask(task({
    status: "running", _reconnect_needed: true,
    progress: { percent: 42, stage: "Translate Paragraphs" },
  }));
  assert.ok(html.includes("与服务连接中断，进度截至"));
  assert.ok(html.includes("连接恢复后自动刷新"));
  // Losing contact does not prove the task is still running.
  assert.ok(!html.includes("仍在服务端运行"));
  assert.ok(!html.includes("notice error"));
});

test("structural check states only what ran; unknown review codes stay visible", () => {
  const { board } = makeBoard();
  const notRun = board.renderTask(task({
    pdf_validation_status: "not_run",
    quality_review: { level: "ok", reasons: [] },
  }));
  assert.ok(notRun.includes("未运行 PDF 结构自动检查"));
  assert.ok(!notRun.includes("检查未通过"));
  assert.ok(notRun.includes("自动检查未发现需复核项"));
  const unknown = board.renderTask(task({
    pdf_validation_status: "passed",
    quality_review: { level: "review", reasons: [{ code: "future_flag", source_pages: [2] }] },
  }));
  assert.ok(unknown.includes("需复核项（future_flag）：第 2 页"));
});

test("no available artifacts means no download or promise of a remaining file", () => {
  const { board } = makeBoard();
  for (const available_outputs of [[], undefined]) {
    const html = board.renderTask(task({ available_outputs }));
    assert.ok(!html.includes("data-task-download"));
    assert.ok(!html.includes("其余产物仍可下载"));
  }
});

test("heading carries the quality level; note precedes downloads; review can retranslate", () => {
  const { board } = makeBoard();
  const review = board.renderTask(task({
    quality_review: { level: "review", reasons: [
      { code: "possible_untranslated", source_pages: [3, 4, 5, 11, 12], output_pages: [3, 4, 5, 11, 12] },
    ] },
  }));
  assert.ok(review.includes("<span>已完成，需复核</span>"));
  assert.ok(review.includes("第 3–5 页、第 11–12 页"), "page pairs compress like longer runs");
  assert.ok(review.indexOf("translation-task-quality") < review.indexOf("data-task-download"),
    "quality caveats are read before the download buttons");
  assert.ok(review.includes("data-task-retry"), "a flagged result can be retranslated in place");
  const ok = board.renderTask(task({ quality_review: { level: "ok", reasons: [] } }));
  assert.ok(ok.includes("<span>已完成</span>"), "ok does not claim a review is needed");
  const retained = board.renderTask(task({
    quality_review: { level: "retained_only", reasons: [{ code: "no_translatable_content" }] },
  }));
  assert.ok(retained.includes("<span>已完成，未产生译文</span>"));
  assert.ok(retained.includes("下载中文 PDF（保留原文）"),
    "retained-only downloads do not promise Chinese");
});

test("polling reports the terminal task once so the status line can follow", async () => {
  globalThis.document = { visibilityState: "visible", dispatchEvent: () => {} };
  const terminal = [];
  const failed = task({
    status: "failed",
    error: { code: "TRANSLATION_COVERAGE_FAILED", message: "x" },
  });
  const connection = { generation: 1, capabilities: null };
  const element2 = () => ({ innerHTML: "", hidden: false, disabled: false, textContent: "" });
  const board2 = createTaskBoard({
    taskList: element2(), taskSection: element2(),
    historyMoreButton: element2(), servicesStatus: element2(),
    link: {
      snapshot: () => connection,
      isCurrent: (candidate) => candidate === connection,
      request: async () => failed,
    },
    getFrontendVersion: () => ({ manifest_sha256: "abc" }),
    getReaderPaper: () => null,
    isConnected: () => true,
    getCapabilities: () => null,
    errorMessage: (error) => error.message,
    status: () => {},
    announce: () => {},
    onTerminal: (task) => terminal.push(task),
  });
  await board2.poll("task-1", connection, true);
  assert.equal(terminal.length, 1);
  assert.equal(terminal[0].status, "failed");
});

function pollBoard(request, events) {
  const connection = { generation: 1, capabilities: null };
  const board = createTaskBoard({
    taskList: element(), taskSection: element(),
    historyMoreButton: element(), servicesStatus: element(),
    link: {
      snapshot: () => connection,
      isCurrent: (candidate) => candidate === connection,
      request,
    },
    getFrontendVersion: () => ({ manifest_sha256: "abc" }),
    getReaderPaper: () => null,
    isConnected: () => true,
    getCapabilities: () => null,
    errorMessage: (error) => error.message,
    status: (_el, message) => events.push(["status", message]),
    announce: (message) => events.push(["announce", message]),
    onTerminal: (task) => events.push(["terminal", task.status]),
  });
  return { board, connection };
}

test("polling a deleted task removes the card instead of posing as reconnecting", async () => {
  globalThis.document = { visibilityState: "visible", dispatchEvent: () => {} };
  const events = [];
  let calls = 0;
  const gone = Object.assign(new Error("任务不存在或已被删除。"), { code: "TASK_NOT_FOUND", status: 404 });
  const { board, connection } = pollBoard(async () => { calls++; throw gone; }, events);
  const realSetTimeout = globalThis.setTimeout;
  globalThis.setTimeout = (fn) => realSetTimeout(fn, 0);
  try {
    board.store(task({ status: "running" }), connection);
    await new Promise((resolve) => realSetTimeout(resolve, 50));
  } finally {
    globalThis.setTimeout = realSetTimeout;
  }
  assert.equal(board.get("task-1"), undefined, "gone task must leave the board");
  assert.ok(events.some(([kind, value]) => kind === "terminal" && value === "expired"));
  assert.ok(events.some(([kind, value]) => kind === "announce" && value.includes("任务不存在")));
  assert.equal(calls, 1, "a 404 answer is not retried as a connection loss");
});

test("polling survives a long outage and recovers without a manual refresh", async () => {
  globalThis.document = { visibilityState: "visible", dispatchEvent: () => {} };
  const events = [];
  let calls = 0;
  const { board, connection } = pollBoard(async () => {
    calls++;
    if (calls <= 8) throw new Error("network down");
    return task({ status: "succeeded" });
  }, events);
  const realSetTimeout = globalThis.setTimeout;
  globalThis.setTimeout = (fn) => realSetTimeout(fn, 0);
  try {
    await board.poll("task-1", connection, true);
  } finally {
    globalThis.setTimeout = realSetTimeout;
  }
  assert.equal(calls, 9, "polling must not give up after six failures");
  assert.equal(board.get("task-1").status, "succeeded");
  assert.equal(events.filter(([kind]) => kind === "announce").length, 2,
    "one outage notice plus the completion announcement");
});

test("an expired task does not promise retained files", () => {
  const { board } = makeBoard();
  const html = board.renderTask(task({
    status: "expired", available_outputs: [],
    error: { code: "ARTIFACT_MISSING", message: "The stored output file is missing." },
  }));
  assert.ok(html.includes("已过期"));
  assert.ok(!html.includes("文件保留至"));
  assert.ok(!html.includes("data-task-download"));
  assert.ok(html.includes("产物文件已不存在"));
  assert.ok(html.includes("data-task-retry"), "retranslating stays the recovery path");
});

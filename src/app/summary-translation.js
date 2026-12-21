// Title/abstract translation from the reader: one in-flight request
// per paper content fingerprint, results saved through the summary
// cache, progress reported to the reader surface via injected
// dispatch. The workbench closure owns opening the dialog and the
// provider form; this module owns the request lifecycle alone, so
// the dedupe rules are node-testable.
//
// Cross-tab dedupe is one Web Lock around "check cache → request →
// save": a waiting tab re-checks the cache after acquiring the lock,
// so the first tab's result prevents a second paid request. Browsers
// without Web Locks degrade to single-tab dedupe and translate
// normally — a rare duplicate charge is a smaller loss than refusing
// to translate. The cache fingerprint alone decides whether a stored
// translation matches the paper on screen; no catalog revalidation
// is needed because a changed source simply misses the fingerprint.
export function createSummaryTranslation({
  link, summaryCache, readProviderSettings, modelRequestErrorMessage,
  openWorkbench, onProviderError, dispatch,
}) {
  const pending = new Map();
  const locks = globalThis.navigator?.locks;

  function state(paper, message, { busy = false, error = false } = {}) {
    dispatch("acp:translation-summary-state", {
      paperId: paper.id,
      sourceTitle: paper.title,
      sourceAbstract: paper.abstract || "",
      message, busy, error,
    });
  }

  async function translateText(paper, origin, { force = false } = {}) {
    if (!paper?.id || !paper.title) return;
    if (!link.connected) {
      state(paper, "先连接你管理的翻译服务并配置模型，再回到这里开始翻译。", { error: true });
      openWorkbench(paper, origin);
      return;
    }
    let provider;
    try { provider = readProviderSettings(link.capabilities); }
    catch (error) {
      openWorkbench(paper, origin);
      onProviderError(error);
      state(paper, "请完成模型设置，再回到这里开始翻译。", { error: true });
      return;
    }
    const connection = link.snapshot();
    if (!connection) return;
    let digest;
    try { digest = await summaryCache.fingerprint(paper); }
    catch {
      state(paper, "当前浏览器无法计算论文内容指纹，未发送翻译请求。", { error: true });
      return;
    }
    const requestKey = `${paper.id}:${digest}`;
    if (pending.has(requestKey)) {
      state(paper, "此论文的标题与摘要正在翻译；不会重复发送请求。", { busy: true });
      await pending.get(requestKey);
      return;
    }
    const generation = summaryCache.generation();
    state(paper, force ? "正在重新翻译标题与摘要…" : "正在翻译标题与摘要…", { busy: true });
    const operation = (async () => {
      const run = async () => {
        if (!force) {
          const cached = await summaryCache.get(paper, { refresh: true });
          if (cached && !cached.stale &&
              cached.title?.trim() &&
              (!paper.abstract?.trim() || cached.abstract?.trim())) {
            dispatch("acp:summary-translation-ready", {
              paperId: paper.id, translation: cached,
            });
            state(paper, "已找到与当前论文版本匹配的译文；未重复请求。");
            return;
          }
        }
        const result = await link.request(connection, "/v1/translations/text", {
          method: "POST",
          body: {
            provider,
            title: paper.title,
            abstract: paper.abstract || "",
            target_language: "zh-CN",
            rights_confirmed: true,
          },
          timeout: null,
        });
        if (!link.isCurrent(connection)) {
          state(paper, "翻译服务连接已变更；本次结果未采用，请确认连接后重试。", { error: true });
          return;
        }
        const entry = await summaryCache.save(paper, digest, result, generation);
        // Keep the paper lock through the Firefox localStorage commit boundary.
        if (entry?.persisted) await new Promise((resolve) => setTimeout(resolve, 0));
        if (!entry) {
          state(paper, "摘要译文已清除；本次结果未保存。", { error: true });
          return;
        }
        dispatch("acp:summary-translation-ready", {
          paperId: paper.id, translation: entry,
        });
        state(
          paper,
          entry.persisted
            ? `译文已保存到本机。${entry.review_note}`
            : `译文仅保留在当前页面；本机存储不可用。${entry.review_note}`,
        );
      };
      try {
        if (typeof locks?.request === "function") {
          await locks.request(`acp-summary-translation:${requestKey}`, run);
        } else {
          await run();
        }
      } catch (error) {
        if (!link.isCurrent(connection)) {
          state(paper, "翻译服务连接已变更；本次结果未采用，请确认连接后重试。", { error: true });
          return;
        }
        state(paper, modelRequestErrorMessage(error), { error: true });
      }
    })();
    pending.set(requestKey, operation);
    try { await operation; }
    finally { pending.delete(requestKey); }
  }

  return Object.freeze({
    translateText,
    get pendingCount() { return pending.size; },
  });
}

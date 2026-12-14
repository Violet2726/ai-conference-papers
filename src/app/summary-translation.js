// Title/abstract translation from the reader: one in-flight request
// per paper content fingerprint, results saved through the summary
// cache, progress reported to the reader surface via injected
// dispatch. The workbench closure owns opening the dialog and the
// provider form; this module owns the request lifecycle alone, so
// the dedupe and stale-connection rules are node-testable.
export function createSummaryTranslation({
  link, summaryCache, readProviderSettings, modelRequestErrorMessage,
  openWorkbench, onProviderError, dispatch,
}) {
  const pending = new Map();

  function summaryState(paper, message, { busy = false, error = false } = {}) {
    dispatch("acp:translation-summary-state", {
      paperId: paper.id, message, busy, error,
    });
  }

  async function translateText(paper, origin) {
    if (!paper?.id || !paper.title) return;
    if (!link.connected) {
      summaryState(paper, "先连接你管理的翻译服务并配置模型，再回到这里开始翻译。", { error: true });
      openWorkbench(paper, origin);
      return;
    }
    let provider;
    try { provider = readProviderSettings(link.capabilities); }
    catch (error) {
      openWorkbench(paper, origin);
      onProviderError(error);
      summaryState(paper, "请完成模型设置，再回到这里开始翻译。", { error: true });
      return;
    }
    const connection = link.snapshot();
    if (!connection) return;
    let fingerprints;
    try { fingerprints = await summaryCache.fingerprints(paper); }
    catch {
      summaryState(paper, "当前浏览器无法计算论文内容指纹，未发送翻译请求。", { error: true });
      return;
    }
    const requestKey = `${paper.id}:${fingerprints.title}:${fingerprints.abstract}`;
    if (pending.has(requestKey)) {
      summaryState(paper, "此论文的标题与摘要正在翻译；不会重复发送请求。", { busy: true });
      await pending.get(requestKey);
      return;
    }
    summaryState(paper, "正在翻译标题与摘要…", { busy: true });
    const operation = (async () => {
      try {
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
        if (!link.isCurrent(connection)) return;
        const entry = await summaryCache.save(paper, fingerprints, result);
        dispatch("acp:summary-translation-ready", {
          paperId: paper.id, translation: entry,
        });
        summaryState(
          paper,
          entry.persisted
            ? `译文已保存到本机。${entry.evicted ? `本机译文已达上限，最早的 ${entry.evicted} 篇译文已被移除。` : ""}${entry.review_note}`
            : `译文仅保留在当前页面；本机存储不可用。${entry.review_note}`,
        );
      } catch (error) {
        if (!link.isCurrent(connection)) return;
        summaryState(paper, modelRequestErrorMessage(error), { error: true });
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

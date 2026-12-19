// Title/abstract translation from the reader: one in-flight request
// per paper content fingerprint, results saved through the summary
// cache, progress reported to the reader surface via injected
// dispatch. The workbench closure owns opening the dialog and the
// provider form; this module owns the request lifecycle alone, so
// the dedupe and stale-connection rules are node-testable.
export function createSummaryTranslation({
  link, summaryCache, readProviderSettings, modelRequestErrorMessage,
  openWorkbench, onProviderError, dispatch, resolveCurrentPaper, isCurrentSource,
}) {
  const pending = new Map();
  const translationLocks = globalThis.navigator?.locks;

  function withTranslationLock(requestKey, operation) {
    return translationLocks.request(`acp-summary-translation:${requestKey}`, operation);
  }

  function summaryState(paper, message, {
    busy = false, error = false, retryRequiresConfirmation = false,
  } = {}) {
    dispatch("acp:translation-summary-state", {
      paperId: paper.id,
      sourceTitle: paper.title,
      sourceAbstract: paper.abstract || "",
      message, busy, error, retryRequiresConfirmation,
    });
  }

  function supersededConnection(paper) {
    summaryState(
      paper,
      "翻译服务连接已变更；本次结果未采用，请确认连接后重试。",
      { error: true },
    );
  }

  function latestClearGeneration() {
    return typeof summaryCache.refreshGeneration === "function"
      ? summaryCache.refreshGeneration()
      : summaryCache.generation();
  }

  function unknownClearGeneration(paper, { submitted = false } = {}) {
    summaryState(
      paper,
      submitted
        ? "无法确认摘要译文缓存的最新状态；本次结果未保存，请检查浏览器存储后重试。"
        : "无法确认摘要译文缓存的最新状态；为避免重复请求，本次未提交翻译。",
      { error: true },
    );
  }

  function sourceVerificationFailed(paper, {
    changed = false, submitted = false,
  } = {}) {
    summaryState(
      paper,
      changed
        ? submitted
          ? "论文目录在翻译期间发生变化；模型可能已处理旧版内容，本次译文未覆盖缓存。请核对用量并重新打开论文后再决定是否重试。"
          : "目录中的论文标题或摘要已更新；本次未提交翻译。请重新打开论文核对最新内容后再翻译。"
        : submitted
          ? "无法确认翻译期间的当前论文版本；模型可能已处理旧版内容，本次译文未保存。请核对用量后再决定是否重试。"
          : "无法核实当前论文目录版本；为避免发送过期文本，本次未提交翻译。请联网并重新加载论文后重试。",
      { error: true },
    );
  }

  async function verifyCurrentPaper(paper, {
    fresh = false, submitted = false,
  } = {}) {
    let resolved;
    try {
      resolved = await resolveCurrentPaper?.(paper, { fresh });
    } catch {
      resolved = null;
    }
    const changed = resolved?.status === "changed" ||
      (resolved?.paper &&
        (resolved.paper.title !== paper.title ||
          (resolved.paper.abstract || "") !== (paper.abstract || "")));
    if (resolved?.status !== "current" || !resolved.paper ||
        resolved.paper.title !== paper.title ||
        (resolved.paper.abstract || "") !== (paper.abstract || "")) {
      sourceVerificationFailed(paper, { changed: Boolean(changed), submitted });
      return null;
    }
    let current = false;
    try {
      current = isCurrentSource?.(resolved.source) === true;
    } catch {
      current = false;
    }
    if (!current) {
      sourceVerificationFailed(paper, { submitted });
      return null;
    }
    return resolved;
  }

  function sourceSnapshotIsCurrent(source) {
    try {
      return isCurrentSource?.(source) === true;
    } catch {
      return false;
    }
  }

  async function translateText(paper, origin, { force = false } = {}) {
    if (!paper?.id || !paper.title) return;
    const initialSource = await verifyCurrentPaper(paper);
    if (!initialSource) return;
    paper = initialSource.paper;
    let sourceSnapshot = initialSource.source;
    const requestOrder = {
      started_at: globalThis.performance?.timeOrigin + globalThis.performance?.now() || Date.now(),
      request_id: crypto.randomUUID(),
    };
    const clearId = latestClearGeneration();
    if (typeof clearId !== "string") {
      unknownClearGeneration(paper);
      return;
    }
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
    if (typeof translationLocks?.request !== "function") {
      summaryState(
        paper,
        "当前浏览器不支持跨标签译文去重；为避免意外重复产生费用，未发送请求。请使用较新的浏览器。",
        { error: true },
      );
      return;
    }
    let fingerprints;
    try { fingerprints = await summaryCache.fingerprints(paper); }
    catch {
      summaryState(paper, "当前浏览器无法计算论文内容指纹，未发送翻译请求。", { error: true });
      return;
    }
    if (summaryCache.generation() !== clearId) {
      summaryState(paper, "摘要译文缓存已清除；本次请求未提交，请重试。", { error: true });
      return;
    }
    const requestKey = `${clearId}:${paper.id}:${fingerprints.title}:${fingerprints.abstract}`;
    if (pending.has(requestKey)) {
      summaryState(paper, "此论文的标题与摘要正在翻译；不会重复发送请求。", { busy: true });
      await pending.get(requestKey);
      return;
    }
    summaryState(paper, force ? "正在重新翻译标题与摘要…" : "正在翻译标题与摘要…", { busy: true });
    const operation = (async () => {
      try {
        await withTranslationLock(requestKey, async () => {
          if (!link.isCurrent(connection)) {
            supersededConnection(paper);
            return;
          }
          const generationAtLockEntry = latestClearGeneration();
          if (typeof generationAtLockEntry !== "string") {
            unknownClearGeneration(paper);
            return;
          }
          if (generationAtLockEntry !== clearId) {
            summaryState(paper, "摘要译文已在另一标签页清除；本次结果未保存。", { error: true });
            return;
          }
          // The Web Lock spans the paid provider request and its cache
          // commit. A waiting tab refreshes the shared snapshot after it
          // acquires the lock, so the first tab's translation prevents a
          // second same-paper request instead of merely serializing it.
          const cached = await summaryCache.get?.(
            paper, { refresh: true, requestOrder },
          );
          const sourceAfterCacheRead = await verifyCurrentPaper(paper, {
            fresh: true,
          });
          if (!sourceAfterCacheRead) return;
          paper = sourceAfterCacheRead.paper;
          sourceSnapshot = sourceAfterCacheRead.source;
          const generationAfterCacheRefresh = latestClearGeneration();
          if (typeof generationAfterCacheRefresh !== "string") {
            unknownClearGeneration(paper);
            return;
          }
          if (generationAfterCacheRefresh !== clearId) {
            summaryState(paper, "摘要译文已在另一标签页清除；本次请求未提交，请重试。", { error: true });
            return;
          }
          if (cached?.superseded) {
            summaryState(paper, "较新的论文版本译文已优先保存；本次未重复请求。");
            return;
          }
          const complete = cached?.stale == null &&
            Boolean(cached?.title?.trim()) &&
            (!paper.abstract?.trim() || Boolean(cached?.abstract?.trim()));
          if (!force && complete) {
            dispatch("acp:summary-translation-ready", {
              paperId: paper.id, translation: cached,
            });
            summaryState(paper, "已找到与当前论文版本匹配的译文；未重复请求。");
            return;
          }

          const claim = await summaryCache.claimRequest?.(
            paper, fingerprints, clearId, { force },
          );
          const generationAfterClaim = latestClearGeneration();
          if (typeof generationAfterClaim !== "string") {
            unknownClearGeneration(paper);
            return;
          }
          if (generationAfterClaim !== clearId) {
            summaryState(paper, "摘要译文已在另一标签页清除；本次请求未提交，请重试。", { error: true });
            return;
          }
          if (claim && !claim.claimed) {
            if (claim.reason === "already-attempted") {
              summaryState(
                paper,
                "检测到本版本此前已有一次付费请求，但没有找到可验证的缓存译文。为避免重复费用，本次未再次请求；再次点击确认按钮将重新提交。",
                { error: true, retryRequiresConfirmation: true },
              );
            } else if (claim.reason === "stale-generation") {
              summaryState(paper, "摘要译文已在另一标签页清除；本次请求未提交，请重试。", { error: true });
            } else if (claim.reason === "uncommitted-generation") {
              summaryState(
                paper,
                "无法确认摘要译文清除状态已同步到本机存储；为避免跨标签重复计费，本次未提交翻译。",
                { error: true },
              );
            } else {
              summaryState(
                paper,
                "无法安全记录本次请求状态；为避免结果丢失后重复计费，本次未提交翻译。",
                { error: true },
              );
            }
            return;
          }

          const sourceBeforeProvider = await verifyCurrentPaper(paper, {
            fresh: true,
          });
          if (!sourceBeforeProvider) {
            await summaryCache.releaseRequest?.(paper, fingerprints, clearId);
            return;
          }
          paper = sourceBeforeProvider.paper;
          sourceSnapshot = sourceBeforeProvider.source;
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
            supersededConnection(paper);
            return;
          }
          const sourceAfterProvider = await verifyCurrentPaper(paper, {
            fresh: true,
            submitted: true,
          });
          if (!sourceAfterProvider) return;
          paper = sourceAfterProvider.paper;
          sourceSnapshot = sourceAfterProvider.source;
          const generationAfterResponse = latestClearGeneration();
          if (typeof generationAfterResponse !== "string") {
            unknownClearGeneration(paper, { submitted: true });
            return;
          }
          if (generationAfterResponse !== clearId) {
            summaryState(paper, "摘要译文已在另一标签页清除；本次结果未保存。", { error: true });
            return;
          }
          const entry = await summaryCache.save(
            paper, fingerprints, result, clearId,
            () => link.isCurrent(connection) &&
              sourceSnapshotIsCurrent(sourceSnapshot),
            requestOrder,
          );
          if (!link.isCurrent(connection)) {
            supersededConnection(paper);
            return;
          }
          if (!entry) {
            if (!sourceSnapshotIsCurrent(sourceSnapshot)) {
              sourceVerificationFailed(paper, { submitted: true });
            } else {
              summaryState(paper, "摘要译文已在另一标签页清除；本次结果未保存。", { error: true });
            }
            return;
          }
          if (entry.superseded) {
            summaryState(paper, "较新的论文版本译文已优先保存；本次旧结果未覆盖它。");
            return;
          }
          if (entry.persisted) {
            await summaryCache.releaseRequest?.(paper, fingerprints, clearId);
          }
          dispatch("acp:summary-translation-ready", {
            paperId: paper.id, translation: entry,
          });
          const evictionNote = entry.evicted
            ? `本机译文已达上限，最早的 ${entry.evicted} 篇译文已被移除。`
            : "";
          summaryState(
            paper,
            entry.persisted
              ? `译文已保存到本机。${evictionNote}${entry.review_note}`
              : entry.lockUnavailable
                ? `当前浏览器无法取得跨标签安全写入锁；译文仅保留在当前页面。${evictionNote}${entry.review_note}`
                : `译文仅保留在当前页面；本机存储不可用。${evictionNote}${entry.review_note}`,
          );
        });
      } catch (error) {
        if (!link.isCurrent(connection)) {
          supersededConnection(paper);
          return;
        }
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

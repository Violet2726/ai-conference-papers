// Title/abstract translation cache: paid-for reading content keyed by
// paper id, validated against separate title/abstract source
// fingerprints so a one-field correction keeps the other field's
// translation. The service task record owns PDF tasks; this cache is
// the browser's own store for summary translations, bounded and
// cross-tab locked through the shared store.

export function createSummaryCache({ store, usageText }) {
  const summaryMemory = new Map();
  const summaryMemoryClearIds = new WeakMap();
  // If a source fingerprint proves a cached record stale while the shared
  // cache lock is unavailable, suppress only that exact stored record from
  // snapshots until storage can prune it or another tab replaces it.
  const invalidatedSummaries = new Map();
  // A clear changes this token. Pending requests keep the token they began
  // with, so a late result cannot repopulate a cache cleared in another tab.
  let requestedClearId = "";
  let pendingLocalClear = null;
  async function digest(value) {
    const bytes = new TextEncoder().encode(value);
    const hash = await crypto.subtle.digest("SHA-256", bytes);
    return [...new Uint8Array(hash)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
  }

  // Separate title/abstract fingerprints; combined verifies pre-split.
  async function summaryFingerprints(paper) {
    const [title, abstract, legacy] = await Promise.all([
      digest(JSON.stringify([paper.id, "title", paper.title || ""])),
      digest(JSON.stringify([paper.id, "abstract", paper.abstract || ""])),
      digest(JSON.stringify([paper.id, paper.title || "", paper.abstract || ""])),
    ]);
    return { title, abstract, legacy };
  }

  // Every result and reading-list card asks whether its paper has a cached
  // translation, so the parsed cache is memoized on the stored string:
  // one parse per cache write, not one per card.
  let summaryCacheMemo = { raw: undefined, value: null };
  const SUMMARY_TRANSLATION_LIMIT = 500;
  const SUMMARY_REQUEST_LIMIT = 500;
  function parseSummaryCache(raw) {
    let value;
    if (!raw) value = { version: 2, clear_id: "", items: [] };
    else {
      try {
        const parsed = JSON.parse(raw);
        const hex = (v) => typeof v === "string" && /^[0-9a-f]{64}$/i.test(v);
        value = ![1, 2].includes(parsed?.version) || !Array.isArray(parsed.items) ? null : {
          version: 2,
          clear_id: typeof parsed.clear_id === "string" ? parsed.clear_id : "",
          items: parsed.items.filter((item) => item && typeof item.paper_id === "string" &&
            typeof item.title === "string" && typeof item.abstract === "string" &&
            typeof item.created_at === "string" &&
            (hex(item.source_digest) ||
              (hex(item.title_digest) && hex(item.abstract_digest) &&
                typeof item.source_title === "string"))),
        };
      } catch {
        value = null;
      }
    }
    return value;
  }
  function readSummaryCache() {
    const raw = store?.get(store.keys.translationSummaries);
    if (summaryCacheMemo.raw === raw) return summaryCacheMemo.value;
    const value = parseSummaryCache(raw);
    summaryCacheMemo = { raw, value };
    return value;
  }
  function readPersistedSummaryCache() {
    const committed = store?.readPersisted?.(store.keys.translationSummaries);
    if (!committed?.available) return null;
    return parseSummaryCache(committed.value);
  }
  function parseSummaryRequestClaims(raw) {
    if (!raw) return { version: 1, items: [] };
    try {
      const parsed = JSON.parse(raw);
      if (parsed?.version !== 1 || !Array.isArray(parsed.items) ||
          parsed.items.some((item) =>
            !item || typeof item.request_key !== "string" ||
            typeof item.clear_id !== "string" || typeof item.paper_id !== "string" ||
            typeof item.title_digest !== "string" ||
            typeof item.abstract_digest !== "string" ||
            typeof item.created_at !== "string")) return null;
      return parsed;
    } catch {
      return null;
    }
  }
  function summaryRequestKey(paper, fingerprints, clearId) {
    return JSON.stringify([
      clearId, paper.id, fingerprints.title, fingerprints.abstract,
    ]);
  }
  function readSummaryRequestClaims() {
    if (!store?.keys.translationSummaryRequests) return null;
    return parseSummaryRequestClaims(store.get(store.keys.translationSummaryRequests));
  }
  async function claimSummaryRequest(paper, fingerprints, clearId, { force = false } = {}) {
    if (!store?.keys.translationSummaryRequests) {
      return { claimed: false, reason: "unavailable" };
    }
    const key = store.keys.translationSummaryRequests;
    const generationKey = store.keys.translationSummaries;
    const requestKey = summaryRequestKey(paper, fingerprints, clearId);
    // Claims and clears share the generation lock. A claim that waited behind
    // a clear must revalidate its caller's generation before allowing a
    // provider request to start.
    const result = await store.lock(generationKey, () => {
      if (!store.isTemporary(generationKey)) store.forget(generationKey);
      const activeClearId = refreshSummaryClearId();
      const cache = readSummaryCache();
      if (typeof activeClearId !== "string" ||
          activeClearId !== clearId || cache?.clear_id !== clearId) {
        return { claimed: false, reason: "stale-generation" };
      }
      if (persistedSummaryClearId() !== clearId) {
        return { claimed: false, reason: "uncommitted-generation" };
      }
      // A failed release may have left an unsent temporary snapshot in this
      // tab. Claims are durable-only: compare against persisted cross-tab
      // state instead of allowing that temporary value to hide another claim.
      store.forget(key, { force: true });
      const claims = readSummaryRequestClaims();
      if (!claims) return { claimed: false, reason: "unreadable" };
      const current = claims.items.filter((item) => item.clear_id === clearId);
      if (current.some((item) => item.request_key === requestKey) && !force) {
        return { claimed: false, reason: "already-attempted" };
      }
      const next = current.filter((item) => item.request_key !== requestKey);
      if (next.length >= SUMMARY_REQUEST_LIMIT) {
        return { claimed: false, reason: "limit" };
      }
      next.unshift({
        request_key: requestKey,
        clear_id: clearId,
        paper_id: paper.id,
        title_digest: fingerprints.title,
        abstract_digest: fingerprints.abstract,
        created_at: new Date().toISOString(),
      });
      const persisted = store.set(key, JSON.stringify({ version: 1, items: next }));
      if (!persisted) {
        // `set` keeps failed writes in this tab's temporary memory. This
        // claim was never sent to the provider, so retaining that memory
        // would incorrectly turn a normal storage-recovery retry into a
        // possible duplicate-charge confirmation.
        store.forget(key, { force: true });
      }
      return { claimed: persisted, reason: persisted ? "" : "unavailable" };
    }, { requireLock: true });
    return result ?? { claimed: false, reason: "lock-unavailable" };
  }
  async function releaseSummaryRequest(paper, fingerprints, clearId) {
    if (!store?.keys.translationSummaryRequests) return false;
    const key = store.keys.translationSummaryRequests;
    const requestKey = summaryRequestKey(paper, fingerprints, clearId);
    const result = await store.lock(store.keys.translationSummaries, () => {
      store.forget(key);
      const claims = readSummaryRequestClaims();
      if (!claims) return false;
      const next = claims.items.filter((item) => item.request_key !== requestKey);
      if (next.length === claims.items.length) return true;
      return store.set(key, JSON.stringify({ version: 1, items: next }));
    }, { requireLock: true });
    return result === true;
  }
  async function clearSummaryRequests() {
    if (!store?.keys.translationSummaryRequests) return false;
    const key = store.keys.translationSummaryRequests;
    const result = await store.lock(store.keys.translationSummaries, () => {
      // A newer clear may have committed while this clear's claim cleanup
      // was waiting for the shared lock. Reconcile against the authoritative
      // persisted generation so an older cleanup cannot erase claims made
      // after that newer clear.
      const latestClearId = persistedSummaryClearId();
      if (typeof latestClearId !== "string" || !latestClearId) return false;
      store.forget(key, { force: true });
      const claims = readSummaryRequestClaims();
      const items = claims?.items.filter((item) => item.clear_id === latestClearId) || [];
      if (claims && items.length === claims.items.length) return true;
      return store.set(key, JSON.stringify({ version: 1, items }));
    });
    return result === true;
  }

  // Which fields still match the paper as loaded now (pre-split: whole).
  function summaryValidity(entry, fingerprints) {
    if (entry.source_digest) {
      const valid = entry.source_digest === fingerprints.legacy;
      return { title: valid, abstract: valid, legacy: true };
    }
    return {
      title: entry.title_digest === fingerprints.title,
      abstract: entry.abstract_digest === fingerprints.abstract,
      legacy: false,
    };
  }

  // Locked whole-cache mutation for stale pruning and legacy upgrade;
  // mutate returns the new items, or null to leave storage untouched.
  async function mutateSummaryCache(mutate) {
    if (!store) return false;
    return store.lock(store.keys.translationSummaries, () => {
      const key = store.keys.translationSummaries;
      const temporary = store.isTemporary(key);
      if (!temporary) store.forget(key);
      const cache = readSummaryCache();
      if (!cache) return false;
      const items = mutate(cache.items);
      if (!items) return false;
      const value = JSON.stringify({ version: 2, clear_id: cache.clear_id, items });
      if (temporary) {
        // Pruning/upgrading is also a whole-cache write: a temporary
        // snapshot may be stale relative to another tab's committed value.
        // Keep its mutation session-local; the storage event will reconcile
        // it with the latest shared snapshot.
        store.setTemporary(key, value);
        return true;
      }
      return store.set(key, value);
    }, { requireLock: true });
  }

  function summaryClearId() {
    return requestedClearId || readSummaryCache()?.clear_id || "";
  }

  function discardMemoryFromOtherGeneration(paperId, clearId) {
    const entry = summaryMemory.get(paperId);
    const entryClearId = entry && summaryMemoryClearIds.get(entry);
    if ((entry && entryClearId !== undefined && entryClearId !== clearId) ||
        (sessionOnlyKeys.has(paperId) &&
          sessionOnlyKeys.get(paperId) !== clearId)) {
      summaryMemory.delete(paperId);
      sessionOnlyKeys.delete(paperId);
      invalidatedSummaries.delete(paperId);
    }
  }

  function parsePersistedSummaryClearId(value) {
    if (typeof value !== "string") return "";
    try {
      const parsed = JSON.parse(value);
      if ([1, 2].includes(parsed?.version) && Array.isArray(parsed.items)) {
        return typeof parsed.clear_id === "string" ? parsed.clear_id : "";
      }
    } catch { /* malformed persisted cache has no usable generation */ }
    return "";
  }

  function persistedSummaryClearId() {
    const committed = store?.readPersisted?.(store.keys.translationSummaries);
    if (!committed || !committed.available) return null;
    return parsePersistedSummaryClearId(committed.value);
  }

  function refreshSummaryClearId() {
    if (!store) return summaryClearId();
    const key = store.keys.translationSummaries;
    const committed = store.readPersisted?.(key);
    if (!committed?.available) return null;
    const committedClearId = parsePersistedSummaryClearId(committed.value);
    if (pendingLocalClear && !pendingLocalClear.settled) {
      requestedClearId = pendingLocalClear.clearId;
      reconcileTemporaryGeneration(requestedClearId);
      return requestedClearId;
    }
    if (pendingLocalClear?.previousClearId === committedClearId) {
      requestedClearId = pendingLocalClear.clearId;
      reconcileTemporaryGeneration(requestedClearId);
      return pendingLocalClear.clearId;
    }
    pendingLocalClear = null;
    requestedClearId = committedClearId;
    if (!store.isTemporary(key)) store.forget(key);
    else reconcileTemporaryGeneration(requestedClearId);
    return requestedClearId;
  }

  async function getSummaryTranslation(
    paper, { refresh = false, requestOrder = null } = {},
  ) {
    if (!paper?.id || !paper.title) return null;
    let generation = null;
    // Every stored lookup verifies the authoritative generation, including a
    // cold first lookup. The tab-local `get()` memo may have been primed
    // before another tab cleared the cache and before its storage event ran.
    if (store) {
      generation = refreshSummaryClearId();
      if (typeof generation !== "string") return null;
      discardMemoryFromOtherGeneration(paper.id, generation);
    }
    if (refresh && store) {
      if (!sessionOnlyKeys.has(paper.id)) {
        summaryMemory.delete(paper.id);
        invalidatedSummaries.delete(paper.id);
        if (!store.isTemporary(store.keys.translationSummaries)) {
          store.forget(store.keys.translationSummaries);
        }
      }
    }
    let fingerprints;
    try { fingerprints = await summaryFingerprints(paper); }
    catch { return null; }
    if (generation !== null) {
      generation = refreshSummaryClearId();
      if (typeof generation !== "string") return null;
      discardMemoryFromOtherGeneration(paper.id, generation);
    }
    const refreshedCache = generation === null ? null : readSummaryCache();
    if (generation !== null && refreshedCache?.clear_id !== generation) return null;
    let cachedGeneration = refreshedCache?.clear_id ?? null;
    let entry = summaryMemory.get(paper.id);
    if (!entry) {
      const cache = refreshedCache || readSummaryCache();
      if (!cache) return null;
      entry = cache.items.find((item) => item.paper_id === paper.id);
      if (!entry) return null;
      cachedGeneration = cache.clear_id;
      rememberSummaryMemory(entry, cachedGeneration);
    }
    if (entry.stale === "both") {
      const invalidatedRecord = invalidatedSummaries.get(paper.id);
      if (!invalidatedRecord) return entry;
      const persistedEntry = readSummaryCache()?.items.find((item) => item.paper_id === paper.id);
      if (!persistedEntry) return entry;
      const persistedValidity = summaryValidity(persistedEntry, fingerprints);
      if (JSON.stringify(persistedEntry) === invalidatedRecord &&
          !persistedValidity.title && !persistedValidity.abstract) {
        return entry;
      }
      invalidatedSummaries.delete(paper.id);
      sessionOnlyKeys.delete(paper.id);
      entry = persistedEntry;
      rememberSummaryMemory(entry, cachedGeneration ?? generation ?? summaryClearId());
    }
    const valid = summaryValidity(entry, fingerprints);
    if (requestOrder &&
        compareRequestOrder(entry.request_order, requestOrder) > 0) {
      return {
        ...entry,
        title: valid.title ? entry.title : "",
        abstract: valid.abstract ? entry.abstract : "",
        stale: valid.title && valid.abstract
          ? null : valid.title ? "abstract" : "title",
        superseded: true,
      };
    }
    if (!valid.title && !valid.abstract) {
      // Fully stale: prune (已译 count, labels, bound) + session marker.
      const marker = { paper_id: paper.id, title: "", abstract: "", stale: "both" };
      const observedRecord = JSON.stringify(entry);
      invalidatedSummaries.set(paper.id, observedRecord);
      let changedRecord = null;
      const pruned = await mutateSummaryCache((items) => {
        const current = items.find((item) => item.paper_id === paper.id);
        if (!current) return null;
        // A newer save may have committed while this lookup waited for the
        // cache lock. Only prune the exact record whose source was checked.
        if (JSON.stringify(current) !== observedRecord) {
          changedRecord = current;
          return null;
        }
        // An ordinary reader has no request-order evidence that this source
        // snapshot is newer than the cached, paid result. Invalidate it for
        // this lookup, but retain the record so a stale catalog snapshot
        // cannot destructively prune a translation for a newer paper.
        if (!requestOrder) return null;
        return items.filter((item) => item.paper_id !== paper.id);
      });
      if (pruned) {
        invalidatedSummaries.delete(paper.id);
        rememberSummaryMemory(marker, cachedGeneration ?? generation ?? summaryClearId());
        sessionOnlyKeys.delete(paper.id);
        document.dispatchEvent(new CustomEvent("acp:summary-translations-synced"));
        return marker;
      }
      if (changedRecord) {
        invalidatedSummaries.delete(paper.id);
        rememberSummaryMemory(changedRecord, cachedGeneration ?? generation ?? summaryClearId());
        sessionOnlyKeys.delete(paper.id);
        const changedValidity = summaryValidity(changedRecord, fingerprints);
        const superseded = requestOrder &&
          compareRequestOrder(changedRecord.request_order, requestOrder) > 0;
        return {
          ...changedRecord,
          title: changedValidity.title ? changedRecord.title : "",
          abstract: changedValidity.abstract ? changedRecord.abstract : "",
          stale: changedValidity.title && changedValidity.abstract
            ? null : changedValidity.title ? "abstract" : "title",
          ...(superseded ? { superseded: true } : {}),
        };
      }
      rememberSummaryMemory(marker, cachedGeneration ?? generation ?? summaryClearId());
      sessionOnlyKeys.delete(paper.id);
      return marker;
    }
    if (valid.legacy) {
      // Verified pre-split entry: upgrade it so a later one-field
      // correction keeps the other field's translation.
      const legacyGeneration = cachedGeneration ?? readSummaryCache()?.clear_id ?? "";
      const upgraded = {
        ...entry,
        title_digest: fingerprints.title,
        abstract_digest: fingerprints.abstract,
        source_title: paper.title,
      };
      delete upgraded.source_digest;
      rememberSummaryMemory(upgraded, legacyGeneration);
      const persisted = await mutateSummaryCache((items) => {
        const current = items.find((item) => item.paper_id === paper.id);
        if (!current?.source_digest || current.source_digest !== fingerprints.legacy) return null;
        return items.map((item) => item.paper_id === paper.id ? upgraded : item);
      });
      if (persisted) {
        document.dispatchEvent(new CustomEvent("acp:summary-translations-synced"));
      }
      // A clear can commit while this migration waits for the shared-cache
      // lock. The mutation then finds no legacy row, but the in-memory copy
      // made above would otherwise outlive that clear.
      const currentGeneration = refreshSummaryClearId();
      const currentCache = typeof currentGeneration === "string" ? readSummaryCache() : null;
      if (currentGeneration !== legacyGeneration ||
          currentCache?.clear_id !== currentGeneration) {
        if (summaryMemory.get(paper.id) === upgraded) {
          summaryMemory.delete(paper.id);
          invalidatedSummaries.delete(paper.id);
          if (sessionOnlyKeys.get(paper.id) === legacyGeneration) {
            sessionOnlyKeys.delete(paper.id);
          }
        }
        const currentEntry = currentCache?.items.find((item) => item.paper_id === paper.id);
        if (!currentEntry) return null;
        rememberSummaryMemory(currentEntry, currentGeneration);
        const currentValidity = summaryValidity(currentEntry, fingerprints);
        return {
          ...currentEntry,
          title: currentValidity.title ? currentEntry.title : "",
          abstract: currentValidity.abstract ? currentEntry.abstract : "",
          stale: currentValidity.title && currentValidity.abstract
            ? null : currentValidity.title ? "abstract" : "title",
        };
      }
      if (!persisted) {
        // A queued migration can lose to a same-generation modern save. Its
        // mutation then correctly declines because the row is no longer v1;
        // adopt that authoritative replacement instead of returning the
        // legacy copy that was read before waiting for the lock.
        const latestEntry = currentCache?.items.find((item) =>
          item.paper_id === paper.id);
        if (latestEntry && !latestEntry.source_digest) {
          if (summaryMemory.get(paper.id) === upgraded) {
            summaryMemory.delete(paper.id);
          }
          invalidatedSummaries.delete(paper.id);
          sessionOnlyKeys.delete(paper.id);
          rememberSummaryMemory(latestEntry, currentGeneration);
          const latestValidity = summaryValidity(latestEntry, fingerprints);
          return {
            ...latestEntry,
            title: latestValidity.title ? latestEntry.title : "",
            abstract: latestValidity.abstract ? latestEntry.abstract : "",
            stale: latestValidity.title && latestValidity.abstract
              ? null : latestValidity.title ? "abstract" : "title",
          };
        }
      }
      entry = upgraded;
    }
    return {
      ...entry,
      title: valid.title ? entry.title : "",
      abstract: valid.abstract ? entry.abstract : "",
      stale: valid.title && valid.abstract ? null : valid.title ? "abstract" : "title",
    };
  }

  // Cached translations are paid-for reading content, bounded like the
  // reading list they annotate (500 papers): the old cap of 80 silently
  // evicted the oldest translation once a researcher translated an 81st
  // paper, and the paper quietly lost its 已译 state until re-translated
  // at full cost. Eviction past the bound is announced, never silent —
  // the same rule personal notes follow.
  // Entries that could not be persisted live only in this tab's memory;
  // a remote cache change must not drop them, and a persisted entry
  // must not survive a remote clear in this tab's memory either.
  const sessionOnlyKeys = new Map();
  function reconcileTemporaryGeneration(clearId) {
    const key = store.keys.translationSummaries;
    if (!store.isTemporary(key)) return;
    const cache = readSummaryCache();
    if (!cache) return;
    if (cache.clear_id !== clearId) {
      // A newer committed clear invalidates the entire temporary snapshot.
      // Keep the new generation local so a later save cannot resurrect entries
      // from before the clear or overwrite the shared cache.
      summaryMemory.clear();
      invalidatedSummaries.clear();
      sessionOnlyKeys.clear();
      store.setTemporary(key, JSON.stringify({
        version: 2, clear_id: clearId, items: [],
      }));
      return;
    }
    // A storage event may be delayed or lost. Refresh the shared items while
    // this temporary snapshot is being read so a lock holder sees another
    // tab's completed same-generation translation before issuing a paid call.
    const persisted = readPersistedSummaryCache();
    if (!persisted || persisted.clear_id !== clearId) return;
    const persistedIds = new Set(persisted.items.map((item) => item.paper_id));
    const localOnly = cache.items.filter((item) => !persistedIds.has(item.paper_id));
    const merged = {
      version: 2,
      clear_id: clearId,
      items: [...persisted.items, ...localOnly].slice(0, SUMMARY_TRANSLATION_LIMIT),
    };
    const keptIds = new Set(merged.items.map((item) => item.paper_id));
    for (const item of localOnly) {
      if (keptIds.has(item.paper_id)) continue;
      // A lockless paid result can be evicted from this merged snapshot when
      // the committed cache already fills the bound. Keep its session copy;
      // it is still source-fingerprint checked before it can be reused.
      if (sessionOnlyKeys.get(item.paper_id) === clearId) continue;
      summaryMemory.delete(item.paper_id);
      invalidatedSummaries.delete(item.paper_id);
      sessionOnlyKeys.delete(item.paper_id);
    }
    for (const item of persisted.items) {
      if (!sessionOnlyKeys.has(item.paper_id)) continue;
      const local = summaryMemory.get(item.paper_id);
      const sameSourceVersion = local && (
        (local.source_digest && item.source_digest &&
          local.source_digest === item.source_digest) ||
        (local.title_digest && item.title_digest &&
          local.title_digest === item.title_digest &&
          local.abstract_digest && item.abstract_digest &&
          local.abstract_digest === item.abstract_digest)
      );
      if (!sameSourceVersion) continue;
      summaryMemory.delete(item.paper_id);
      invalidatedSummaries.delete(item.paper_id);
      sessionOnlyKeys.delete(item.paper_id);
    }
    if (JSON.stringify(cache) !== JSON.stringify(merged)) {
      store.setTemporary(key, JSON.stringify(merged));
    }
  }
  function rememberSummaryMemory(entry, clearId = summaryClearId()) {
    summaryMemory.delete(entry.paper_id);
    summaryMemory.set(entry.paper_id, entry);
    summaryMemoryClearIds.set(entry, clearId);
    while (summaryMemory.size > SUMMARY_TRANSLATION_LIMIT) {
      const oldestId = summaryMemory.keys().next().value;
      summaryMemory.delete(oldestId);
      sessionOnlyKeys.delete(oldestId);
      invalidatedSummaries.delete(oldestId);
    }
  }
  function rememberSessionOnly(entry, clearId = summaryClearId()) {
    rememberSummaryMemory(entry, clearId);
    sessionOnlyKeys.delete(entry.paper_id);
    sessionOnlyKeys.set(entry.paper_id, clearId);
  }
  function compareRequestOrder(left, right) {
    if (!left || !Number.isFinite(left.started_at) ||
        typeof left.request_id !== "string") return -1;
    if (!right || !Number.isFinite(right.started_at) ||
        typeof right.request_id !== "string") return 1;
    if (left.started_at !== right.started_at) {
      return left.started_at < right.started_at ? -1 : 1;
    }
    return left.request_id === right.request_id
      ? 0
      : left.request_id < right.request_id ? -1 : 1;
  }
  function hasRequestOrder(entry) {
    return Boolean(entry?.request_order &&
      Number.isFinite(entry.request_order.started_at) &&
      typeof entry.request_order.request_id === "string");
  }
  function remoteReplacementIsNewer(local, remote) {
    const localHasOrder = hasRequestOrder(local);
    const remoteHasOrder = hasRequestOrder(remote);
    // Preserve legacy replacement behavior only where neither cache record
    // has ordering metadata. If either does, the remote record must prove it
    // is newer before it can evict a paid session-only result.
    if (!localHasOrder && !remoteHasOrder) return true;
    return compareRequestOrder(remote?.request_order, local?.request_order) > 0;
  }
  function latestPaperEntry(paperId, ...caches) {
    const candidates = [
      summaryMemory.get(paperId),
      ...caches.flatMap((cache) =>
        cache?.items?.filter((item) => item.paper_id === paperId) || []),
    ].filter(Boolean);
    return candidates.reduce((latest, candidate) =>
      !latest || compareRequestOrder(latest.request_order, candidate.request_order) < 0
        ? candidate
        : latest, null);
  }
  async function saveSummaryTranslation(
    paper, fingerprints, result, expectedClearId = summaryClearId(),
    commitIsValid = () => true, requestOrder = null,
  ) {
    const order = requestOrder &&
      Number.isFinite(requestOrder.started_at) &&
      typeof requestOrder.request_id === "string"
      ? requestOrder
      : {
          started_at: globalThis.performance?.timeOrigin + globalThis.performance?.now() || Date.now(),
          request_id: crypto.randomUUID(),
        };
    const entry = {
      paper_id: paper.id,
      title_digest: fingerprints.title,
      abstract_digest: fingerprints.abstract,
      source_title: paper.title,
      request_order: order,
      title: String(result.title || ""),
      abstract: String(result.abstract || ""),
      usage: result.usage || null,
      quality_checks: Array.isArray(result.quality_checks) ? result.quality_checks : [],
      review_note: `自动完整性检查${result.quality_checks?.length ? "已通过" : "结果已返回"}；语义忠实度需对照原文审阅。${usageText(result.usage)}`,
      created_at: new Date().toISOString(),
    };
    if (!store) {
      if (expectedClearId !== summaryClearId() || !commitIsValid()) return null;
      const newer = latestPaperEntry(paper.id);
      if (newer && compareRequestOrder(newer.request_order, order) > 0) {
        return { ...newer, superseded: true };
      }
      rememberSessionOnly(entry, expectedClearId);
      return { ...entry, persisted: false, evicted: 0 };
    }
    // Serialize the whole-cache read-modify-write across tabs and
    // re-read inside the lock: two tabs translating different papers
    // at once must not drop each other's paid-for entry.
    const committed = await store.lock(store.keys.translationSummaries, () => {
      const key = store.keys.translationSummaries;
      // A temporary in-memory whole-cache snapshot may predate another tab's
      // commit or clear. Never write that snapshot back over shared storage.
      // Keep this tab's existing temporary entries, merge locally and retain
      // the usual bound; a storage event for a clear remains authoritative.
      if (store.isTemporary(key)) {
        const currentClearId = refreshSummaryClearId();
        const cache = readSummaryCache();
        if (!commitIsValid() || expectedClearId !== currentClearId) return null;
        if (!cache || cache.clear_id !== expectedClearId) return null;
        const newer = latestPaperEntry(paper.id, cache);
        if (newer && compareRequestOrder(newer.request_order, order) > 0) {
          return { ...newer, superseded: true };
        }
        rememberSessionOnly(entry, cache.clear_id);
        cache.items = cache.items.filter((item) => item.paper_id !== paper.id);
        cache.items.unshift(entry);
        const evicted = cache.items.splice(SUMMARY_TRANSLATION_LIMIT);
        for (const item of evicted) {
          summaryMemory.delete(item.paper_id);
          sessionOnlyKeys.delete(item.paper_id);
          invalidatedSummaries.delete(item.paper_id);
        }
        store.setTemporary(key,
          JSON.stringify({ version: 2, clear_id: cache.clear_id, items: cache.items }));
        return { ...entry, persisted: false, evicted: evicted.length };
      }
      store.forget(key);
      const currentClearId = refreshSummaryClearId();
      const cache = readSummaryCache();
      if (!commitIsValid() || expectedClearId !== currentClearId) return null;
      if (!cache) {
        const persisted = readPersistedSummaryCache();
        const newer = latestPaperEntry(paper.id, persisted);
        if (newer && compareRequestOrder(newer.request_order, order) > 0) {
          return { ...newer, superseded: true };
        }
        rememberSessionOnly(entry, currentClearId);
        return { ...entry, persisted: false, evicted: 0 };
      }
      if (cache.clear_id !== expectedClearId) {
        return null;
      }
      const newer = latestPaperEntry(paper.id, cache);
      if (newer && compareRequestOrder(newer.request_order, order) > 0) {
        return { ...newer, superseded: true };
      }
      rememberSummaryMemory(entry, cache.clear_id);
      cache.items = cache.items.filter((item) => item.paper_id !== paper.id);
      cache.items.unshift(entry);
      const evicted = cache.items.splice(SUMMARY_TRANSLATION_LIMIT);
      // An evicted translation must leave the in-memory copy too, or this
      // session keeps painting 已译 for a paper the next session has lost.
      for (const item of evicted) {
        summaryMemory.delete(item.paper_id);
        sessionOnlyKeys.delete(item.paper_id);
      }
      const persisted = store.set(store.keys.translationSummaries,
        JSON.stringify({ version: 2, clear_id: cache.clear_id, items: cache.items }));
      if (persisted) sessionOnlyKeys.delete(paper.id);
       else rememberSessionOnly(entry, cache.clear_id);
      return { ...entry, persisted, evicted: persisted ? evicted.length : 0 };
    }, { requireLock: true });
    if (committed !== undefined) return committed;
    // Without a Web Lock, never write the shared whole-cache value: a
    // tab-local result is safer than an unlocked read-modify-write.
    const currentClearId = refreshSummaryClearId();
    if (typeof currentClearId !== "string" ||
        expectedClearId !== currentClearId || !commitIsValid()) return null;
    const newer = latestPaperEntry(paper.id, readPersistedSummaryCache());
    if (newer && compareRequestOrder(newer.request_order, order) > 0) {
      return { ...newer, superseded: true };
    }
    rememberSessionOnly(entry, currentClearId);
    return { ...entry, persisted: false, evicted: 0, lockUnavailable: true };
  }

  // Display-only snapshot (labels, 已译 count); sourceTitle lets
  // callers refuse labels whose source title was corrected.
  function summaryTranslations() {
    const byId = new Map();
    for (const item of [...summaryMemory.values(), ...(readSummaryCache()?.items || [])]) {
      // Pre-split entries have no source_title until a paper-specific lookup
      // verifies their whole-source fingerprint. Do not let an unverified
      // legacy title leak into recent/history/list surfaces in the meantime.
      const invalidatedRecord = invalidatedSummaries.get(item.paper_id);
      if (item.title && typeof item.source_title === "string" &&
          !byId.has(item.paper_id) &&
          (!invalidatedRecord || JSON.stringify(item) !== invalidatedRecord)) {
        byId.set(item.paper_id, {
          id: item.paper_id, title: item.title,
          sourceTitle: item.source_title,
        });
      }
    }
    return [...byId.values()].slice(0, SUMMARY_TRANSLATION_LIMIT);
  }

  // This is a count of stored modern cache records, not a claim that every
  // record was checked against the current catalog. Paper-specific reads
  // verify fingerprints lazily and invalidate stale entries before display.
  function summaryCacheCount() {
    const paperIds = new Set();
    for (const entry of [
      ...summaryMemory.values(), ...(readSummaryCache()?.items || []),
    ]) {
      if (typeof entry.source_title === "string" &&
          (entry.title || entry.abstract) &&
          (!invalidatedSummaries.has(entry.paper_id) ||
            JSON.stringify(entry) !== invalidatedSummaries.get(entry.paper_id))) {
        paperIds.add(entry.paper_id);
      }
    }
    return paperIds.size;
  }

  function hasSummaryCacheEntries() {
    const raw = store?.get(store.keys.translationSummaries);
    const cache = readSummaryCache();
    const persisted = readPersistedSummaryCache();
    const requestRaw = store?.get(store.keys.translationSummaryRequests);
    const requests = readSummaryRequestClaims();
    return [...summaryMemory.values()].some((item) => item.title || item.abstract) ||
      Boolean(cache?.items.length || persisted?.items.length) ||
      Boolean(requests?.items.length) ||
      (!cache && typeof raw === "string" && raw.length > 0) ||
      (!requests && typeof requestRaw === "string" && requestRaw.length > 0);
  }

  async function clearSummaryTranslationsWithStatus() {
    summaryMemory.clear();
    invalidatedSummaries.clear();
    sessionOnlyKeys.clear();
    const previousClearId = pendingLocalClear?.previousClearId ?? summaryClearId();
    const clearId = crypto.randomUUID();
    requestedClearId = clearId;
    const pendingClear = { clearId, previousClearId, settled: false };
    pendingLocalClear = pendingClear;
    if (!store) {
      pendingClear.settled = true;
      return { persisted: false, claimsCleared: false };
    }
    const persisted = await store.lock(store.keys.translationSummaries, () => {
      const committedClearId = persistedSummaryClearId();
      if (committedClearId !== null) pendingClear.previousClearId = committedClearId;
      return store.set(store.keys.translationSummaries,
        JSON.stringify({ version: 2, clear_id: clearId, items: [] }));
    });
    pendingClear.settled = true;
    if (persisted === true) {
      if (pendingLocalClear === pendingClear) {
        pendingLocalClear = null;
      } else if (pendingLocalClear?.previousClearId === pendingClear.previousClearId) {
        pendingLocalClear.previousClearId = pendingClear.clearId;
      }
      let claimsCleared = false;
      try { claimsCleared = await clearSummaryRequests(); }
      catch { /* a claim-cleanup error cannot undo the persisted cache clear */ }
      return {
        persisted: true,
        claimsCleared,
      };
    }
    return { persisted: false, claimsCleared: false };
  }

  async function clearSummaryTranslations() {
    const result = await clearSummaryTranslationsWithStatus();
    return result.persisted;
  }

  // Another tab translated, evicted or cleared summary translations:
  // drop this tab's persisted-backed memory copies (session-only
  // entries stay) and let surfaces repaint from the fresh cache, so a
  // cleared translation does not keep painting 已译 here and a new one
  // is not paid for twice.
  function onRemoteChange(event) {
    if (!store) return;
    if (event.key !== store.keys.translationSummaries && event.key !== null) return;
    const readSnapshot = (value) => {
      if (typeof value !== "string") return null;
      try {
        const parsed = JSON.parse(value);
        if ([1, 2].includes(parsed?.version) &&
            Array.isArray(parsed.items)) {
          return {
            ...parsed,
            clear_id: typeof parsed.clear_id === "string" ? parsed.clear_id : "",
          };
        }
      } catch { /* ignore malformed remote values */ }
      return null;
    };
    const oldSnapshot = readSnapshot(event.oldValue);
    const newSnapshot = readSnapshot(event.newValue);
    const eventClearId = newSnapshot?.clear_id || "";
    // A local clear can fail to persist and leave this tab holding a newer,
    // empty generation than the one other tabs still see. Determine whether
    // a remote event is a clear from its old/new values, not from this tab's
    // requested generation: an ordinary old-generation write must not undo
    // that pending clear.
    let wasCleared = event.key === null || event.newValue === null ||
      Boolean(newSnapshot && newSnapshot.items.length === 0 &&
        newSnapshot.clear_id && newSnapshot.clear_id !== (oldSnapshot?.clear_id || ""));
    const key = store.keys.translationSummaries;
    const hadTemporarySnapshot = event.key !== null && store.isTemporary(key);
    const temporarySnapshot = hadTemporarySnapshot ? readSummaryCache() : null;
    let sessionOnlyEntries = [...sessionOnlyKeys.entries()]
      .filter(([, clearId]) => clearId === (
        hadTemporarySnapshot ? temporarySnapshot?.clear_id : eventClearId
      ))
      .map(([paperId]) => summaryMemory.get(paperId))
      .filter(Boolean);
    if (!wasCleared && hadTemporarySnapshot &&
        temporarySnapshot?.clear_id !== eventClearId) {
      // Ignore an out-of-generation write while a failed local clear is
      // pending; accepting its old snapshot would resurrect cleared entries.
      return;
    }
    // Clear events can be delayed. Force-forget temporary state, then read
    // the current persisted snapshot before deciding whether this event is
    // still authoritative for the local generation.
    store.forget(key, { force: wasCleared || hadTemporarySnapshot });
    let latest = readSummaryCache();
    if (wasCleared && eventClearId && latest?.clear_id &&
        (latest.clear_id !== eventClearId ||
          (newSnapshot?.items.length === 0 && latest.items.length > 0))) {
      // This clear event was queued behind a later committed generation.
      // It may update listeners, but it must not invalidate translations
      // already saved after the authoritative clear.
      wasCleared = false;
      refreshSummaryClearId();
      latest = readSummaryCache();
    }
    const localGeneration = hadTemporarySnapshot ? temporarySnapshot?.clear_id : eventClearId;
    if (wasCleared && sessionOnlyEntries.length && localGeneration &&
        latest?.clear_id === localGeneration) {
      // A queued clear event can arrive after this tab has already observed
      // the authoritative generation and paid for a lockless translation in
      // it. The clear establishes a generation; it does not erase later
      // entries tagged with that same generation.
      wasCleared = false;
    }
    if (!hadTemporarySnapshot && latest?.clear_id) {
      // A stale clear event may describe an older generation than the
      // currently persisted cache. Keep only lockless results written in
      // that current generation; older session-only copies are cleared.
      for (const [paperId, clearId] of sessionOnlyKeys) {
        if (clearId === latest.clear_id) continue;
        sessionOnlyKeys.delete(paperId);
        summaryMemory.delete(paperId);
        invalidatedSummaries.delete(paperId);
      }
    }
    if (wasCleared) {
      // Storage events can be delivered after this tab has already cleared
      // the cache again. The latest persisted generation, not the queued
      // event payload, remains authoritative.
      const latestClearId = latest?.clear_id || eventClearId;
      if (pendingLocalClear?.previousClearId === latestClearId) {
        requestedClearId = pendingLocalClear.clearId;
      } else {
        requestedClearId = latestClearId;
        pendingLocalClear = null;
      }
    }
    if (hadTemporarySnapshot && !wasCleared && temporarySnapshot) {
      if (latest?.clear_id === temporarySnapshot.clear_id) {
        const remoteReplacements = new Set();
        if (oldSnapshot && newSnapshot) {
          for (const item of sessionOnlyEntries) {
            const previous = oldSnapshot.items.find((candidate) =>
              candidate.paper_id === item.paper_id);
            const announced = newSnapshot.items.find((candidate) =>
              candidate.paper_id === item.paper_id);
            const remoteItem = latest.items.find((candidate) =>
              candidate.paper_id === item.paper_id);
            const changed = announced && (!previous ||
              previous.title !== announced.title ||
              previous.abstract !== announced.abstract ||
              previous.created_at !== announced.created_at);
            if (!changed || !remoteItem ||
                !remoteReplacementIsNewer(item, remoteItem)) continue;
            remoteReplacements.add(item.paper_id);
            summaryMemory.delete(item.paper_id);
            invalidatedSummaries.delete(item.paper_id);
            sessionOnlyKeys.delete(item.paper_id);
          }
        }
        sessionOnlyEntries = sessionOnlyEntries.filter((item) =>
          !remoteReplacements.has(item.paper_id));
        const mergedById = new Map();
        // A paid result may live only in summaryMemory after reconciling a
        // full committed cache. Keep those session-only records ahead of the
        // remote snapshot so a later storage event cannot evict the only copy.
        for (const item of sessionOnlyEntries) {
          mergedById.set(item.paper_id, item);
        }
        for (const item of temporarySnapshot.items) {
          if (remoteReplacements.has(item.paper_id)) continue;
          if (!mergedById.has(item.paper_id)) mergedById.set(item.paper_id, item);
        }
        for (const item of latest.items) {
          if (!mergedById.has(item.paper_id)) mergedById.set(item.paper_id, item);
        }
        latest = {
          version: 2,
          clear_id: latest.clear_id,
          items: [...mergedById.values()].slice(0, SUMMARY_TRANSLATION_LIMIT),
        };
      } else {
        // The temporary snapshot belongs to an earlier generation. Never
        // restore it over a committed clear or discard that generation's
        // later writes merely because this clear event was queued.
        sessionOnlyEntries = [];
        summaryMemory.clear();
        invalidatedSummaries.clear();
        sessionOnlyKeys.clear();
        refreshSummaryClearId();
        latest = readSummaryCache() || latest;
      }
      if (latest?.clear_id === temporarySnapshot.clear_id) {
        store.setTemporary(key, JSON.stringify(latest));
        summaryMemory.clear();
        invalidatedSummaries.clear();
        sessionOnlyKeys.clear();
        for (const item of sessionOnlyEntries.slice(0, SUMMARY_TRANSLATION_LIMIT)) {
           rememberSummaryMemory(item, temporarySnapshot.clear_id);
          sessionOnlyKeys.set(item.paper_id, temporarySnapshot.clear_id);
        }
      }
    } else if (!wasCleared && latest && oldSnapshot && newSnapshot) {
      // A lockless translation is local to this tab. Keep it when another
      // paper changes remotely, but let an actual same-paper remote update
      // replace its older session-only snapshot.
      for (const id of sessionOnlyKeys.keys()) {
        const previous = oldSnapshot.items.find((item) => item.paper_id === id);
        const announced = newSnapshot.items.find((item) => item.paper_id === id);
        const translationChanged = !previous || !announced ||
          previous.title !== announced.title ||
          previous.abstract !== announced.abstract ||
          previous.created_at !== announced.created_at;
        if (!translationChanged || !announced) continue;
        const current = latest.items.find((item) => item.paper_id === id);
         if (!current) continue;
         const local = summaryMemory.get(id);
         if (!remoteReplacementIsNewer(local, current)) continue;
         rememberSummaryMemory(current, latest.clear_id);
        invalidatedSummaries.delete(id);
        sessionOnlyKeys.delete(id);
      }
    }
    const discardedTemporaryGeneration = Boolean(
      hadTemporarySnapshot && temporarySnapshot?.clear_id &&
      latest?.clear_id && temporarySnapshot.clear_id !== latest.clear_id,
    );
    if (wasCleared || discardedTemporaryGeneration) {
      summaryMemory.clear();
      invalidatedSummaries.clear();
      sessionOnlyKeys.clear();
      document.dispatchEvent(new CustomEvent("acp:summary-translations-cleared"));
    } else {
      for (const key of [...summaryMemory.keys()]) {
        if (!sessionOnlyKeys.has(key)) summaryMemory.delete(key);
      }
    }
    document.dispatchEvent(new CustomEvent("acp:summary-translations-synced"));
  }

  return Object.freeze({
    fingerprints: summaryFingerprints,
    get: getSummaryTranslation,
    save: saveSummaryTranslation,
    claimRequest: claimSummaryRequest,
    releaseRequest: releaseSummaryRequest,
    list: summaryTranslations,
    count: summaryCacheCount,
    hasEntries: hasSummaryCacheEntries,
    clear: clearSummaryTranslations,
    clearDetailed: clearSummaryTranslationsWithStatus,
    generation: summaryClearId,
    refreshGeneration: refreshSummaryClearId,
    onRemoteChange,
  });
}

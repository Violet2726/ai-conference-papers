// Title/abstract translation cache: paid-for reading content keyed by
// paper id, validated against separate title/abstract source
// fingerprints so a one-field correction keeps the other field's
// translation. The service task record owns PDF tasks; this cache is
// the browser's own store for summary translations, bounded and
// cross-tab locked through the shared store.

export function createSummaryCache({ store, usageText }) {
  const summaryMemory = new Map();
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
  function readSummaryCache() {
    const raw = store?.get(store.keys.translationSummaries);
    if (summaryCacheMemo.raw === raw) return summaryCacheMemo.value;
    let value;
    if (!raw) value = { version: 2, items: [] };
    else {
      try {
        const parsed = JSON.parse(raw);
        const hex = (v) => typeof v === "string" && /^[0-9a-f]{64}$/i.test(v);
        value = ![1, 2].includes(parsed?.version) || !Array.isArray(parsed.items) ? null : {
          version: 2,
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
    summaryCacheMemo = { raw, value };
    return value;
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
      if (!store.isTemporary(store.keys.translationSummaries)) {
        store.forget(store.keys.translationSummaries);
      }
      const cache = readSummaryCache();
      if (!cache) return false;
      const items = mutate(cache.items);
      if (!items) return false;
      return store.set(store.keys.translationSummaries,
        JSON.stringify({ version: 2, items }));
    });
  }

  async function getSummaryTranslation(paper) {
    if (!paper?.id || !paper.title) return null;
    let fingerprints;
    try { fingerprints = await summaryFingerprints(paper); }
    catch { return null; }
    let entry = summaryMemory.get(paper.id);
    if (!entry) {
      const cache = readSummaryCache();
      if (!cache) return null;
      entry = cache.items.find((item) => item.paper_id === paper.id);
      if (!entry) return null;
      summaryMemory.set(paper.id, entry);
    }
    const valid = summaryValidity(entry, fingerprints);
    if (!valid.title && !valid.abstract) {
      // Fully stale: prune (已译 count, labels, bound) + session marker.
      const marker = { paper_id: paper.id, title: "", abstract: "", stale: "both" };
      summaryMemory.set(paper.id, marker);
      sessionOnlyKeys.delete(paper.id);
      const pruned = await mutateSummaryCache((items) => {
        const current = items.find((item) => item.paper_id === paper.id);
        const now = current && summaryValidity(current, fingerprints);
        return now && !now.title && !now.abstract
          ? items.filter((item) => item.paper_id !== paper.id) : null;
      });
      if (pruned) {
        document.dispatchEvent(new CustomEvent("acp:summary-translations-synced"));
      }
      return marker;
    }
    if (valid.legacy) {
      // Verified pre-split entry: upgrade it so a later one-field
      // correction keeps the other field's translation.
      const upgraded = {
        ...entry,
        title_digest: fingerprints.title,
        abstract_digest: fingerprints.abstract,
        source_title: paper.title,
      };
      delete upgraded.source_digest;
      summaryMemory.set(paper.id, upgraded);
      const persisted = await mutateSummaryCache((items) => {
        const current = items.find((item) => item.paper_id === paper.id);
        if (!current?.source_digest || current.source_digest !== fingerprints.legacy) return null;
        return items.map((item) => item.paper_id === paper.id ? upgraded : item);
      });
      if (persisted) {
        document.dispatchEvent(new CustomEvent("acp:summary-translations-synced"));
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
  const SUMMARY_TRANSLATION_LIMIT = 500;
  // Entries that could not be persisted live only in this tab's memory;
  // a remote cache change must not drop them, and a persisted entry
  // must not survive a remote clear in this tab's memory either.
  const sessionOnlyKeys = new Set();
  async function saveSummaryTranslation(paper, fingerprints, result) {
    const entry = {
      paper_id: paper.id,
      title_digest: fingerprints.title,
      abstract_digest: fingerprints.abstract,
      source_title: paper.title,
      title: String(result.title || ""),
      abstract: String(result.abstract || ""),
      usage: result.usage || null,
      quality_checks: Array.isArray(result.quality_checks) ? result.quality_checks : [],
      review_note: `自动完整性检查${result.quality_checks?.length ? "已通过" : "结果已返回"}；语义忠实度需对照原文审阅。${usageText(result.usage)}`,
      created_at: new Date().toISOString(),
    };
    summaryMemory.set(paper.id, entry);
    if (!store) {
      sessionOnlyKeys.add(paper.id);
      return { ...entry, persisted: false, evicted: 0 };
    }
    // Serialize the whole-cache read-modify-write across tabs and
    // re-read inside the lock: two tabs translating different papers
    // at once must not drop each other's paid-for entry.
    return store.lock(store.keys.translationSummaries, () => {
      if (!store.isTemporary(store.keys.translationSummaries)) {
        store.forget(store.keys.translationSummaries);
      }
      const cache = readSummaryCache();
      if (!cache) {
        sessionOnlyKeys.add(paper.id);
        return { ...entry, persisted: false, evicted: 0 };
      }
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
        JSON.stringify({ version: 2, items: cache.items }));
      if (persisted) sessionOnlyKeys.delete(paper.id);
      else sessionOnlyKeys.add(paper.id);
      return { ...entry, persisted, evicted: persisted ? evicted.length : 0 };
    });
  }

  // Display-only snapshot (labels, 已译 count); sourceTitle lets
  // callers refuse labels whose source title was corrected.
  function summaryTranslations() {
    const byId = new Map();
    for (const item of [...(readSummaryCache()?.items || []), ...summaryMemory.values()]) {
      if (item.title) {
        byId.set(item.paper_id, {
          id: item.paper_id, title: item.title,
          sourceTitle: typeof item.source_title === "string" ? item.source_title : null,
        });
      }
    }
    return [...byId.values()];
  }

  function summaryCacheCount() {
    const inMemory = [...summaryMemory.values()]
      .filter((entry) => entry.title || entry.abstract).length;
    return Math.max(readSummaryCache()?.items.length || 0, inMemory);
  }

  async function clearSummaryTranslations() {
    summaryMemory.clear();
    sessionOnlyKeys.clear();
    if (!store) return false;
    return store.lock(store.keys.translationSummaries, () =>
      store.set(store.keys.translationSummaries, JSON.stringify({ version: 2, items: [] })));
  }

  // Another tab translated, evicted or cleared summary translations:
  // drop this tab's persisted-backed memory copies (session-only
  // entries stay) and let surfaces repaint from the fresh cache, so a
  // cleared translation does not keep painting 已译 here and a new one
  // is not paid for twice.
  function onRemoteChange(event) {
    if (!store) return;
    if (event.key !== store.keys.translationSummaries && event.key !== null) return;
    if (event.key && store.isTemporary(event.key)) return;
    store.forget(store.keys.translationSummaries);
    for (const key of [...summaryMemory.keys()]) {
      if (!sessionOnlyKeys.has(key)) summaryMemory.delete(key);
    }
    document.dispatchEvent(new CustomEvent("acp:summary-translations-synced"));
  }

  return Object.freeze({
    fingerprints: summaryFingerprints,
    get: getSummaryTranslation,
    save: saveSummaryTranslation,
    list: summaryTranslations,
    count: summaryCacheCount,
    clear: clearSummaryTranslations,
    onRemoteChange,
  });
}

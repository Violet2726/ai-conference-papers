// Title/abstract translation cache: paid-for reading content keyed by
// paper id, validated against one source fingerprint (id + title +
// abstract). A fingerprint mismatch invalidates the whole entry —
// re-translating one corrected field costs less than the machinery
// needed to keep the other. The service task record owns PDF tasks;
// this cache is the browser's own store for summary translations.
//
// Correctness rests on three simple rules:
// - an entry is only shown for the exact source it was translated
//   from (fingerprint equality, checked at read time);
// - clearing bumps a generation counter stored with the cache, and a
//   result that started before the clear is discarded on save;
// - writes are whole-cache read-modify-writes serialized through the
//   shared store lock when Web Locks exist, so two tabs translating
//   different papers do not drop each other's entry. Without Web
//   Locks the write still happens; the worst case is one tab's entry
//   overwriting another's, which a re-translation repairs.

const SUMMARY_TRANSLATION_LIMIT = 500;

export function createSummaryCache({ store, usageText }) {
  const key = store?.keys.translationSummaries;
  // Entries whose persist failed live only in this tab, tagged with
  // the generation they belong to so a clear (here or elsewhere)
  // drops them instead of letting them repaint 已译.
  const sessionOnly = new Map();
  let memoryGeneration = 0;

  async function fingerprint(paper) {
    const bytes = new TextEncoder().encode(
      JSON.stringify([paper.id, paper.title || "", paper.abstract || ""]),
    );
    const hash = await crypto.subtle.digest("SHA-256", bytes);
    return [...new Uint8Array(hash)]
      .map((byte) => byte.toString(16).padStart(2, "0")).join("");
  }

  // Parsed cache memoized on the stored string: every result card asks
  // whether its paper has a cached translation, so parse once per
  // cache write, not once per card.
  let summaryCacheMemo = { raw: undefined, value: null };
  function parse(raw) {
    if (!raw) return { generation: 0, items: [] };
    try {
      const parsed = JSON.parse(raw);
      if (!Number.isInteger(parsed?.generation) || !Array.isArray(parsed.items)) {
        return null;
      }
      return {
        generation: parsed.generation,
        items: parsed.items.filter((item) => item &&
          typeof item.paper_id === "string" &&
          typeof item.source_digest === "string" &&
          typeof item.source_title === "string" &&
          typeof item.title === "string" &&
          typeof item.abstract === "string"),
      };
    } catch {
      return null;
    }
  }
  function read() {
    const raw = store?.get(key);
    if (summaryCacheMemo.raw === raw) return summaryCacheMemo.value;
    const value = parse(raw);
    summaryCacheMemo = { raw, value };
    return value;
  }
  // The generation other tabs see: read past this tab's memoized copy
  // so a clear committed elsewhere is honored before a save lands.
  function generation() {
    if (!store) return memoryGeneration;
    const committed = store.readPersisted?.(key);
    if (committed?.available) return parse(committed.value)?.generation ?? 0;
    return read()?.generation ?? memoryGeneration;
  }

  function sessionEntry(paperId, gen) {
    const held = sessionOnly.get(paperId);
    return held && held.generation === gen ? held.entry : null;
  }

  async function get(paper) {
    if (!paper?.id || !paper.title) return null;
    let digest;
    try { digest = await fingerprint(paper); }
    catch { return null; }
    const gen = generation();
    const entry = sessionEntry(paper.id, gen) ||
      read()?.items.find((item) => item.paper_id === paper.id);
    if (!entry) return null;
    if (entry.source_digest !== digest) {
      return { paper_id: paper.id, title: "", abstract: "", stale: true };
    }
    return { ...entry, stale: null };
  }

  async function save(paper, digest, result, expectedGeneration) {
    const entry = {
      paper_id: paper.id,
      source_digest: digest,
      source_title: paper.title,
      title: String(result.title || ""),
      abstract: String(result.abstract || ""),
      usage: result.usage || null,
      quality_checks: Array.isArray(result.quality_checks) ? result.quality_checks : [],
      review_note: `自动完整性检查${result.quality_checks?.length ? "已通过" : "结果已返回"}；语义忠实度需对照原文审阅。${usageText(result.usage)}`,
      created_at: new Date().toISOString(),
    };
    if (!store) {
      if (expectedGeneration !== memoryGeneration) return null;
      sessionOnly.set(paper.id, { entry, generation: expectedGeneration });
      return { ...entry, persisted: false, evicted: 0 };
    }
    const committed = await store.lock(key, () => {
      store.forget(key);
      const cache = read();
      if (!cache || cache.generation !== expectedGeneration) return null;
      cache.items = cache.items.filter((item) => item.paper_id !== paper.id);
      cache.items.unshift(entry);
      const evicted = cache.items.splice(SUMMARY_TRANSLATION_LIMIT);
      const persisted = store.set(key, JSON.stringify(cache));
      if (persisted) {
        sessionOnly.delete(paper.id);
        for (const item of evicted) sessionOnly.delete(item.paper_id);
      } else {
        sessionOnly.set(paper.id, { entry, generation: expectedGeneration });
      }
      return { ...entry, persisted, evicted: persisted ? evicted.length : 0 };
    });
    return committed ?? null;
  }

  // Display-only snapshot (labels, 已译 count); sourceTitle lets
  // callers refuse labels whose source title was corrected.
  function list() {
    const gen = generation();
    const byId = new Map();
    const entries = [
      ...[...sessionOnly.values()]
        .filter((held) => held.generation === gen)
        .map((held) => held.entry),
      ...(read()?.items || []),
    ];
    for (const item of entries) {
      if (item.title && !byId.has(item.paper_id)) {
        byId.set(item.paper_id, {
          id: item.paper_id, title: item.title, sourceTitle: item.source_title,
        });
      }
    }
    return [...byId.values()].slice(0, SUMMARY_TRANSLATION_LIMIT);
  }

  function count() {
    return list().length;
  }

  function hasEntries() {
    if (sessionOnly.size) return true;
    const raw = store?.get(key);
    return Boolean(read()?.items.length) ||
      (typeof raw === "string" && raw.length > 0 && !read());
  }

  async function clear() {
    sessionOnly.clear();
    if (!store) {
      memoryGeneration += 1;
      return false;
    }
    const persisted = await store.lock(key, () => {
      store.forget(key);
      const gen = (read()?.generation ?? generation()) + 1;
      return store.set(key, JSON.stringify({ generation: gen, items: [] }));
    });
    return persisted === true;
  }

  // Another tab translated, evicted or cleared: drop the memoized
  // copy, drop session entries from before a clear, and let surfaces
  // repaint from the fresh cache.
  function onRemoteChange(event) {
    if (!store || (event.key !== key && event.key !== null)) return;
    store.forget(key, { force: true });
    const gen = generation();
    let cleared = false;
    for (const [paperId, held] of sessionOnly) {
      if (held.generation !== gen) {
        sessionOnly.delete(paperId);
        cleared = true;
      }
    }
    if (cleared || event.key === null || event.newValue === null) {
      document.dispatchEvent(new CustomEvent("acp:summary-translations-cleared"));
    }
    document.dispatchEvent(new CustomEvent("acp:summary-translations-synced"));
  }

  return Object.freeze({
    fingerprint, get, save, list, count, hasEntries, clear,
    generation, onRemoteChange,
  });
}

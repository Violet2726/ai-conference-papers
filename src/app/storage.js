const KEYS = Object.freeze({
  theme: "acp-theme-v1",
  list: "acp-reading-list-v1",
  range: "acp-loaded-shards-v1",
  recent: "acp-recent-v1",
  saved: "acp-saved-v1",
  viewed: "acp-viewed-v1",
  read: "acp-read-v1",
  remember: "acp-remember-range-v1",
  manifest: "acp-manifest-v1",
  resultsView: "acp-results-view-v1",
  textSize: "acp-text-size-v1",
  focus: "acp-reader-focus-v1",
  readerLeading: "acp-reader-leading-v1",
  readerFont: "acp-reader-font-v1",
  positions: "acp-reader-positions-v1",
  abstractLang: "acp-abstract-lang-v1",
  translationSummaries: "acp-translation-summaries-v1",
  translationPending: "acp-translation-pending-v1",
  notes: "acp-notes-v1",
  compare: "acp-compare-v1",
});

// The stored-paper snapshot contract, shared by the reading list and
// the comparison tray, which must accept exactly the same records.
export const paperOptional = ["abstract", "track", "topic", "presentation", "url", "pdf_url", "doi", "openreview_id"];
export function validStoredPaper(paper) {
  return paper && typeof paper.id === "string" && typeof paper.title === "string" && typeof paper.venue === "string" &&
    Number.isFinite(Number(paper.year)) && Array.isArray(paper.authors) && paper.authors.every((name) => typeof name === "string") &&
    paperOptional.every((field) => paper[field] == null || typeof paper[field] === "string");
}

// Reader scroll positions, one entry per paper id. The stored value is a
// JSON object of paper id -> dialog scrollTop in pixels. Entries at the
// top (0) are not stored: reopening at the top is the default anyway.
// Bounded so a long reading history cannot grow the key without limit;
// the least recently read paper is evicted first.
export const READER_POSITIONS_LIMIT = 100;

export function parseReaderPositions(text) {
  if (typeof text !== "string" || !text) return {};
  let value;
  try { value = JSON.parse(text); } catch { return {}; }
  if (value === null || typeof value !== "object" || Array.isArray(value)) return {};
  const positions = {};
  for (const [id, scrollTop] of Object.entries(value)) {
    if (typeof id === "string" && id && Number.isFinite(scrollTop) && scrollTop > 0) positions[id] = scrollTop;
  }
  return positions;
}

export function updateReaderPositions(text, id, scrollTop) {
  const positions = parseReaderPositions(text);
  delete positions[id];
  if (Number.isFinite(scrollTop) && scrollTop > 0) positions[id] = scrollTop;
  const ids = Object.keys(positions);
  for (const stale of ids.slice(0, Math.max(0, ids.length - READER_POSITIONS_LIMIT))) delete positions[stale];
  return JSON.stringify(positions);
}

export function createLocalStore(announce) {
  const memory = new Map();
  const unreadableArrays = new Map();
  const temporaryArrays = new Set();
  let problem = "";

  function get(key) {
    if (memory.has(key)) return memory.get(key);
    let value = null;
    try { value = localStorage.getItem(key); }
    catch { problem = "无法访问浏览器存储，本次更改只保留到页面关闭。"; }
    memory.set(key, value);
    return value;
  }

  function readPersisted(key) {
    try { return { available: true, value: localStorage.getItem(key) }; }
    catch {
      problem = "无法读取浏览器存储中的最新版本。";
      return { available: false, value: null };
    }
  }

  function set(key, value) {
    memory.set(key, value);
    try { localStorage.setItem(key, value); temporaryArrays.delete(key); return true; }
    catch {
      temporaryArrays.add(key);
      problem = "无法写入浏览器存储，本次更改只保留到页面关闭。";
      announce(problem, "error");
      return false;
    }
  }

  function readArray(key, accept) {
    const text = get(key);
    if (text === null) return [];
    try {
      const value = JSON.parse(text);
      if (Array.isArray(value)) {
        // One pass: accept() validates whole paper snapshots, and a
        // 300-paper list paid for it twice per read.
        const valid = [], invalid = [];
        for (const item of value) (accept(item) ? valid : invalid).push(item);
        if (unreadableArrays.get(key) !== null) unreadableArrays.set(key, invalid);
        if (!invalid.length) return valid;
        problem = "部分本机数据格式异常，已读取可用记录并保留异常数据。";
        return valid;
      }
    } catch { /* preserve malformed browser data */ }
    unreadableArrays.set(key, null);
    problem = "部分本机数据格式异常，无法读取该记录，原始数据已保留。";
    return [];
  }

  function writeArray(key, value) {
    const unreadable = unreadableArrays.get(key);
    if (unreadable === null) {
      memory.set(key, JSON.stringify(value));
      temporaryArrays.add(key);
      problem = "原有本机数据无法解析，已保留原始数据，本次更改只保留到页面关闭。";
      announce(problem, "error");
      return false;
    }
    return set(key, JSON.stringify([...value, ...(unreadable || [])]));
  }

  function forget(key, { force = false } = {}) {
    if (force || !temporaryArrays.has(key)) {
      memory.delete(key);
      temporaryArrays.delete(key);
    }
    unreadableArrays.delete(key);
  }

  function forgetAll() {
    for (const key of memory.keys()) if (!temporaryArrays.has(key)) memory.delete(key);
    unreadableArrays.clear();
  }

  // Serialize a whole-value read-modify-write across tabs. Notes,
  // cached translations and the continuity collections each live in
  // one JSON value; without a lock two
  // tabs editing different papers can read the same old value and the
  // later write silently drops the earlier tab's entry. Inside the
  // task, forget(key) first so the read sees the last committed value,
  // not this tab's cached copy. Without Web Locks the task runs
  // unlocked; the worst case is a lost cross-tab update, never a
  // refused operation.
  async function lock(key, task, { durable = false } = {}) {
    // Paid submissions must see the committed record, even if an earlier
    // write failed locally. Never run these transactions without the lock.
    if (durable) {
      try {
        return await navigator.locks.request(key, async () => {
          memory.set(key, localStorage.getItem(key));
          temporaryArrays.delete(key);
          const result = task();
          await new Promise((resolve) => setTimeout(resolve, 0));
          return result;
        });
      } catch {
        return null;
      }
    }
    if (typeof navigator !== "undefined" && navigator.locks) {
      let started = false;
      try {
        return await navigator.locks.request(key, async () => {
          started = true;
          return task();
        });
      } catch (error) {
        if (started) throw error;
      }
    }
    return task();
  }

  // Locked read-modify-write for a whole-value array collection (saved
  // searches, recents, viewed, read marks): re-read the last committed
  // value inside the lock, let mutate derive the next array from it
  // (return null/undefined for no write), and write it back. Two tabs
  // adding different entries therefore merge instead of the later
  // whole-value write dropping the earlier tab's entry. A temporary
  // (session-only) value is not forgotten: it exists only in memory.
  function applyUpdate(key, read, write, mutate) {
    if (!temporaryArrays.has(key)) forget(key);
    const current = read();
    const next = mutate(current);
    if (next === null || next === undefined) return { value: current, written: false };
    return { value: next, written: write(next) };
  }
  function update(key, read, write, mutate) {
    return lock(key, () => applyUpdate(key, read, write, mutate));
  }
  const updateArray = (key, accept, mutate) =>
    update(key, () => readArray(key, accept), (next) => writeArray(key, next), mutate);
  // The same read-modify-write without the lock, for pagehide: closing
  // or reloading cannot wait for the cross-tab lock, and a locked write
  // queued at unload is simply lost (measured: a preview search shown
  // before reload never reached recent searches). The unlocked window
  // is the unload instant; the worst case is the same lost cross-tab
  // update the lock exists to prevent, never a refused operation.
  const updateArraySync = (key, accept, mutate) =>
    applyUpdate(key, () => readArray(key, accept), (next) => writeArray(key, next), mutate);
  // The same for a whole-value non-array record (reader positions):
  // mutate receives the last committed text and returns the next text.
  const updateValue = (key, mutate) =>
    update(key, () => get(key), (next) => set(key, next), mutate);

  return Object.freeze({
    keys: KEYS,
    get,
    readPersisted,
    set,
    readArray,
    writeArray,
    readRange: () => readArray(KEYS.range, (entry) => typeof entry === "string" && /^[a-z0-9]+\/\d{4}$/.test(entry)),
    rememberRange: () => get(KEYS.remember) !== "off",
    forget,
    forgetAll,
    lock,
    updateArray,
    updateArraySync,
    updateValue,
    isTemporary: (key) => temporaryArrays.has(key),
    get problem() { return problem; },
    // Browser acceptance uses these stores to create deterministic corruption and write races.
    fixture: Object.freeze({ memory, unreadableArrays, temporaryArrays }),
  });
}

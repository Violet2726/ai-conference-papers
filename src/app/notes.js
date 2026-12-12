// Personal research notes: the judgment a researcher writes while reading
// ("why this matters for my related work", "method X, weak eval"), kept
// per paper on this device. A note is the researcher's own content, like
// a cached translation: it shows on cards, filters the reading list,
// matches search, and rides in note/data exports — never in citations.
//
// Stored as one JSON object, paper id -> { text, updated }. Bounded like
// the other local collections: at most NOTE_LIMIT papers (least recently
// edited evicted first — but eviction is announced, never silent, because
// a note is authored content, not a cache) and NOTE_TEXT_LIMIT characters
// per note (the editor enforces it with maxlength).
export const NOTE_LIMIT = 1000;
export const NOTE_TEXT_LIMIT = 4000;

export function parseNotes(text) {
  if (typeof text !== "string" || !text) return {};
  let value;
  try { value = JSON.parse(text); } catch { return null; }
  if (value === null || typeof value !== "object" || Array.isArray(value)) return null;
  const notes = {};
  for (const [id, entry] of Object.entries(value)) {
    if (!id || !entry || typeof entry !== "object") continue;
    const noteText = typeof entry.text === "string" ? entry.text : "";
    if (!noteText.trim()) continue;
    notes[id] = {
      text: noteText.slice(0, NOTE_TEXT_LIMIT),
      updated: Number.isFinite(entry.updated) ? entry.updated : 0,
    };
  }
  return notes;
}

// Pure update over the stored string. Returns { text, evicted } where
// text is the new stored string (null when the existing value is
// malformed and must be preserved untouched), evicted lists paper ids
// dropped to stay within NOTE_LIMIT.
export function updateNotes(text, id, noteText, now = Date.now()) {
  const notes = parseNotes(text);
  if (notes === null) return { text: null, evicted: [] };
  delete notes[id];
  const trimmed = String(noteText ?? "").slice(0, NOTE_TEXT_LIMIT);
  if (trimmed.trim()) notes[id] = { text: trimmed, updated: now };
  const ids = Object.keys(notes);
  const evicted = ids.slice(0, Math.max(0, ids.length - NOTE_LIMIT));
  for (const stale of evicted) delete notes[stale];
  return { text: JSON.stringify(notes), evicted };
}

export function createNotes({ store, announce }) {
  const { keys } = store;
  let cache = null;
  let cacheRaw = undefined;

  function load() {
    const raw = store.get(keys.notes);
    if (cache && raw === cacheRaw) return cache;
    cacheRaw = raw;
    cache = parseNotes(raw) || {};
    return cache;
  }
  const get = (id) => load()[id]?.text || "";
  const has = (id) => !!load()[id];
  const count = () => Object.keys(load()).length;
  // The snapshot that travels with a search capture, like the read-id set:
  // [{ id, text }] so the corpus can filter and match without storage.
  const snapshot = () => Object.entries(load()).map(([id, entry]) => ({ id, text: entry.text }));

  function changed(paperId) {
    document.dispatchEvent(new CustomEvent("acp:notes-changed", { detail: { paperId } }));
  }

  function set(id, noteText) {
    const { text, evicted } = updateNotes(store.get(keys.notes), id, noteText);
    if (text === null) {
      announce("本机笔记数据格式异常，已保留原始数据，本次笔记未保存。", "error");
      return false;
    }
    const saved = store.set(keys.notes, text);
    cache = null;
    cacheRaw = undefined;
    if (evicted.length) {
      announce(`笔记已达上限（${NOTE_LIMIT} 篇），最早编辑的 ${evicted.length} 篇笔记已被移除。`, "error");
    }
    changed(id);
    return saved;
  }

  function clear() {
    const saved = store.set(keys.notes, "{}");
    cache = null;
    cacheRaw = undefined;
    changed(null);
    return saved;
  }

  // Another tab edited notes: drop the cached copy and let surfaces
  // repaint. The reader editor guards its own focused textarea.
  window.addEventListener("storage", (event) => {
    if (event.key !== keys.notes && event.key !== null) return;
    if (event.key && store.isTemporary(event.key)) return;
    store.forget(keys.notes);
    cache = null;
    cacheRaw = undefined;
    changed(null);
  });

  return Object.freeze({ get, has, count, snapshot, set, clear });
}

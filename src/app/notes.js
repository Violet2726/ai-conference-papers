// Personal research notes: the judgment a researcher writes while reading
// ("why this matters for my related work", "method X, weak eval"), kept
// per paper on this device. A note is the researcher's own content, like
// a cached translation: saving one keeps its paper in the reading list
// (the editor ensures membership, cap permitting), it shows on cards,
// filters the reading list, and
// rides in note/data exports — never in citations, and never in ordinary
// search matching or ranking (search receives noted ids only).
//
// Stored as one JSON object, paper id -> { text, updated }. A note is
// the researcher's own authored content, so it is never auto-evicted:
// there is no paper-count cap and no silent or announced removal. The
// only bound is NOTE_TEXT_LIMIT characters per note (the editor
// enforces it with maxlength); if browser storage itself fills up, the
// write fails honestly and the editor says so instead of dropping an
// older note to make room.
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

// Pure update over the stored string. Returns the new stored string,
// or null when the existing value is malformed and must be preserved
// untouched. Every other note is kept exactly as it was.
export function updateNotes(text, id, noteText, now = Date.now()) {
  const notes = parseNotes(text);
  if (notes === null) return null;
  delete notes[id];
  const trimmed = String(noteText ?? "").slice(0, NOTE_TEXT_LIMIT);
  if (trimmed.trim()) notes[id] = { text: trimmed, updated: now };
  return JSON.stringify(notes);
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
  // [{ id, text }] for the reading list's own note filter and exports.
  // Ordinary search receives ids() only, for the noted-only filter:
  // note text is not search input.
  const snapshot = () => Object.entries(load()).map(([id, entry]) => ({ id, text: entry.text }));
  const ids = () => Object.keys(load());

  function changed(paperId) {
    document.dispatchEvent(new CustomEvent("acp:notes-changed", { detail: { paperId } }));
  }

  // One compare-and-swap write against the freshest stored value.
  // `base` is the text the editor last knew to be stored for this
  // paper; if another tab has since saved a different version, the
  // write is refused as a conflict instead of silently overwriting
  // that version — the editor then lets the researcher choose.
  // Without a base (no editor context) the write is unconditional.
  function write(id, noteText, base) {
    if (!store.isTemporary(keys.notes)) store.forget(keys.notes);
    const raw = store.get(keys.notes);
    const notes = parseNotes(raw);
    if (notes === null) {
      announce("本机笔记数据格式异常，已保留原始数据，本次笔记未保存。", "error");
      return { saved: false };
    }
    const current = notes[id]?.text || "";
    const next = String(noteText ?? "").slice(0, NOTE_TEXT_LIMIT);
    if (base !== undefined && current !== base && current !== next) {
      // Repaint surfaces with the version that is actually stored.
      cache = null;
      cacheRaw = undefined;
      changed(id);
      return { saved: false, conflict: true, current };
    }
    const text = updateNotes(raw, id, noteText);
    const saved = store.set(keys.notes, text);
    cache = null;
    cacheRaw = undefined;
    changed(id);
    return { saved };
  }

  // Normal saves serialize across tabs so two tabs noting different
  // papers cannot drop each other's entry from the shared JSON value.
  function set(id, noteText, base) {
    return store.lock(keys.notes, () => write(id, noteText, base));
  }

  // Pagehide cannot wait for a lock: write synchronously against a
  // fresh re-read, still refusing to overwrite a conflicting version
  // another tab saved while this draft was open.
  function setSync(id, noteText, base) {
    return write(id, noteText, base);
  }

  function clear() {
    return store.lock(keys.notes, () => {
      const saved = store.set(keys.notes, "{}");
      cache = null;
      cacheRaw = undefined;
      changed(null);
      return saved;
    });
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

  return Object.freeze({ get, has, count, snapshot, ids, set, setSync, clear });
}

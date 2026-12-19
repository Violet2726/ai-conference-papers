import { failedEntriesChanged, manifestEntriesChanged, parsePaperId, queryHasNoSearchTerms, staleLoadedKeys } from "../corpus.js";
import { ensureMathRenderer } from "../paper-format.js";
import { $, $$, announce, fmt, formatBytes, icon, makeButton, narrow, openDialog } from "./ui.js";

export function createCatalog({
  state, filters, filterKeys, getView, setView, queryField,
  getPendingRecent, setPendingRecent,
  getSuccessfulSearch, getLastPage, getStaleSearch, setStaleSearch,
  requestSearch, queryState, selectQuery, addRecent, syncUrl, stateUrl,
  getReaderId, getReaderShard, refreshReader, refreshReadingListForShard,
  syncFacetGroups, syncFilterControls, updateFiltersVisibility,
  renderLoadState, renderBrowse, updateScope, store, corpus, isCorpusInstanceFailed,
}) {
  const { keys, readRange, rememberRange, writeArray } = store;
  let sharedKeys = null;
let manifest, manifestEntries = [], manifestByKey = new Map(), manifestVenues = [], manifestYears = [];
let manifestLoading = false, manifestError = "", manifestStale = false;
// When the directory was fetched; 0 = unknown age (offline cache),
// which counts as stale. Deployments land at most daily, so an older
// directory is worth one revalidation before a batch trusts its URLs.
let manifestFetchedAt = 0;
let manifestRefresh = null;
const MANIFEST_MAX_AGE_MS = 30 * 60 * 1000;
const loaded = new Set();
const loadedHashes = new Map();
// Shard failures are { message, status }; the status — never the
// message wording — decides whether a shard is gone (404).
const failedLoads = new Map();
let stats = { total: 0, facets: {}, counts: {} };
let batch = null, running = false, loadMessage = "";
const searchKeys = () => sharedKeys ? [...sharedKeys] : null;
// Search, saved snapshots and links use the same current range definition.
function searchScopeKeys() {
  if (sharedKeys) return [...sharedKeys];
  if (batch) {
    const target = new Set([...loaded, ...batch.keys]);
    if (target.size === manifestEntries.length) return manifestEntries.map((entry) => entry.key);
  }
  return [...loaded];
}
function searchScopeComplete(search) {
  return !!search && search.keys.length === search.scopeKeys.length &&
    search.keys.every((key) => loaded.has(key) && !failedLoads.has(key));
}
function searchProgress(search) {
  if (!search?.scopeKeys?.length) return null;
  const searched = search.keys.filter((key) => search.scopeKeys.includes(key)).length;
  const failed = search.scopeKeys.filter((key) => failedLoads.has(key)).length;
  const missing = search.scopeKeys.filter((key) => !manifestByKey.has(key)).length;
  return { searched, total: search.scopeKeys.length, failed, missing };
}
function resultCountText(total, page, per, search = getSuccessfulSearch()) {
  const progress = searchProgress(search);
  if (progress && (progress.searched < progress.total || progress.failed || progress.missing)) {
    return `已检索 ${progress.searched}/${progress.total} 届 · ${fmt(total)} 篇结果${progress.missing ? ` · ${progress.missing} 届未收录` : ""}${progress.failed ? ` · ${progress.failed} 届加载失败` : ""}`;
  }
  const start = (page - 1) * per;
  const end = Math.min(start + per, total);
  if (!total) return "0 篇结果";
  return narrow.matches
    ? `${fmt(total)} 篇 · ${fmt(start + 1)}–${fmt(end)}`
    : `${fmt(total)} 篇结果 · 显示 ${fmt(start + 1)}–${fmt(end)}`;
}
function scopedCount() {
  return sharedKeys ? [...sharedKeys].reduce((total, key) => total + (stats.counts[key] || 0), 0) : stats.total;
}
// Download cost is the gzip-compressed size the browser actually fetches.
// Totals come from the manifest when present; older cached directories
// without bytes_gz report no size rather than a guessed one.
function totalDownloadBytes() {
  const total = manifest?.totals?.bytes_gz;
  if (Number.isSafeInteger(total)) return total;
  if (manifestEntries.length && manifestEntries.every((entry) => Number.isSafeInteger(entry.bytes_gz))) {
    return manifestEntries.reduce((sum, entry) => sum + entry.bytes_gz, 0);
  }
  return null;
}
function batchDownloadedBytes() {
  if (!batch || !batch.completed) return null;
  let sum = 0;
  for (let index = 0; index < batch.completed; index++) {
    const entry = manifestByKey.get(batch.keys[index]);
    if (!Number.isSafeInteger(entry?.bytes_gz)) return null;
    sum += entry.bytes_gz;
  }
  return sum;
}
function scopeCorpusCount() {
  return sharedKeys
    ? [...sharedKeys].reduce((total, key) => total + (manifestByKey.get(key)?.count || 0), 0)
    : stats.total;
}
function persistRange() {
  if (!rememberRange()) return;
  const current = [...new Set([...readRange(), ...loaded])].filter((key) => manifestByKey.has(key));
  if (JSON.stringify(current) !== JSON.stringify(readRange())) writeArray(keys.range, current);
}
function shardLabel(entry) {
  return `${entry.venue} ${entry.year}`;
}
function rangeKeyLabel(key) {
  const entry = manifestByKey.get(key);
  if (entry) return shardLabel(entry);
  const [slug, year] = key.split("/");
  const venue = manifestEntries.find((candidate) => candidate.key.startsWith(slug + "/"))?.venue || slug.toUpperCase();
  return `${venue} ${year}`;
}
function unavailableScopeKeys() {
  return sharedKeys ? [...sharedKeys].filter((key) => !manifestByKey.has(key)) : [];
}
function unavailableRangeFilter() {
  if (state.venue && !manifestVenues.includes(state.venue)) return { key: null, label: state.venue };
  if (!state.venue || !state.year) return null;
  const venueEntry = manifestEntries.find((entry) => entry.venue === state.venue);
  if (!venueEntry) return { key: null, label: `${state.venue} ${state.year}` };
  const key = `${venueEntry.key.split("/")[0]}/${state.year}`;
  return manifestByKey.has(key) ? null : { key, label: `${state.venue} ${state.year}` };
}
function suggestedEdition(key) {
  const [slug, year] = key.split("/");
  return manifestEntries.filter((entry) => entry.key.startsWith(slug + "/"))
    .sort((a, b) => Math.abs(a.year - Number(year)) - Math.abs(b.year - Number(year)) || b.year - a.year)[0] || null;
}
function shardForId(id) {
  const identity = parsePaperId(id);
  return identity ? manifestByKey.get(identity.slug + "/" + identity.year) : undefined;
}
function validateManifest(data) {
  if (!Array.isArray(data?.files) || !data.files.length || !Number.isSafeInteger(data?.totals?.papers)) throw new Error("目录格式异常");
  // The revision is the upstream commit SHA (40 hex; update_data.py
  // enforces the same rule). Revalidation and failed-shard recovery
  // branch on it, so a malformed value must fail here rather than
  // degrade those comparisons. Absence is tolerated: consumers fall
  // back to comparing directory entries.
  if (data.revision !== undefined && (typeof data.revision !== "string" || !/^[0-9a-f]{40}$/.test(data.revision))) throw new Error("目录中的版本格式异常");
  const entries = data.files.map((file) => {
    const match = /^papers\/([a-z0-9]+)\/(\d{4})\.jsonl$/.exec(file?.path);
    if (!match || +match[2] !== file.year || typeof file.venue !== "string" || !file.venue ||
        !Number.isSafeInteger(file.papers) || file.papers < 0 || !/^[a-f0-9]{64}$/.test(file.hash || "")) throw new Error("目录中的会议年份格式异常");
    return {
      key: match[1] + "/" + match[2], venue: file.venue, year: file.year, count: file.papers, hash: file.hash,
      tracks: file.tracks && typeof file.tracks === "object" ? file.tracks : {},
      coverage: file.coverage && typeof file.coverage === "object" ? file.coverage : {},
      bytes: Number.isSafeInteger(file.bytes) ? file.bytes : null,
      bytes_gz: Number.isSafeInteger(file.bytes_gz) ? file.bytes_gz : null,
      sha256: typeof file.sha256 === "string" ? file.sha256 : "",
      retrieved: typeof file.retrieved === "string" ? file.retrieved : "",
      sources: Array.isArray(file.sources) ? file.sources.filter((source) => typeof source === "string") : [],
    };
  });
  if (new Set(entries.map((entry) => entry.key)).size !== entries.length ||
      entries.reduce((total, entry) => total + entry.count, 0) !== data.totals.papers) throw new Error("目录中的篇数不一致");
  return entries;
}
function urlRange() {
  if (sharedKeys) return [...sharedKeys];
  if (!state.venue) return [];
  return manifestEntries.filter((entry) => entry.venue === state.venue && (!state.year || +state.year === entry.year)).map((entry) => entry.key);
}
function applyManifest(data) {
  manifestEntries = validateManifest(data);
  manifest = data;
  manifestByKey = new Map(manifestEntries.map((entry) => [entry.key, entry]));
  const observed = new Set(manifestEntries.map((entry) => entry.venue));
  manifestVenues = [...new Set([...(Array.isArray(data.venues) ? data.venues : []), ...observed])].filter((venue) => observed.has(venue));
  manifestYears = [...new Set(manifestEntries.map((entry) => entry.year))].sort((a, b) => a - b);
  $("#stat-total").textContent = fmt(data.totals.papers);
  $("#stat-venues").textContent = manifestVenues.length;
  $("#stat-years").textContent = manifestYears.length === 1 ? manifestYears[0] : `${manifestYears[0]}–${manifestYears.at(-1)}`;
  $("#catalog-stats").hidden = false;
  for (const select of $$("[data-range-venue]")) {
    setOptions(select, manifestVenues.map((venue) => [venue, venue]));
    selectRange(select.parentElement.parentElement);
  }
  renderBrowse();
}
function restoreRequestedRange() {
  const explicit = urlRange();
  const saved = !sharedKeys && rememberRange() ? readRange() : [];
  const requested = [...new Set([...explicit, ...saved])].filter((key) => manifestByKey.has(key));
  if (requested.length) startBatch(requested, saved.length ? "恢复上次的检索范围" : "加载链接指定的范围");
}
function readCachedManifest() {
  const text = store.get(store.keys.manifest);
  if (!text) return null;
  try {
    const data = JSON.parse(text);
    validateManifest(data);
    return data;
  } catch { return null; }
}
// One fetch + parse + validate path for the directory: the initial load,
// the pre-batch revalidation and the failed-shard recovery all read the
// same file and only differ in how they handle failure. A network failure
// keeps its raw TypeError so loadManifest can report "网络连接中断".
async function fetchManifest() {
  const response = await fetch("assets/manifest.json", { cache: "no-cache" });
  if (!response.ok) throw new Error(`读取失败（HTTP ${response.status}）`);
  let text, data;
  try {
    text = await response.text();
    data = JSON.parse(text);
  } catch { throw new Error("无法解析目录"); }
  return { text, data, entries: validateManifest(data) };
}
async function loadManifest() {
  if (manifestLoading) return;
  manifestLoading = true;
  manifestError = "";
  renderLoadState();
  let restoredFromCache = false;
  try {
    const { text, data } = await fetchManifest();
    applyManifest(data);
    store.set(store.keys.manifest, text);
    manifestFetchedAt = Date.now();
    restoreRequestedRange();
  } catch (error) {
    const cached = readCachedManifest();
    if (cached) {
      applyManifest(cached);
      manifestFetchedAt = 0;
      restoredFromCache = true;
      restoreRequestedRange();
    } else {
      manifestError = error instanceof TypeError ? "网络连接中断" : error.message;
    }
  } finally {
    manifestStale = restoredFromCache;
    manifestLoading = false;
    renderLoadState();
    updateScope();
    if (getReaderId() !== null) refreshReader();
    if (manifest && !batch && (queryHasNoSearchTerms(state.q) || unavailableRangeFilter() || unavailableScopeKeys().length)) requestSearch({ reset: false });
  }
}
function setOptions(select, options) {
  select.replaceChildren(...options.map(([value, text]) => new Option(text, value)));
}
function selectRange(container, preferredYear) {
  const venue = $("[data-range-venue]", container).value;
  const selected = manifestEntries.filter((entry) => entry.venue === venue).sort((a, b) => b.year - a.year);
  const year = $("[data-range-year]", container);
  if (year.dataset.venue !== venue) {
    setOptions(year, selected.map((entry) => [entry.year, entry.year]));
    year.dataset.venue = venue;
  }
  if (preferredYear && selected.some((entry) => entry.year === +preferredYear)) year.value = preferredYear;
  const entry = selected.find((item) => item.year === +year.value);
  const button = $("[data-load-selected]", container);
  button.disabled = !entry || !!batch;
  const nextLabel = entry && loaded.has(entry.key) ? "查看论文" : "加载论文";
  if (button.dataset.label !== nextLabel) {
    button.dataset.label = nextLabel;
    button.innerHTML = nextLabel + (button.id === "start-load" ? icon("right", true) : "");
  }
  return entry;
}
for (const container of $$(".range-fields")) {
  for (const select of $$("select", container)) select.onchange = () => renderLoadState();
  $("[data-load-selected]", container).onclick = () => {
    const entry = selectRange(container);
    if (entry) activateRange(entry, container.id === "start-range");
  };
}
function activateRange(entry, start = false, browse = false) {
  const loadedEntry = loaded.has(entry.key);
  const unknownFilter = unavailableRangeFilter();
  if (start && queryField.value !== state.q) {
    state.q = queryField.value;
    selectQuery(state.q);
  }
  if (start && state.q.trim()) setPendingRecent(state.q);
  const firstSelection = !scopedCount() && loaded.size === 0 && !sharedKeys;
  if (browse) {
    // A matrix cell opens the whole edition. Do not carry a previous search
    // task into that browse action or express the same scope as venue/year
    // filters as well as an explicit range.
    state.q = "";
    for (const key of filterKeys) state[key] = "";
    state.unread = false;
    state.noted = false;
    state.sort = "relevance";
    state.page = 1;
    selectQuery("");
    syncFilterControls();
  } else if (unknownFilter) {
    state.venue = entry.venue;
    state.year = String(entry.year);
    syncFilterControls();
  }
  if (loadedEntry && !browse) {
    state.venue = entry.venue;
    state.year = String(entry.year);
    state.page = 1;
    syncFilterControls();
  } else if (!browse && (start || firstSelection)) {
    state.page = 1;
  }
  const replacesScope = start || browse || firstSelection || !!unknownFilter || unavailableScopeKeys().length > 0 ||
    (!!sharedKeys && ![...sharedKeys].some((key) => manifestByKey.has(key)));
  const expandedScope = !replacesScope && sharedKeys && !sharedKeys.has(entry.key);
  if (replacesScope) sharedKeys = new Set([entry.key]);
  if (expandedScope) sharedKeys.add(entry.key);
  if (start || browse || loadedEntry || firstSelection) {
    setView("search", { push: replacesScope || loadedEntry || expandedScope, focus: browse || loadedEntry });
  }
  else if (expandedScope) syncUrl("push");
  if (!loadedEntry) startBatch([entry.key], "加载所选范围");
  else {
    if ($("#scope-dialog").open) $("#scope-dialog").close();
    requestSearch({ reset: false });
  }
  if (expandedScope) updateScope();
}
// The edition the start panel would load: inferred from an exact paper id
// or the venue/year filter when present, otherwise whatever the panel's
// selects currently show (the latest edition by default).
function startRangeEntry() {
  let preferredYear;
  const inferred = shardForId(state.q.trim());
  if (inferred) {
    $("#start-venue").value = inferred.venue;
    preferredYear = inferred.year;
  } else if (state.venue) {
    const startVenue = $("#start-venue");
    startVenue.value = manifestVenues.includes(state.venue) ? state.venue : manifestVenues[0];
    preferredYear = state.year;
  }
  return selectRange($("#start-range"), preferredYear);
}
// An explicit search submission is the intent to search now, not a request
// to be shown the load button: with nothing loaded yet, submitting loads
// the start panel's edition (whose size and download cost the panel has
// been disclosing) and the search runs when it arrives. Returns false
// when there is nothing sensible to auto-load — no directory yet, a scope
// already chosen, an unavailable filter — so the caller can fall back to
// prompting for a range instead.
function loadStartRange() {
  if (!manifest || loaded.size || sharedKeys || scopedCount() || unavailableRangeFilter()) return false;
  const entry = startRangeEntry();
  if (!entry) return false;
  activateRange(entry, true);
  return true;
}
function rangePrompt(event) {
  const explicitManager = event?.currentTarget?.matches?.("[data-open-scope]");
  if (!explicitManager && manifest && !loaded.size && !sharedKeys && !scopedCount() && !unavailableRangeFilter()) {
    startRangeEntry();
    renderLoadState();
    $("#start-load").focus({ preventScroll: true });
    return;
  }
  const dialog = $("#scope-dialog");
  const missing = unavailableScopeKeys();
  const filterKey = unavailableRangeFilter()?.key;
  const suggested = missing.map(suggestedEdition).find(Boolean) || (filterKey ? suggestedEdition(filterKey) : null);
  const selectedScope = sharedKeys?.size === 1 ? manifestByKey.get([...sharedKeys][0]) : null;
  const target = suggested || selectedScope || shardForId(state.q.trim());
  if (target) {
    $("#load-venue").value = target.venue;
    selectRange($(".range-fields", dialog), target.year);
  } else if (manifest && state.venue) {
    $("#load-venue").value = manifestVenues.includes(state.venue) ? state.venue : manifestVenues[0];
    selectRange($(".range-fields", dialog), state.year);
  }
  renderScopeIntent();
  openDialog(dialog, event?.currentTarget || document.activeElement);
  renderLoadState();
}
function unreadableScopeKeys() {
  // Editions whose shard 404'd and whose absence was confirmed against a
  // fresh, identical directory: the file is missing from the current
  // deployment, not merely from an old directory. They can never load until
  // the deployment changes, so the scope dialog offers removing them.
  return sharedKeys ? [...sharedKeys].filter((key) => {
    const failure = failedLoads.get(key);
    return failure?.status === 404 && failure.confirmedCurrent;
  }) : [];
}
function continueWithAvailableRange(suggested) {
  const missingFilter = unavailableRangeFilter();
  const unreadable = unreadableScopeKeys();
  const availableKeys = sharedKeys ? [...sharedKeys].filter((key) => manifestByKey.has(key) && !unreadable.includes(key)) : [];
  const chosen = suggested || (availableKeys.length ? manifestByKey.get(availableKeys[0]) : null);
  const next = new Set(availableKeys);
  if (!next.size && chosen) next.add(chosen.key);
  if (!next.size) return;
  if (missingFilter && chosen) {
    state.venue = chosen.venue;
    state.year = String(chosen.year);
    syncFilterControls();
  }
  sharedKeys = next;
  state.page = 1;
  syncUrl("replace");
  updateScope();
  $("#scope-dialog").close();
  requestSearch({ reset: false });
  const pending = [...sharedKeys].filter((key) => !loaded.has(key));
  if (pending.length) startBatch(pending, "加载已确认的会议年份");
}
function renderScopeIntent() {
  const intent = $("#scope-intent");
  const missing = unavailableScopeKeys();
  const invalidFilter = unavailableRangeFilter();
  const unreadable = unreadableScopeKeys();
  if (missing.length || invalidFilter || unreadable.length) {
    intent.hidden = false;
    intent.replaceChildren();
    const parts = [];
    const missingLabels = [...new Set([...missing.map(rangeKeyLabel), invalidFilter?.label].filter(Boolean))];
    if (missingLabels.length) parts.push(`${missingLabels.join("、")} 未收录于当前目录`);
    if (unreadable.length) parts.push(`${unreadable.map(rangeKeyLabel).join("、")} 在当前目录中无法读取`);
    intent.append(document.createTextNode(parts.join("；") + "。"));
    const firstKey = missing[0] || invalidFilter?.key || unreadable[0];
    const suggested = firstKey ? suggestedEdition(firstKey) : null;
    const validLabels = sharedKeys ? [...sharedKeys].filter((key) => manifestByKey.has(key) && !unreadable.includes(key)).map(rangeKeyLabel) : [];
    const label = suggested && !validLabels.length ? `改用 ${shardLabel(suggested)}`
      : validLabels.length ? unreadable.length ? `移除无法读取的届，继续使用 ${validLabels.join("、")}` : `移除未收录项，继续使用 ${validLabels.join("、")}` : "选择可用会议年份";
    const button = makeButton(label, () => {
      if (suggested || validLabels.length) continueWithAvailableRange(validLabels.length ? null : suggested);
      else $("#load-venue").focus();
    }, "text-btn");
    intent.append(" ", button);
    return;
  }
  intent.hidden = getView() !== "search" || !!scopedCount() || !state.q;
  intent.textContent = `选择要检索的会议和年份。加载后会搜索“${state.q}”。`;
}
for (const button of $$("[data-open-scope]")) button.onclick = rangePrompt;
$("#manifest-retry").onclick = loadManifest;

function manifestIsStale() {
  return !!manifest && Date.now() - manifestFetchedAt > MANIFEST_MAX_AGE_MS;
}
async function refreshManifest() {
  // Best-effort: any failure keeps the current directory and the load
  // proceeds with it. The 404/retry path still covers a deployment that
  // lands after this check, so a failed revalidation must never block a load.
  // Stamp the attempt up front: without it, a failed refresh would leave
  // the directory "stale" and startBatch would revalidate forever instead
  // of loading.
  manifestFetchedAt = Date.now();
  try {
    const { text, data, entries } = await fetchManifest();
    const changed = (data.revision && data.revision !== manifest?.revision) || manifestEntriesChanged(entries, manifestByKey);
    if (!changed) {
      manifestStale = false;
      return [];
    }
    const previousByKey = manifestByKey;
    applyManifest(data);
    store.set(store.keys.manifest, text);
    manifestStale = false;
    // A changed directory means the papers already in memory may belong to
    // the old build. Drop every loaded edition whose entry vanished or
    // moved hash, so results never mix two index revisions under the new
    // revision's freshness line and export stamp. startBatch re-loads the
    // evicted editions that are still in the current search scope; the rest
    // stay unloaded until the user loads them again.
    const evicted = [];
    for (const key of staleLoadedKeys(loaded, entries, previousByKey)) {
      try {
        stats = await corpus("unload", { key });
        loaded.delete(key);
        loadedHashes.delete(key);
        evicted.push(key);
      } catch {
        // Unload failed (the worker is gone): keep the edition marked
        // loaded so the terminal path, not a half-evicted corpus, decides
        // the recovery.
      }
    }
    renderLoadState();
    updateScope();
    document.dispatchEvent(new CustomEvent("acp:catalog-source-changed"));
    if (evicted.length) {
      if (getReaderId() !== null && evicted.some((key) => getReaderShard()?.key === key)) refreshReader();
      announce(`论文目录已更新，${evicted.map(rangeKeyLabel).join("、")}的旧数据已移除。`);
    }
    return evicted;
  } catch {
    manifestStale = true;
    return [];
  }
}
function requestManifestRefresh() {
  if (!manifestRefresh) {
    const pending = refreshManifest();
    const shared = pending.finally(() => {
      if (manifestRefresh === shared) manifestRefresh = null;
    });
    manifestRefresh = shared;
  }
  return manifestRefresh;
}
async function resolvePaperForTranslation(paper, { fresh = false } = {}) {
  if (!paper?.id || !manifest) return { status: "unknown" };
  if (manifestRefresh) await manifestRefresh;
  else if (fresh || manifestStale || manifestIsStale()) await requestManifestRefresh();
  if (!manifest || manifestLoading || manifestStale || manifestRefresh) {
    return { status: "unknown" };
  }
  const entry = shardForId(paper.id);
  if (!entry || !loaded.has(entry.key) || loadedHashes.get(entry.key) !== entry.hash) {
    return { status: "unknown" };
  }
  let current;
  try {
    current = await corpus("paper", { id: paper.id });
  } catch {
    return { status: "unknown" };
  }
  if (manifestRefresh || manifestLoading || manifestStale ||
      manifestByKey.get(entry.key)?.hash !== entry.hash ||
      loadedHashes.get(entry.key) !== entry.hash || !current) {
    return { status: "unknown" };
  }
  const sameSource = current.title === paper.title &&
    (current.abstract || "") === (paper.abstract || "");
  return {
    status: sameSource ? "current" : "changed",
    paper: current,
    source: { key: entry.key, hash: entry.hash },
  };
}
function isTranslationSourceCurrent(source) {
  if (!source || manifestLoading || manifestRefresh || manifestStale || manifestIsStale()) return false;
  return manifestByKey.get(source.key)?.hash === source.hash &&
    loaded.has(source.key) && loadedHashes.get(source.key) === source.hash;
}
function startBatch(requested, label) {
  // Loading data is the intent signal for the lazy KaTeX renderer: it
  // downloads alongside the shards, so formulas are ready with the first
  // cards instead of swapping in afterwards.
  ensureMathRenderer();
  if (manifestRefresh) {
    const scopeBefore = searchScopeKeys();
    const waitForRefresh = manifestRefresh;
    waitForRefresh.then(
      (evicted) => startBatch(
        [...requested, ...(evicted || []).filter((key) => scopeBefore.includes(key))],
        label,
      ),
      () => startBatch(requested, label),
    );
    return;
  }
  // A tab left open across a deployment holds shard URLs that no longer
  // exist. Before starting a new batch, revalidate a directory older than
  // the threshold so the batch loads from current URLs instead of 404ing
  // one shard at a time. A batch already running keeps its URLs, and a
  // refresh already in flight is shared rather than started twice. Evicted
  // editions that are still in the current search scope join this batch, so
  // the scope the user is working in stays complete on the new directory.
  if (!batch && manifestIsStale()) {
    const scopeBefore = searchScopeKeys();
    requestManifestRefresh().then((evicted) => startBatch([...requested, ...(evicted || []).filter((key) => scopeBefore.includes(key))], label), () => startBatch(requested, label));
    return;
  }
  const available = requested.filter((key) => manifestByKey.has(key) && !loaded.has(key));
  if (!available.length) return;
  if (batch) {
    for (const key of available) if (!batch.keys.includes(key)) batch.keys.push(key);
    renderLoadState();
    return;
  }
  batch = { keys: [...new Set(available)], current: null, completed: 0, failed: 0, paused: false, label };
  loadMessage = "";
  renderLoadState();
  runBatch();
}
async function runBatch() {
  if (running || !batch) return;
  running = true;
  while (!batch.paused && batch.completed < batch.keys.length) {
    if (manifestRefresh) {
      const waitingForRefresh = manifestRefresh;
      await waitingForRefresh;
      if (!batch || batch.paused) break;
    }
    const key = batch.keys[batch.completed];
    const entry = manifestByKey.get(key);
    batch.current = entry;
    failedLoads.delete(key);
    renderLoadState();
    try {
      stats = await corpus("load", entry);
      if (manifestByKey.get(key)?.hash === entry.hash) {
        loaded.add(key);
        loadedHashes.set(key, entry.hash);
      } else {
        // The manifest can change while a shard request is in flight. Never
        // mark those old bytes as belonging to the new manifest version.
        stats = await corpus("unload", { key });
        loaded.delete(key);
        loadedHashes.delete(key);
        const currentEntry = manifestByKey.get(key);
        if (currentEntry && !batch.keys.slice(batch.completed + 1).includes(key)) {
          batch.keys.push(key);
        }
      }
      if (!loaded.has(key)) {
        batch.completed++;
        batch.current = null;
        continue;
      }
      await refreshReadingListForShard(key);
      persistRange();
      updateScope();
      if (getPendingRecent() && getPendingRecent() === state.q && scopedCount()) {
        setPendingRecent("");
        addRecent();
      }
      if (getReaderId() !== null && getReaderShard()?.key === key) refreshReader();
    } catch (error) {
      failedLoads.set(key, { message: error.message, status: error.status ?? null });
      batch.failed++;
      if (getReaderId() !== null) refreshReader();
    }
    batch.completed++;
    batch.current = null;
    // Refresh incrementally while a batch is active, keeping existing rows
    // usable. A delayed refresh reads the newest query and filters.
    if (stats.total && !getLastPage().papers.length) requestSearch({ reset: false });
    else scheduleCorpusRefresh();
  }
  running = false;
  if (batch.completed === batch.keys.length) {
    const finished = batch;
    batch = null;
    const finishedScope = new Set([...loaded, ...finished.keys]);
    if (finished.failed && finishedScope.size === manifestEntries.length) {
      sharedKeys = new Set(manifestEntries.map((entry) => entry.key));
      syncUrl("replace");
    }
    loadMessage = finished.failed ? `完成 ${finished.completed - finished.failed} 个，失败 ${finished.failed} 个会议年份。` :
      `已加载 ${fmt(stats.total)} 篇论文。`;
    if ($("#scope-dialog").open && !finished.failed && finished.label === "加载所选范围" && getView() === "search") $("#scope-dialog").close();
    else if (!$("#scope-dialog").open && finished.failed) announce("部分论文加载失败，可在检索范围中重试。", "error");
    clearTimeout(corpusRefreshTimer);
    corpusRefreshTimer = 0;
    requestSearch({ reset: false });
  }
  renderLoadState();
}
let corpusRefreshTimer;
function scheduleCorpusRefresh() {
  if (corpusRefreshTimer) return;
  corpusRefreshTimer = setTimeout(() => {
    corpusRefreshTimer = 0;
    requestSearch({ reset: false });
  }, 450);
}
$("#load-all-btn").onclick = () => {
  sharedKeys = null;
  syncUrl("replace");
  startBatch(manifestEntries.map((entry) => entry.key), "加载全库");
  updateScope();
};
$("#pause-btn").onclick = () => {
  if (!batch) return;
  batch.paused = !batch.paused;
  renderLoadState();
  if (!batch.paused) runBatch();
};
$("#retry-load-btn").onclick = retryFailedLoads;

let recoveryReloadFingerprint = "";
async function retryFailedLoads() {
  const failedKeys = [...failedLoads.keys()];
  const missingKeys = failedKeys.filter((key) => failedLoads.get(key)?.status === 404);
  if (!missingKeys.length) {
    startBatch(failedKeys, "重试失败项");
    return;
  }
  if ($("#export-dialog").open && $("#export-download").disabled) {
    announce("请先取消当前导出，再更新论文目录。", "error");
    return;
  }
  const button = $("#retry-load-btn");
  button.disabled = true;
  try {
    const { data, entries } = await fetchManifest();
    // This is a fresh directory read: stamp it so a batch started right
    // after this retry does not revalidate the same directory again.
    manifestFetchedAt = Date.now();
    // The directory changed when its revision moved, or when any failed
    // edition is missing from the fresh directory or listed under a
    // different content hash — the revision alone does not catch a rebuild
    // that kept it. Only then is a reload the recovery.
    const directoryChanged = (data.revision && data.revision !== manifest?.revision) ||
      failedEntriesChanged(entries, manifestByKey, missingKeys);
    if (directoryChanged) {
      const freshByKey = new Map(entries.map((entry) => [entry.key, entry]));
      const fingerprint = `${data.revision || ""}|${missingKeys.map((key) => freshByKey.get(key)?.hash || "").join(",")}`;
      let previous = "";
      try { previous = sessionStorage.getItem("acp-data-recovery-fingerprint") || ""; }
      catch { throw new Error("无法保存恢复状态，请检查浏览器存储后重试。"); }
      if (previous === fingerprint || recoveryReloadFingerprint === fingerprint) {
        throw new Error("当前数据版本的分片仍不可读取。请检查网络后重试。");
      }
      try { sessionStorage.setItem("acp-data-recovery-fingerprint", fingerprint); }
      catch { throw new Error("无法保存恢复状态，请检查浏览器存储后重试。"); }
      recoveryReloadFingerprint = fingerprint;
      let target = new Set(searchScopeKeys());
      if (!target.size) target = new Set([...loaded, ...failedLoads.keys()]);
      history.replaceState(history.state, "", stateUrl(getView(), target, location.hash));
      announce("发现新版论文目录，正在重新加载并恢复当前范围。");
      location.reload();
      return;
    }
    // The fresh directory is identical for the failed editions: the files
    // are missing from the current deployment, not from an old directory.
    // Re-fetching the same content-addressed URLs cannot help, so do not
    // re-run the batch for them. Mark them confirmed, say so honestly, and
    // let the scope dialog offer removing them; other failures still get
    // their plain retry.
    for (const key of missingKeys) failedLoads.get(key).confirmedCurrent = true;
    const labels = missingKeys.map(rangeKeyLabel);
    announce(`当前目录已是最新，但${labels.join("、")}仍无法读取。可能正在部署更新，稍后再刷新页面重试，或在检索范围中移除这些届继续使用已加载范围。`, "error");
    const retryable = failedKeys.filter((key) => failedLoads.get(key)?.status !== 404);
    if (retryable.length) startBatch(retryable, "重试失败项");
  } catch (error) {
    announce(`无法恢复论文数据：${error.message}`, "error");
  } finally {
    renderLoadState();
    if (getReaderId() !== null) refreshReader();
  }
}


  return Object.freeze({
    get manifest() { return manifest; },
    get entries() { return manifestEntries; },
    get byKey() { return manifestByKey; },
    get venues() { return manifestVenues; },
    get years() { return manifestYears; },
    get loading() { return manifestLoading; },
    get error() { return manifestError; },
    get stale() { return manifestStale; },
    get fetchedAt() { return manifestFetchedAt; },
    // True while a directory revalidation is in flight. A refresh applies
    // the new directory first and evicts changed editions one by one, so
    // between applyManifest and the last unload the catalog and the corpus
    // disagree about which index version the loaded papers belong to — an
    // export started in that window would stamp the new revision on the
    // old build's rows. The exporter refuses while this is true.
    get refreshInFlight() { return !!manifestRefresh; },
    loaded,
    loadedHashes,
    failedLoads,
    get stats() { return stats; },
    get batch() { return batch; },
    get running() { return running; },
    get loadMessage() { return loadMessage; },
    get scope() { return sharedKeys; },
    totalDownloadBytes,
    batchDownloadedBytes,
    setScope(value) { sharedKeys = value; },
    searchKeys,
    searchScopeKeys,
    searchScopeComplete,
    searchProgress,
    resultCountText,
    scopedCount,
    scopeCorpusCount,
    persistRange,
    shardLabel,
    rangeKeyLabel,
    unavailableScopeKeys,
    unavailableRangeFilter,
    suggestedEdition,
    shardForId,
    resolvePaperForTranslation,
    isTranslationSourceCurrent,
    validateManifest,
    loadManifest,
    setOptions,
    selectRange,
    activateRange,
    loadStartRange,
    rangePrompt,
    continueWithAvailableRange,
    renderScopeIntent,
    startBatch,
    runBatch,
    scheduleCorpusRefresh,
    retryFailedLoads,
    urlRange,
    fixture: Object.freeze({
      get manifest() { return manifest; }, set manifest(value) { manifest = value; },
      get entries() { return manifestEntries; }, set entries(value) { manifestEntries = value; },
      get byKey() { return manifestByKey; }, set byKey(value) { manifestByKey = value; },
      get venues() { return manifestVenues; }, set venues(value) { manifestVenues = value; },
      get years() { return manifestYears; }, set years(value) { manifestYears = value; },
      get loading() { return manifestLoading; }, set loading(value) { manifestLoading = value; },
      get error() { return manifestError; }, set error(value) { manifestError = value; },
      get stale() { return manifestStale; }, set stale(value) { manifestStale = value; },
      get fetchedAt() { return manifestFetchedAt; }, set fetchedAt(value) { manifestFetchedAt = value; },
      get batch() { return batch; }, set batch(value) { batch = value; },
      get stats() { return stats; }, set stats(value) { stats = value; },
      get running() { return running; }, set running(value) { running = value; },
      get loadMessage() { return loadMessage; }, set loadMessage(value) { loadMessage = value; },
    }),
  });
}

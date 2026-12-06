/* Browser workspace for AI Conference Papers. The corpus worker owns loaded
   records. The page owns navigation, local preferences and rendered results. */
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const fmt = (number) => Number(number).toLocaleString("en-US");
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (character) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[character]);
const icon = (name, small = false) => `<svg class="icon${small ? " icon-sm" : ""}" aria-hidden="true"><use href="icons.svg#${name}"/></svg>`;
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
const narrow = matchMedia("(max-width: 58rem)");
const isApple = /Mac|iPhone|iPad/.test(navigator.platform);
const shortcut = isApple ? "⌘ K" : "Ctrl K";
const filters = { venue: "会议", year: "年份", presentation: "报告形式", track: "轨道", topic: "研究方向", author: "作者" };
const filterKeys = Object.keys(filters);
const sortOptions = ["relevance", "year-desc", "year-asc", "title"];
const queryField = $("#top-search");
const views = { search: $("#search-view"), browse: $("#browse-view"), list: $("#reading-list-panel") };
const state = { q: "", venue: "", year: "", track: "", topic: "", presentation: "", author: "", any: false, sort: "relevance", page: 1, per: 20 };
let view = "search", sharedKeys = null, previewEntry = false;
let pendingRecent = "";

const keys = {
  theme: "acp-theme-v1", list: "acp-reading-list-v1", range: "acp-loaded-shards-v1",
  recent: "acp-recent-v1", saved: "acp-saved-v1", remember: "acp-remember-range-v1", size: "acp-reader-size-v1",
};
const memory = new Map();
const unreadableArrays = new Map();
const temporaryArrays = new Set();
let storageProblem = "";
function getLocal(key) {
  if (memory.has(key)) return memory.get(key);
  let value = null;
  try { value = localStorage.getItem(key); }
  catch { storageProblem = "无法访问浏览器存储，本次更改只保留到页面关闭。"; }
  memory.set(key, value);
  return value;
}
function setLocal(key, value) {
  memory.set(key, value);
  try { localStorage.setItem(key, value); temporaryArrays.delete(key); return true; }
  catch {
    temporaryArrays.add(key);
    storageProblem = "无法写入浏览器存储，本次更改只保留到页面关闭。";
    announce(storageProblem, "error");
    return false;
  }
}
function readArray(key, accept) {
  const text = getLocal(key);
  if (text === null) return [];
  try {
    const value = JSON.parse(text);
    if (Array.isArray(value)) {
      const valid = value.filter(accept);
      const invalid = value.filter((item) => !accept(item));
      if (unreadableArrays.get(key) !== null) unreadableArrays.set(key, invalid);
      if (!invalid.length) return valid;
      storageProblem = "部分本机数据格式异常，已读取可用记录并保留异常数据。";
      return valid;
    }
  } catch { /* malformed browser data */ }
  unreadableArrays.set(key, null);
  storageProblem = "部分本机数据格式异常，无法读取该记录，原始数据已保留。";
  return [];
}
function writeArray(key, value) {
  const unreadable = unreadableArrays.get(key);
  if (unreadable === null) {
    memory.set(key, JSON.stringify(value));
    temporaryArrays.add(key);
    storageProblem = "原有本机数据无法解析，已保留原始数据，本次更改只保留到页面关闭。";
    announce(storageProblem, "error");
    return false;
  }
  return setLocal(key, JSON.stringify([...value, ...(unreadable || [])]));
}
const readRange = () => readArray(keys.range, (entry) => typeof entry === "string" && /^[a-z0-9]+\/\d{4}$/.test(entry));
const rememberRange = () => getLocal(keys.remember) !== "off";

let toastTimer;
function announce(message, kind = "") {
  const toast = $("#toast");
  const open = [...dialogOrigins.keys()].findLast((dialog) => dialog.open);
  (open || document.body).append(toast);
  clearTimeout(toastTimer);
  toast.className = kind ? "toast " + kind : "toast";
  toast.textContent = message;
  toastTimer = setTimeout(() => { toast.textContent = ""; }, 3800);
}
function scrollToView(element) {
  element.scrollIntoView({ block: "start", behavior: reducedMotion.matches ? "instant" : "smooth" });
}
function enableLocalScroll(root) {
  for (const formula of $$(".katex", root)) {
    if (!formula.closest("a") && formula.clientWidth && formula.scrollWidth > formula.clientWidth + 1) formula.tabIndex = 0;
    else formula.removeAttribute("tabindex");
  }
}

const dialogOrigins = new Map();
function openDialog(dialog, origin = document.activeElement) {
  if (dialog.open) return;
  dialogOrigins.set(dialog, origin);
  dialog.showModal();
  document.body.classList.add("dialog-open");
}
$$("dialog").forEach((dialog) => {
  let outside = false;
  dialog.addEventListener("pointerdown", (event) => {
    outside = event.target === dialog && !event.composedPath().some((element) => element.parentNode === dialog);
    if (outside) {
      const rect = dialog.getBoundingClientRect();
      outside = event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom;
    }
  });
  dialog.addEventListener("click", (event) => {
    if (event.target.closest("[data-close]")?.closest("dialog") === dialog || (event.target === dialog && outside)) dialog.close();
    outside = false;
  });
  dialog.addEventListener("close", () => {
    if (dialog.open) return;
    const origin = dialogOrigins.get(dialog);
    dialogOrigins.delete(dialog);
    document.body.classList.toggle("dialog-open", dialogOrigins.size > 0);
    const toast = $("#toast");
    if (toast.parentElement === dialog) {
      toast.textContent = "";
      document.body.append(toast);
    }
    const focus = document.activeElement;
    const nativeFallback = focus === $("#main") || focus === dialog || focus?.matches(":disabled");
    if (focus && focus !== document.body && !nativeFallback && focus !== origin && !dialog.contains(focus)) return;
    requestAnimationFrame(() => {
      if (dialogOrigins.size) return;
      const current = document.activeElement;
      if (current && current !== document.body && current !== $("#main") && current !== origin && !current.matches?.(":disabled") && !dialog.contains(current)) return;
      if (origin?.isConnected && origin.getClientRects().length && !origin.disabled) origin.focus({ preventScroll: true });
      else $(`#${view}-title`)?.focus({ preventScroll: true });
    });
  });
});

function connectCorpus() {
  const fallback = createCorpus();
  let worker;
  try { worker = new Worker("corpus.js"); }
  catch { return fallback; }
  let number = 0;
  let ready = false;
  let failed = false;
  const pending = new Map();
  worker.addEventListener("message", ({ data }) => {
    if (data.ready) { ready = true; return; }
    const request = pending.get(data.id);
    if (!request) return;
    pending.delete(data.id);
    if (data.error) request.reject(new Error(data.error));
    else request.resolve(data.value);
  });
  worker.addEventListener("error", (event) => {
    event.preventDefault();
    failed = true;
    if (ready) corpusInstanceFailed = true;
    worker.terminate();
    for (const request of pending.values()) {
      if (!ready) fallback(request.action, request.payload).then(request.resolve, request.reject);
      else request.reject(new Error("检索进程中断，请刷新页面恢复已加载范围"));
    }
    pending.clear();
  });
  return (action, payload) => {
    if (failed && !ready) return fallback(action, payload);
    if (failed) return Promise.reject(new Error("检索进程中断，请刷新页面恢复已加载范围"));
    return new Promise((resolve, reject) => {
      const id = ++number;
      pending.set(id, { action, payload, resolve, reject });
      worker.postMessage({ id, action, payload });
    });
  };
}
const corpus = connectCorpus();

function applyAppearance() {
  const theme = getLocal(keys.theme);
  if (theme === "dark" || theme === "light") document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
  for (const input of $$("[name=theme]")) input.checked = input.value === (["dark", "light"].includes(theme) ? theme : "auto");
  const size = getLocal(keys.size) === "large" ? "large" : "normal";
  document.documentElement.dataset.readerSize = size;
  $("#reader-size").value = size;
}
for (const input of $$("[name=theme]")) input.onchange = () => { setLocal(keys.theme, input.value); applyAppearance(); };
$("#reader-size").onchange = (event) => { setLocal(keys.size, event.target.value); applyAppearance(); };
$("#remember-range").onchange = (event) => {
  setLocal(keys.remember, event.target.checked ? "on" : "off");
  if (event.target.checked) persistRange();
  settingsStatus();
};
$("#restore-clear").onclick = () => {
  if (writeArray(keys.range, [])) announce("已忘记上次加载的范围");
  settingsStatus();
};
$("#settings-clear-recent").onclick = () => {
  if (writeArray(keys.recent, [])) announce("已清除最近搜索");
  settingsStatus();
};
function settingsStatus() {
  const count = readRange().length;
  $("#remember-range").checked = rememberRange();
  $("#restore-clear").disabled = count === 0;
  $("#settings-clear-recent").disabled = recentSearches().length === 0;
  $("#restore-note").textContent = [count ? `已记住 ${fmt(count)} 个会议年份。` : "尚未记住任何会议年份。", storageProblem].filter(Boolean).join(" ");
}
function showSettings(event) {
  settingsStatus();
  openDialog($("#settings-dialog"), event.currentTarget);
}
$("#settings-btn").onclick = showSettings;
$("#privacy-btn").onclick = showSettings;
$("#help-btn").onclick = (event) => openDialog($("#help-modal"), event.currentTarget);
$("#kbd-hint").textContent = shortcut;
$("#help-key").textContent = shortcut;

let manifest, manifestEntries = [], manifestByKey = new Map(), manifestVenues = [], manifestYears = [];
let manifestLoading = false, manifestError = "";
const loaded = new Set();
const failedLoads = new Map();
let stats = { total: 0, facets: {}, counts: {} };
let batch = null, running = false, loadMessage = "";
let corpusInstanceFailed = false;
const searchKeys = () => sharedKeys ? [...sharedKeys] : null;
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
function resultCountText(total, page, per, search = successfulSearch) {
  const progress = searchProgress(search);
  if (progress && (progress.searched < progress.total || progress.failed || progress.missing)) {
    return `已检索 ${progress.searched}/${progress.total} 届 · ${fmt(total)} 篇结果${progress.missing ? ` · ${progress.missing} 届未收录` : ""}${progress.failed ? ` · ${progress.failed} 届加载失败` : ""}`;
  }
  const start = (page - 1) * per;
  return total
    ? `${fmt(total)} 篇结果 · 显示 ${fmt(start + 1)}–${fmt(Math.min(start + per, total))}`
    : "0 篇结果";
}
function scopedCount() {
  return sharedKeys ? [...sharedKeys].reduce((total, key) => total + (stats.counts[key] || 0), 0) : stats.total;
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
function validateManifest(data) {
  if (!Array.isArray(data?.files) || !data.files.length || !Number.isSafeInteger(data?.totals?.papers)) throw new Error("目录格式异常");
  const entries = data.files.map((file) => {
    const match = /^papers\/([a-z0-9]+)\/(\d{4})\.jsonl$/.exec(file?.path);
    if (!match || +match[2] !== file.year || typeof file.venue !== "string" || !file.venue ||
        !Number.isSafeInteger(file.papers) || file.papers < 0 || !/^[a-f0-9]{64}$/.test(file.hash || "")) throw new Error("目录中的会议年份格式异常");
    return {
      key: match[1] + "/" + match[2], venue: file.venue, year: file.year, count: file.papers, hash: file.hash,
      tracks: file.tracks && typeof file.tracks === "object" ? file.tracks : {},
      coverage: file.coverage && typeof file.coverage === "object" ? file.coverage : {},
      bytes: Number.isSafeInteger(file.bytes) ? file.bytes : null,
      sha256: typeof file.sha256 === "string" ? file.sha256 : "",
      retrieved: typeof file.retrieved === "string" ? file.retrieved : "",
      sources: Array.isArray(file.sources) ? file.sources.filter((source) => typeof source === "string") : [],
    };
  });
  if (new Set(entries.map((entry) => entry.key)).size !== entries.length ||
      entries.reduce((total, entry) => total + entry.count, 0) !== data.totals.papers) throw new Error("目录中的篇数不一致");
  return entries;
}
async function loadManifest() {
  if (manifestLoading) return;
  manifestLoading = true;
  manifestError = "";
  renderLoadState();
  try {
    let response;
    try { response = await fetch("assets/manifest.json", { cache: "no-cache" }); }
    catch { throw new Error("网络连接中断"); }
    if (!response.ok) throw new Error(`读取失败（HTTP ${response.status}）`);
    let data;
    try { data = await response.json(); }
    catch { throw new Error("无法解析目录"); }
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
    const explicit = urlRange();
    const saved = !sharedKeys && rememberRange() ? readRange() : [];
    const requested = [...new Set([...explicit, ...saved])].filter((key) => manifestByKey.has(key));
    if (requested.length) startBatch(requested, saved.length ? "恢复上次的检索范围" : "加载链接指定的范围");
  } catch (error) {
    manifestError = error.message;
  } finally {
    manifestLoading = false;
    renderLoadState();
    updateScope();
    if (readerId !== null) refreshReader();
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
  for (const select of $$("select", container)) select.onchange = () => selectRange(container);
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
  if (start && state.q.trim()) pendingRecent = state.q;
  const firstSelection = !scopedCount() && loaded.size === 0 && !sharedKeys;
  if (unknownFilter) {
    state.venue = entry.venue;
    state.year = String(entry.year);
    syncFilterControls();
  }
  if (browse || loadedEntry) {
    state.venue = entry.venue;
    state.year = String(entry.year);
    state.page = 1;
    syncFilterControls();
  } else if (start || firstSelection) {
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
function rangePrompt(event) {
  const dialog = $("#scope-dialog");
  const missing = unavailableScopeKeys();
  const filterKey = unavailableRangeFilter()?.key;
  const suggested = missing.map(suggestedEdition).find(Boolean) || (filterKey ? suggestedEdition(filterKey) : null);
  if (suggested) {
    $("#load-venue").value = suggested.venue;
    selectRange($(".range-fields", dialog), suggested.year);
  } else if (manifest && state.venue) {
    $("#load-venue").value = manifestVenues.includes(state.venue) ? state.venue : manifestVenues[0];
    selectRange($(".range-fields", dialog), state.year);
  }
  renderScopeIntent();
  openDialog(dialog, event?.currentTarget || document.activeElement);
  renderLoadState();
}
function continueWithAvailableRange(suggested) {
  const missingFilter = unavailableRangeFilter();
  const availableKeys = sharedKeys ? [...sharedKeys].filter((key) => manifestByKey.has(key)) : [];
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
  if (missing.length || invalidFilter) {
    intent.hidden = false;
    intent.replaceChildren();
    const labels = [...new Set([...missing.map(rangeKeyLabel), invalidFilter?.label].filter(Boolean))];
    const firstKey = missing[0] || invalidFilter?.key;
    const suggested = firstKey ? suggestedEdition(firstKey) : null;
    const validLabels = sharedKeys ? [...sharedKeys].filter((key) => manifestByKey.has(key)).map(rangeKeyLabel) : [];
    intent.append(document.createTextNode(`${labels.join("、")} 未收录于当前目录。`));
    const label = suggested && !validLabels.length ? `改用 ${shardLabel(suggested)}`
      : validLabels.length ? `移除未收录项，继续使用 ${validLabels.join("、")}` : "选择可用会议年份";
    const button = makeButton(label, () => {
      if (suggested || validLabels.length) continueWithAvailableRange(validLabels.length ? null : suggested);
      else $("#load-venue").focus();
    }, "text-btn");
    intent.append(" ", button);
    return;
  }
  intent.hidden = view !== "search" || !!scopedCount() || !state.q;
  intent.textContent = `选择要检索的会议和年份。加载后会搜索“${state.q}”。`;
}
for (const button of $$("[data-open-scope]")) button.onclick = rangePrompt;
$("#manifest-retry").onclick = loadManifest;

function startBatch(requested, label) {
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
    const key = batch.keys[batch.completed];
    const entry = manifestByKey.get(key);
    batch.current = entry;
    failedLoads.delete(key);
    renderLoadState();
    try {
      stats = await corpus("load", entry);
      loaded.add(key);
      await refreshReadingListForShard(key);
      persistRange();
      updateScope();
      if (pendingRecent && pendingRecent === state.q && scopedCount()) {
        pendingRecent = "";
        addRecent();
      }
      if (readerId !== null && shardForId(readerId)?.key === key) refreshReader();
    } catch (error) {
      failedLoads.set(key, error.message);
      batch.failed++;
      if (readerId !== null) refreshReader();
    }
    batch.completed++;
    batch.current = null;
    // Refresh incrementally while a batch is active, keeping existing rows
    // usable. A delayed refresh reads the newest query and filters.
    if (stats.total && !lastPage.papers.length) requestSearch({ reset: false });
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
    if ($("#scope-dialog").open && !finished.failed && finished.label === "加载所选范围" && view === "search") $("#scope-dialog").close();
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

let recoveryReloadRevision = "";
async function retryFailedLoads() {
  const missingShard = [...failedLoads.values()].some((message) => /HTTP 404/.test(message));
  if (!missingShard) {
    startBatch([...failedLoads.keys()], "重试失败项");
    return;
  }
  if ($("#export-dialog").open && $("#export-download").disabled) {
    announce("请先取消当前导出，再更新论文目录。", "error");
    return;
  }
  const button = $("#retry-load-btn");
  button.disabled = true;
  try {
    const response = await fetch("assets/manifest.json", { cache: "no-cache" });
    if (!response.ok) throw new Error(`读取失败（HTTP ${response.status}）`);
    const data = await response.json();
    const entries = validateManifest(data);
    if (data.revision && data.revision !== manifest?.revision) {
      let previous = "";
      try { previous = sessionStorage.getItem("acp-data-recovery-revision") || ""; }
      catch { throw new Error("无法保存恢复状态，请检查浏览器存储后重试。"); }
      if (previous === data.revision || recoveryReloadRevision === data.revision) {
        throw new Error("当前数据版本的分片仍不可读取。请检查网络后重试。");
      }
      try { sessionStorage.setItem("acp-data-recovery-revision", data.revision); }
      catch { throw new Error("无法保存恢复状态，请检查浏览器存储后重试。"); }
      recoveryReloadRevision = data.revision;
      let target = new Set(searchScopeKeys());
      if (!target.size) target = new Set([...loaded, ...failedLoads.keys()]);
      history.replaceState(history.state, "", stateUrl(view, target, location.hash));
      announce("发现新版论文目录，正在重新加载并恢复当前范围。");
      location.reload();
      return;
    }
    if (!entries.length) throw new Error("当前论文目录没有可用会议年份。");
    startBatch([...failedLoads.keys()], "重试失败项");
  } catch (error) {
    announce(`无法恢复论文数据：${error.message}`, "error");
    button.disabled = false;
  }
}

function renderLoadState() {
  const available = !!manifest;
  for (const container of $$(".range-fields")) {
    for (const select of $$("select", container)) select.disabled = !available || !!batch;
    selectRange(container);
  }
  const status = $("#load-status");
  if (batch) {
    const active = batch.current ? `正在加载 ${shardLabel(batch.current)}。` : "";
    status.textContent = batch.paused
      ? `${active ? "当前下载结束后暂停。" : "已暂停。"} 已完成 ${batch.completed} / ${batch.keys.length} 个分片。`
      : `${batch.label}。${active} 已完成 ${batch.completed} / ${batch.keys.length} 个分片。`;
  } else if (manifestLoading) status.textContent = "正在读取论文目录…";
  else status.textContent = loadMessage || (available ? "请选择一个会议年份开始。" : "无法读取论文目录。");
  const progress = $("#load-progress");
  progress.hidden = !batch;
  if (batch) {
    progress.max = batch.keys.length;
    progress.value = batch.completed;
  }
  $("#pause-btn").hidden = !batch;
  $("#pause-btn").textContent = batch?.paused ? "继续加载" : "暂停";
  $("#load-all-btn").disabled = !available || !!batch || loaded.size === manifestEntries.length;
  $("#load-all-btn").textContent = available ? `加载全库（${manifestEntries.length} 个分片）` : "加载全库";
  $("#manifest-retry").hidden = !manifestError;
  $("#retry-load-btn").hidden = failedLoads.size === 0;
  $("#retry-load-btn").textContent = [...failedLoads.values()].some((message) => /HTTP 404/.test(message))
    ? "更新目录并恢复" : "重试失败项";
  $("#retry-load-btn").disabled = !!batch;
  const error = $("#load-error");
  const messages = [...failedLoads].slice(0, 3).map(([key, message]) => `${shardLabel(manifestByKey.get(key))}：${message}`);
  if (failedLoads.size > 3) messages.push(`另有 ${failedLoads.size - 3} 项失败`);
  error.textContent = manifestError ? `论文目录读取失败：${manifestError}。请重试。` : messages.join(" · ");
  error.hidden = !error.textContent;
  const browseStatus = $("#browse-status");
  browseStatus.hidden = available;
  browseStatus.replaceChildren(document.createTextNode(manifestError ? "无法读取论文目录。 " : "正在读取论文目录…"));
  if (manifestError) browseStatus.append(makeButton("重试", loadManifest));
  const startDescription = $("#start-description");
  startDescription.textContent = batch
    ? status.textContent
    : manifestError ? "无法读取论文目录。请在管理数据中重试。"
      : state.q ? `加载后将检索“${state.q}”。` : "选择一个会议年份，加载其中的论文。";
  $("#start-load").setAttribute("aria-busy", String(!!batch));
  $("#scope-data-details").textContent = available
    ? `目录更新于 ${manifest.updated || "未知日期"}。全库 ${fmt(manifest.totals.papers)} 篇，分为 ${manifestEntries.length} 个会议年份；当前已加载 ${loaded.size} 届。`
    : "目录就绪后可查看各会议年份的数据。";
  if ($("#scope-dialog").open) renderScopeIntent();
  if ($("#scope-dialog").open) renderLoadedEntries();
}
function renderLoadedEntries() {
  const markup = manifestEntries.map((entry) => {
    const status = loaded.has(entry.key) ? "已加载" : failedLoads.has(entry.key) ? "加载失败" : batch?.current?.key === entry.key ? "正在加载" : "待加载";
    const count = stats.counts[entry.key] ?? entry.count;
    const coverageLabels = { abstract: "摘要", topic: "方向", presentation: "报告形式", pdf_url: "PDF", doi: "DOI", openreview_id: "OpenReview" };
    const coverage = Object.entries(coverageLabels).filter(([field]) => Number.isSafeInteger(entry.coverage[field]))
      .map(([field, label]) => `${label} ${fmt(entry.coverage[field])}/${fmt(entry.count)}`).join(" · ");
    const sources = entry.sources.map((source) => safeHref(source)).filter(Boolean);
    const programmeOnly = entry.sources.some((source) => /\/static\/virtual\/data\//.test(source)) &&
      !entry.sources.some((source) => /proceedings|aclanthology|dl\.acm\.org|doi\.org|proceedings\.mlr/i.test(source));
    const sourceNote = programmeOnly ? "当前来源为会议录用日程，目录未列正式论文集来源。" : "数据来源";
    return `<li><details class="edition-detail"><summary><span>${esc(shardLabel(entry))}</span><span>${status} · ${fmt(count)} 篇</span></summary><div class="edition-provenance"><p>来源数据采集于 ${esc(entry.retrieved || "未知日期")} · ${coverage || `${fmt(count)} 篇`}</p><p>${sourceNote}</p>${sources.length ? `<ul>${sources.map((source) => {
      const parsed = new URL(source);
      return `<li><a href="${esc(source)}" target="_blank" rel="noopener noreferrer">${esc(parsed.hostname + parsed.pathname)}</a></li>`;
    }).join("")}</ul>` : "<p>来源 URL 未记录。</p>"}</div></details></li>`;
  }).join("");
  const list = $("#loaded-entries");
  const missing = [...new Set([...unavailableScopeKeys(), unavailableRangeFilter()?.key].filter(Boolean))];
  const missingMarkup = missing.map((key) => `<li class="missing-edition"><span>${esc(rangeKeyLabel(key))}</span><span>此目录未收录</span></li>`).join("");
  const combined = missingMarkup + markup;
  if (list.innerHTML !== combined) list.innerHTML = combined;
}
function updateScope() {
  const total = scopedCount();
  const rangeUnavailable = !!manifest && (unavailableScopeKeys().length > 0 || !!unavailableRangeFilter());
  const focusStart = total > 0 && $("#start-panel").contains(document.activeElement);
  $("#scope").textContent = !manifest || !loaded.size ? "尚未加载论文" : loaded.size === manifestEntries.length
    ? `全库 ${manifestEntries.length} 届` : `已载入 ${loaded.size}/${manifestEntries.length} 届`;
  $("#rail-scope-note").textContent = manifest ? `全库 ${fmt(manifest.totals.papers)} 篇 · ${loaded.size}/${manifestEntries.length} 个会议年份` : "按会议和年份加载";
  const names = sharedKeys ? [...sharedKeys].map(rangeKeyLabel) : [];
  const rangeName = sharedKeys ? names.length <= 2 ? names.join("、") : `${names.length} 个会议年份` : "全部已加载";
  const rangeLong = `当前检索范围 · ${rangeName} · ${fmt(total)} 篇`;
  $("#result-scope").textContent = narrow.matches ? `范围 · ${rangeName} · ${fmt(total)} 篇` : rangeLong;
  $("#result-scope").parentElement.setAttribute("aria-label", rangeLong);
  if (batch && successfulSearch && lastPage.total) {
    const pendingKeys = new Set(sharedKeys || [...loaded, ...batch.keys]);
    const sameView = JSON.stringify([successfulSearch.filters, successfulSearch.page, successfulSearch.per]) ===
      JSON.stringify([queryState(), lastPage.page, state.per]);
    const expands = successfulSearch.keys.length < pendingKeys.size && successfulSearch.keys.every((key) => pendingKeys.has(key));
    if (sameView && expands) {
      staleSearch = { filters: successfulSearch.filters, keys: successfulSearch.keys, scopeKeys: successfulSearch.scopeKeys, page: successfulSearch.page, per: successfulSearch.per };
      const pendingCount = [...pendingKeys].filter((key) => !loaded.has(key)).length;
      $("#result-stale").textContent = `当前显示 ${staleSearch.keys.map((key) => shardLabel(manifestByKey.get(key))).join("、")} 的 ${fmt(lastPage.total)} 篇结果；正在加载其余 ${pendingCount} 届。`;
      $("#result-stale").hidden = false;
      $("#export-results-btn").disabled = true;
      $$("#pager-top button, #pager-bottom button").forEach((button) => { button.disabled = true; });
    }
  }
  $("#search-all-loaded").hidden = !sharedKeys;
  $("#welcome").classList.toggle("compact", total > 0);
  $("#start-panel").hidden = total > 0 || rangeUnavailable;
  $("#topics").hidden = total > 0 || rangeUnavailable;
  $("#query-workspace").hidden = total === 0 && !rangeUnavailable;
  if (focusStart) $("#search-title").focus({ preventScroll: true });
  $("#browse-content").hidden = !manifest;
  updateFiltersVisibility();
  for (const cell of $$(".matrix-cell[data-key]")) {
    const isLoaded = loaded.has(cell.dataset.key);
    cell.classList.toggle("is-loaded", isLoaded);
    cell.setAttribute("aria-label", cell.dataset.label + (isLoaded ? "，已加载" : "，加载并查看"));
  }
  syncFacetGroups();
}
function renderBrowse() {
  const matrix = new Map(manifestEntries.map((entry) => [`${entry.venue}/${entry.year}`, entry]));
  const max = manifestEntries.reduce((highest, entry) => Math.max(highest, entry.count), 1);
  $("#matrix").innerHTML = `<table class="matrix-table"><thead><tr><th scope="col">会议</th>${manifestYears.map((year) => `<th scope="col">${year}</th>`).join("")}<th scope="col">总计</th></tr></thead><tbody>${manifestVenues.map((venue) => {
    let total = 0;
    const cells = manifestYears.map((year) => {
      const entry = matrix.get(`${venue}/${year}`);
      if (!entry) return '<td><span aria-label="该届无收录">—</span></td>';
      total += entry.count;
      const label = `${shardLabel(entry)}，${fmt(entry.count)} 篇`;
      const band = Math.min(4, Math.max(1, Math.ceil(entry.count / max * 4)));
      return `<td><button class="matrix-cell heat-${band}" type="button" data-key="${entry.key}" data-label="${esc(label)}" aria-label="${esc(label)}，加载并查看">${fmt(entry.count)}${icon("check", true)}</button></td>`;
    }).join("");
    return `<tr><th scope="row">${esc(venue)}</th>${cells}<td class="matrix-total">${fmt(total)}</td></tr>`;
  }).join("")}</tbody></table>`;
  const groups = [[manifestVenues, "venue", "#venue-bars"], [manifestYears, "year", "#year-bars"]];
  for (const [labels, field, output] of groups) {
    const values = labels.map((label) => [label, manifestEntries.reduce((sum, entry) => sum + (entry[field] === label ? entry.count : 0), 0)]);
    const highest = Math.max(...values.map(([, count]) => count), 1);
    $(output).innerHTML = values.map(([label, count]) => `<div class="bar-row"><span>${esc(label)}</span><span class="bar-track" aria-hidden="true"><span style="--value:${count / highest * 100}%"></span></span><span>${fmt(count)}</span></div>`).join("");
  }
  const abstractCount = manifest.totals.coverage?.abstract;
  $("#browse-coverage").textContent = Number.isSafeInteger(abstractCount)
    ? `${fmt(abstractCount)} / ${fmt(manifest.totals.papers)} 篇含摘要 · ${fmt(manifest.totals.papers - abstractCount)} 篇未提供摘要。目录更新于 ${manifest.updated || "未知日期"}。`
    : "";
}
$("#matrix").onclick = (event) => {
  const key = event.target.closest("button[data-key]")?.dataset.key;
  if (key) activateRange(manifestByKey.get(key), false, true);
};


document.querySelector("#filters-slot").append($("#filters-template").content.cloneNode(true));
const facetSection = $("#filters");
const facetSets = Object.fromEntries(filterKeys.filter((key) => key !== "author").map((key) => [key, new Map()]));
function makeButton(text, callback, className = "btn") {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.textContent = text;
  button.onclick = callback;
  return button;
}
for (const key of Object.keys(facetSets)) {
  const details = document.createElement("details");
  details.className = "facet-group";
  details.open = key === "venue" || key === "year";
  details.innerHTML = `<summary>${filters[key]}${icon("down", true)}</summary><div class="facet-list" id="facet-${key}"></div>`;
  $("#facet-groups").append(details);
}
let staged = null, sidebarCollapsed = false, drawerVersion = 0, drawerTimer;
const emptyFilters = () => Object.fromEntries([...filterKeys.map((key) => [key, ""]), ["any", false]]);
const takeFilters = () => Object.fromEntries([...filterKeys, "any"].map((key) => [key, state[key]]));
const effectiveFilters = () => staged || state;
function facetEntries(key) {
  if (!sharedKeys) return stats.facets[key] || [];
  const counts = new Map();
  for (const shard of sharedKeys) {
    for (const [value, count] of stats.byShard?.[shard]?.[key] || []) counts.set(value, (counts.get(value) || 0) + count);
  }
  return [...counts];
}
function syncFacetGroups() {
  for (const [key, prior] of Object.entries(facetSets)) {
    const box = $(`#facet-${key}`);
    const selected = effectiveFilters()[key];
    const counts = new Map(facetEntries(key));
    if (selected && !counts.has(selected)) counts.set(selected, 0);
    const ordered = [...counts].sort(([a, countA], [b, countB]) => key === "year" ? Number(b) - Number(a) : countB - countA || a.localeCompare(b));
    const showingAll = box.dataset.all === "true";
    const limit = key === "venue" ? 7 : 8;
    const visible = showingAll ? ordered : ordered.slice(0, limit);
    if (selected && !visible.some(([value]) => value === selected)) visible.push([selected, counts.get(selected)]);
    const signature = JSON.stringify([visible, ordered.length > limit, showingAll]);
    if (box.dataset.signature !== signature) {
      const focusLabel = document.activeElement?.dataset.facetValue;
      const hadFocus = box.contains(document.activeElement);
      box.dataset.signature = signature;
      prior.clear();
      const fragment = document.createDocumentFragment();
      if (!visible.length) {
        const message = document.createElement("p");
        message.className = "facet-note";
        message.textContent = scopedCount() ? "当前范围无可用项" : "加载论文后可筛选";
        fragment.append(message);
      }
      for (const [value, count] of visible) {
        const button = makeButton("", () => updateFilter(key, effectiveFilters()[key] === value ? "" : value), "facet-opt");
        button.dataset.facetValue = value;
        button.innerHTML = `<span>${esc(value)}</span><span class="facet-count">${fmt(count)}</span>`;
        prior.set(value, button);
        fragment.append(button);
      }
      if (ordered.length > limit) {
        const more = makeButton(showingAll ? "收起" : `查看全部 ${ordered.length} 项`, () => {
          box.dataset.all = String(!showingAll);
          syncFacetGroups();
          box.querySelector(".facet-more")?.focus({ preventScroll: true });
        }, "text-btn facet-more");
        more.setAttribute("aria-expanded", String(showingAll));
        fragment.append(more);
      }
      box.replaceChildren(fragment);
      if (hadFocus) (prior.get(focusLabel) || $(".facet-more", box) || box.previousElementSibling).focus({ preventScroll: true });
    }
    for (const [value, button] of prior) button.setAttribute("aria-pressed", String(selected === value));
  }
}
function updateFiltersVisibility() {
  const visible = view === "search" && scopedCount() > 0;
  $("#filters-slot").hidden = !visible || narrow.matches || sidebarCollapsed;
  $("#filter-btn").setAttribute("aria-expanded", String(narrow.matches ? $("#filter-dialog").open : !sidebarCollapsed));
  document.documentElement.classList.toggle("rail-collapsed", !narrow.matches && sidebarCollapsed);
  const switcher = $("#rail-toggle");
  const label = sidebarCollapsed ? "展开侧栏" : "收起侧栏";
  switcher.setAttribute("aria-expanded", String(!sidebarCollapsed));
  switcher.setAttribute("aria-label", label);
  switcher.title = label;
}
function toggleRail() {
  sidebarCollapsed = !sidebarCollapsed;
  updateFiltersVisibility();
}
$("#rail-toggle").onclick = toggleRail;
function syncFilterControls() {
  const current = effectiveFilters();
  if (document.activeElement !== $("#f-author")) $("#f-author").value = current.author;
  $("#f-any").checked = current.any;
  $("#f-sort").value = state.sort;
  $("#f-per").value = state.per;
  syncFacetGroups();
}
function updateFilter(key, value) {
  effectiveFilters()[key] = value;
  syncFilterControls();
  if (staged) scheduleDrawerCount();
  else requestSearch({ url: "push" });
}
function clearFilters() {
  Object.assign(effectiveFilters(), emptyFilters());
  $("#f-author").value = "";
  syncFilterControls();
  if (staged) scheduleDrawerCount();
  else requestSearch({ url: "push" });
}
$("#f-author").addEventListener("change", (event) => updateFilter("author", event.target.value.trim()));
$("#f-author").addEventListener("input", (event) => {
  if (!staged || event.isComposing) return;
  staged.author = event.target.value.trim();
  scheduleDrawerCount();
});
$("#f-author").addEventListener("compositionend", (event) => {
  if (staged) updateFilter("author", event.target.value.trim());
});
$("#f-any").onchange = (event) => updateFilter("any", event.target.checked);
$("#clear-filters-btn").onclick = clearFilters;
$("#drawer-clear").onclick = clearFilters;

function placeFilters() {
  if (!narrow.matches && $("#filter-dialog").open) $("#filter-dialog").close();
  $(narrow.matches ? "#drawer-slot" : "#filters-slot").append(facetSection);
  updateFiltersVisibility();
}
function scheduleDrawerCount() {
  clearTimeout(drawerTimer);
  const version = ++drawerVersion;
  $("#drawer-apply").textContent = "查看结果";
  drawerTimer = setTimeout(async () => {
    try {
      const count = await corpus("count", { filters: { ...queryState(), ...staged }, keys: searchKeys() });
      if (version === drawerVersion && staged) $("#drawer-apply").textContent = `查看 ${fmt(count)} 篇结果`;
    } catch { /* Applying filters remains available if the count fails. */ }
  }, 180);
}
$("#filter-btn").onclick = (event) => {
  if (!narrow.matches) {
    toggleRail();
    return;
  }
  staged = takeFilters();
  syncFilterControls();
  openDialog($("#filter-dialog"), event.currentTarget);
  updateFiltersVisibility();
  scheduleDrawerCount();
};
$("#drawer-apply").onclick = () => {
  if (!staged) return;
  staged.author = $("#f-author").value.trim();
  Object.assign(state, staged);
  $("#filter-dialog").close();
  requestSearch({ url: "push" });
};
$("#filter-dialog").addEventListener("close", () => {
  if ($("#filter-dialog").open) return;
  staged = null;
  clearTimeout(drawerTimer);
  drawerVersion++;
  syncFilterControls();
  updateFiltersVisibility();
});
narrow.addEventListener("change", placeFilters);
placeFilters();
function placePerPageControl() {
  const field = $("#per-page-field");
  const menu = $("#results-menu .popover");
  if (narrow.matches) menu.prepend(field);
  else $(".result-controls").insertBefore(field, $("#results-menu"));
}
function placeRangeAction() {
  const action = $("#search-all-loaded");
  const menu = $("#results-menu .popover");
  if (narrow.matches) menu.append(action);
  else $(".result-summary").insertBefore(action, $("#retry-search"));
}
narrow.addEventListener("change", placePerPageControl);
narrow.addEventListener("change", placeRangeAction);
narrow.addEventListener("change", updateScope);
placePerPageControl();
placeRangeAction();
if (window.visualViewport) {
  const updateViewport = () => document.documentElement.style.setProperty("--viewport-height", `${visualViewport.height}px`);
  window.visualViewport.addEventListener("resize", updateViewport);
  updateViewport();
}

function queryState() {
  return { q: state.q, ...takeFilters(), sort: state.sort };
}
function initialState() {
  const params = new URLSearchParams(location.search);
  state.q = params.get("q") || "";
  pendingRecent = "";
  for (const key of filterKeys) state[key] = params.get(key) || "";
  state.any = params.get("any") === "1";
  state.sort = sortOptions.includes(params.get("sort")) ? params.get("sort") : "relevance";
  state.page = Math.max(1, Number.parseInt(params.get("page"), 10) || 1);
  state.per = params.get("per") === "50" ? 50 : 20;
  sharedKeys = params.has("scope") ? new Set((params.get("scope") || "").split(",").filter((key) => /^[a-z0-9]+\/\d{4}$/.test(key))) : null;
  if (!sharedKeys?.size) sharedKeys = null;
  selectQuery(state.q);
  setView(Object.hasOwn(views, params.get("view")) ? params.get("view") : "search");
  syncFilterControls();
}
function urlRange() {
  if (sharedKeys) return [...sharedKeys];
  if (!state.venue) return [];
  return manifestEntries.filter((entry) => entry.venue === state.venue && (!state.year || +state.year === entry.year)).map((entry) => entry.key);
}
function stateUrl(nextView = view, scope = sharedKeys, hash = location.hash) {
  const params = new URLSearchParams();
  if (state.q) params.set("q", state.q);
  for (const key of filterKeys) if (state[key]) params.set(key, state[key]);
  if (state.any) params.set("any", "1");
  if (state.sort !== "relevance") params.set("sort", state.sort);
  if (state.page > 1) params.set("page", state.page);
  if (state.per !== 20) params.set("per", state.per);
  if (nextView !== "search") params.set("view", nextView);
  if (scope?.size) params.set("scope", [...scope].join(","));
  const search = params.toString();
  return location.pathname + (search ? "?" + search : "") + hash;
}
function syncViewLinks() {
  for (const link of $$("[data-view]")) link.href = stateUrl(link.dataset.view, sharedKeys, "");
}
function syncDocumentTitle() {
  const appName = "AI Conference Papers";
  if (readerId !== null) {
    const paper = readerSeed || readingList.get(readerId) || lastPage.papers.find((item) => item.id === readerId);
    document.title = `${paper?.title || "打开论文"} · ${appName}`;
  } else {
    const label = view === "browse" ? "会议浏览" : view === "list" ? "阅读清单" : "论文检索";
    document.title = `${label} · ${appName}`;
  }
}
function syncUrl(mode) {
  const url = stateUrl();
  syncViewLinks();
  if (url === location.pathname + location.search + location.hash) return;
  history[mode === "push" ? "pushState" : "replaceState"](mode === "push" ? null : history.state, "", url);
}
function setView(next, { push = false, focus = false } = {}) {
  const changed = view !== next;
  view = next;
  for (const [name, element] of Object.entries(views)) element.hidden = name !== next;
  for (const link of $$("[data-view]")) {
    if (link.closest("nav") && link.dataset.view === next) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  syncViewLinks();
  if (push) {
    previewEntry = false;
    syncUrl("push");
  }
  updateFiltersVisibility();
  if (next === "list") renderReadingList();
  if (next === "search") enableLocalScroll($("#results"));
  syncDocumentTitle();
  if (focus && changed) {
    $(`#${next}-title`)?.focus({ preventScroll: true });
    window.scrollTo({ top: 0, behavior: "instant" });
  }
}
for (const link of $$("[data-view]")) link.addEventListener("click", (event) => {
  if (!plainClick(event)) return;
  event.preventDefault();
  clearTimeout(queryTimer);
  setView(link.dataset.view, { push: true, focus: true });
  if (view === "search") requestSearch({ reset: false });
});
function plainClick(event) { return event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey; }
let pendingReaderClose = null;
window.addEventListener("popstate", () => {
  if (pendingReaderClose !== null) {
    const changed = stateUrl(view, sharedKeys, "") !== pendingReaderClose;
    pendingReaderClose = null;
    if (changed) {
      history.replaceState(null, "", stateUrl(view, sharedKeys, ""));
      return;
    }
  }
  clearTimeout(queryTimer);
  previewEntry = false;
  initialState();
  closeHistory();
  updateScope();
  startBatch(urlRange(), "加载链接指定的范围");
  requestSearch({ reset: false });
  syncReaderFromHash();
});
window.addEventListener("hashchange", syncReaderFromHash);

let searchVersion = 0, keyboardIndex = -1;
let lastPage = { page: 1, total: 0, papers: [], q: "" };
let successfulSearch = null;
let lastRendered = "";
let pendingPage, requestingPage = false;
function queueSearch(capture) {
  return new Promise((resolve, reject) => {
    pendingPage?.resolve(null);
    pendingPage = { capture, resolve, reject };
    runLatestSearch();
  });
}
async function runLatestSearch() {
  if (requestingPage) return;
  requestingPage = true;
  while (pendingPage) {
    const { capture, resolve, reject } = pendingPage;
    pendingPage = null;
    try { resolve(await corpus("search", capture)); }
    catch (error) { reject(error); }
  }
  requestingPage = false;
}
function renderFilterTokens() {
  const root = $("#active-chips");
  const conditions = [["q", state.q, "关键词"], ...filterKeys.map((key) => [key, state[key], filters[key]]), ["any", state.any ? "任一词" : "", "匹配"]];
  const active = conditions.filter(([, value]) => value);
  $("#filter-count").textContent = active.filter(([key]) => key !== "q").length;
  $("#filter-count").hidden = !Number($("#filter-count").textContent);
  root.hidden = !active.length;
  root.innerHTML = active.map(([key, value, label]) => `<button class="filter-token" type="button" data-remove-filter="${key}" aria-label="移除${label}：${esc(value)}"><span>${label} · ${esc(value)}</span>${icon("close", true)}</button>`).join("");
}
$("#active-chips").onclick = (event) => {
  const button = event.target.closest("[data-remove-filter]");
  if (!button) return;
  const key = button.dataset.removeFilter;
  if (key === "q") {
    selectQuery("");
    submitQuery("");
  } else {
    updateFilter(key, key === "any" ? false : "");
  }
  $("#active-chips").querySelector("button")?.focus({ preventScroll: true });
  if ($("#active-chips").hidden) queryField.focus({ preventScroll: true });
};
function clearSearchSnapshot(message) {
  successfulSearch = null;
  failedSearchCapture = null;
  staleSearch = null;
  lastPage = { page: 1, total: 0, papers: [], q: state.q };
  lastRendered = "";
  $("#results").replaceChildren();
  $("#results").removeAttribute("aria-busy");
  $("#result-count").textContent = message;
  $("#result-pending").hidden = true;
  $("#result-stale").hidden = true;
  $("#retry-search").hidden = true;
  $("#search-skeleton").hidden = true;
  $("#pager-top").hidden = $("#pager-bottom").hidden = true;
  $("#export-results-btn").disabled = true;
}
async function requestSearch({ reset = true, url = null, preserveFocus = true } = {}) {
  const version = ++searchVersion;
  const previousResult = document.activeElement?.closest("#results .card");
  if (reset) state.page = 1;
  if (url === "push") previewEntry = false;
  if (url) syncUrl(url);
  renderFilterTokens();
  if (queryHasNoSearchTerms(state.q)) {
    clearSearchSnapshot("请输入可检索的文字或数字。");
    return;
  }
  const invalidFilter = manifest ? unavailableRangeFilter() : null;
  if (invalidFilter) {
    clearSearchSnapshot(`${invalidFilter.label} 未收录于当前目录。请在检索范围中选择可用会议年份。`);
    return;
  }
  if (!scopedCount()) {
    renderLoadState();
    successfulSearch = null;
    lastPage = { page: 1, total: 0, papers: [], q: state.q };
    lastRendered = "";
    staleSearch = null;
    $("#result-stale").hidden = true;
    $("#results").replaceChildren();
    $("#results").removeAttribute("aria-busy");
    $("#result-pending").hidden = true;
    $("#export-results-btn").disabled = true;
    $("#search-skeleton").hidden = true;
    const missing = unavailableScopeKeys();
    if (missing.length) {
      $("#result-count").textContent = `${missing.map(rangeKeyLabel).join("、")} 未收录于当前目录。请在检索范围中选择可用会议年份。`;
    }
    return;
  }
  const scopeKeys = searchScopeKeys();
  const capture = { filters: queryState(), keys: scopeKeys.filter((key) => loaded.has(key)), scopeKeys, page: state.page, per: state.per };
  const changed = !successfulSearch || JSON.stringify([capture.filters, capture.keys, capture.scopeKeys, capture.page, capture.per]) !== JSON.stringify([successfulSearch.filters, successfulSearch.keys, successfulSearch.scopeKeys, successfulSearch.page, successfulSearch.per]);
  if (changed) {
    const prior = staleSearch || successfulSearch;
    const sameView = prior && JSON.stringify([capture.filters, capture.page, capture.per]) === JSON.stringify([prior.filters, prior.page, prior.per]);
    const expandedRange = sameView && prior.keys.length < capture.keys.length && prior.keys.every((key) => capture.keys.includes(key));
    if (expandedRange) staleSearch = { filters: prior.filters, keys: prior.keys, scopeKeys: prior.scopeKeys, page: prior.page, per: prior.per };
    else staleSearch = null;
    successfulSearch = null;
    if (staleSearch) {
      $("#result-count").textContent = "正在扩大检索范围…";
      $("#result-stale").textContent = `仍显示 ${staleSearch.keys.map((key) => shardLabel(manifestByKey.get(key))).join("、")} 的 ${fmt(lastPage.total)} 篇结果；其余届次正在加载。`;
      $("#result-stale").hidden = false;
      $$("#pager-top button, #pager-bottom button").forEach((button) => { button.disabled = true; });
    } else {
      lastPage = { page: 1, total: 0, papers: [], q: capture.filters.q };
      lastRendered = "";
      $("#results").replaceChildren();
      $("#pager-top").hidden = $("#pager-bottom").hidden = true;
      $("#result-count").textContent = "正在检索…";
      $("#result-stale").hidden = true;
    }
  }
  $("#retry-search").hidden = true;
  $("#results").setAttribute("aria-busy", "true");
  $("#export-results-btn").disabled = true;
  const waiting = setTimeout(() => {
    if (version !== searchVersion) return;
    $("#result-pending").hidden = false;
    $("#search-skeleton").hidden = !!lastPage.papers.length || !!$("#results").childElementCount;
  }, 220);
  try {
    const result = await queueSearch(capture);
    if (!result || version !== searchVersion) return;
    if (!batch && result.page !== state.page) {
      state.page = result.page;
      syncUrl("replace");
    }
    lastPage = { ...result, q: capture.filters.q };
    successfulSearch = { ...capture, page: result.page };
    failedSearchCapture = null;
    staleSearch = null;
    $("#result-stale").hidden = true;
    $("#result-count").textContent = "";
    updateScope();
    renderResults(capture.per);
    if (preserveFocus && previousResult && !previousResult.isConnected &&
        (document.activeElement === document.body || document.activeElement === $("#main")) && view === "search") {
      const row = $$("#results .card").find((card) => card.dataset.id === previousResult.dataset.id);
      (row?.querySelector("[data-detail]") || $("#search-title")).focus({ preventScroll: true });
    }
  } catch (error) {
    if (version === searchVersion) {
      failedSearchCapture = capture;
      successfulSearch = null;
      if (staleSearch) {
        $("#result-count").textContent = "扩大范围检索失败。";
        $("#result-stale").textContent += " 仍可阅读当前结果。";
      } else {
        lastPage = { page: 1, total: 0, papers: [], q: capture.filters.q };
        lastRendered = "";
        $("#results").replaceChildren();
        $("#pager-top").hidden = $("#pager-bottom").hidden = true;
        $("#result-count").textContent = "检索失败，请重试。";
      }
      $("#retry-search").hidden = false;
      $("#retry-search").textContent = corpusInstanceFailed ? "重新加载并恢复检索" : "重试检索";
      announce("检索失败，请重试。", "error");
    }
  } finally {
    clearTimeout(waiting);
    if (version === searchVersion) {
      $("#results").removeAttribute("aria-busy");
      $("#result-pending").hidden = true;
      $("#search-skeleton").hidden = true;
      $("#export-results-btn").disabled = !successfulSearch || !searchScopeComplete(successfulSearch) || staleSearch !== null || !lastPage.total;
    }
  }
}
let staleSearch = null, failedSearchCapture = null;
$("#retry-search").onclick = () => {
  if (corpusInstanceFailed && failedSearchCapture) {
    const url = stateUrl("search", new Set(failedSearchCapture.keys), "");
    history.replaceState(null, "", url);
    announce("检索进程已退出，正在重新加载并恢复此范围。", "error");
    location.reload();
    return;
  }
  requestSearch({ reset: false });
};
$("#search-all-loaded").onclick = () => {
  closeResultsMenu();
  sharedKeys = null;
  updateScope();
  requestSearch({ url: "push" });
};
function renderResults(per) {
  const { total, page, q, papers } = lastPage;
  $("#result-count").textContent = resultCountText(total, page, per);
  const signature = JSON.stringify([page, per, total, q, papers.map((paper) => paper.id)]);
  renderPager($("#pager-top"), per);
  renderPager($("#pager-bottom"), per);
  if (signature === lastRendered && total) return;
  lastRendered = signature;
  keyboardIndex = -1;
  if (total) {
    $("#results").replaceChildren(...papers.map((paper) => paperCard(paper, q)));
    enableLocalScroll($("#results"));
  }
  else renderEmptyResults();
}
function renderPager(element, per) {
  const page = lastPage.page;
  const pages = Math.ceil(lastPage.total / per);
  element.hidden = pages < 2;
  if (element.hidden) { element.replaceChildren(); return; }
  function switchPage(value) {
    state.page = value;
    previewEntry = false;
    requestSearch({ reset: false, url: "push", preserveFocus: false }).then(() => {
      const pager = narrow.matches ? $("#pager-bottom") : $("#pager-top");
      pager.querySelector("[aria-current=page]")?.focus({ preventScroll: true });
      scrollToView(narrow.matches ? $("#results") : $("#result-toolbar"));
    });
  }
  const prev = makeButton("上一页", () => switchPage(page - 1));
  prev.disabled = page <= 1;
  const next = makeButton("下一页", () => switchPage(page + 1));
  next.disabled = page >= pages;
  const numbers = [...new Set([1, ...(pages <= 5 ? Array.from({ length: pages }, (_, i) => i + 1) : [page - 1, page, page + 1]), pages])].filter((n) => n > 0 && n <= pages).sort((a, b) => a - b);
  const middle = [];
  let last = 0;
  for (const number of numbers) {
    if (number - last > 1) {
      const dots = document.createElement("span");
      dots.className = "pager-ellipsis";
      dots.textContent = "…";
      dots.setAttribute("aria-hidden", "true");
      middle.push(dots);
    }
    const button = makeButton(String(number), () => switchPage(number), "btn page-number");
    button.setAttribute("aria-label", `第 ${number} 页`);
    if (number === page) button.setAttribute("aria-current", "page");
    middle.push(button);
    last = number;
  }
  element.replaceChildren(prev, ...middle, next);
}
function renderEmptyResults() {
  const missing = manifestEntries.filter((entry) => {
    if (loaded.has(entry.key) || (sharedKeys && !sharedKeys.has(entry.key))) return false;
    return (state.venue || state.year) && (!state.venue || entry.venue === state.venue) && (!state.year || entry.year === +state.year);
  });
  const hasFilters = filterKeys.some((key) => state[key]) || state.any;
  $("#results").innerHTML = `<div class="empty-state"><span class="feature-icon">${icon("search")}</span><h2>未找到匹配的论文</h2><p>${lastPage.q ? `“${esc(lastPage.q)}”在已加载范围内没有符合当前条件的结果。` : "已加载范围内没有符合当前条件的结果。"}</p><div class="row"><button class="btn" type="button" data-empty-scope>${missing.length ? `加载符合条件的 ${missing.length} 个会议年份` : "调整检索范围"}</button>${hasFilters ? '<button class="btn" type="button" data-empty-clear>清除筛选</button>' : ''}</div></div>`;
  $("[data-empty-scope]").onclick = () => {
    if (!missing.length) { rangePrompt(); return; }
    startBatch(missing.map((entry) => entry.key), "加载符合筛选的范围");
    rangePrompt();
  };
  if (hasFilters) $("[data-empty-clear]").onclick = clearFilters;
}
$("#f-sort").onchange = (event) => { state.sort = event.target.value; requestSearch({ url: "push" }); };
$("#f-per").onchange = (event) => { state.per = Number(event.target.value); requestSearch({ url: "push" }); };

let queryTimer, composing = false;
const dropdown = $("#search-dropdown");
let historyOrigin;
function selectQuery(query) {
  queryField.value = query;
  $("#search-clear").hidden = !query;
}
function closeHistory(restoreFocus = false) {
  dropdown.hidden = true;
  $("#search-history").setAttribute("aria-expanded", "false");
  if (restoreFocus) historyOrigin?.focus({ preventScroll: true });
}
function cleanSnapshot(source) {
  const clean = { q: typeof source?.q === "string" ? source.q : "" };
  for (const key of filterKeys) clean[key] = typeof source?.[key] === "string" ? source[key] : "";
  clean.any = source?.any === true;
  clean.sort = sortOptions.includes(source?.sort) ? source.sort : "relevance";
  clean.per = source?.per === 50 ? 50 : 20;
  clean.scope = Array.isArray(source?.scope) ? source.scope.filter((key) => typeof key === "string" && /^[a-z0-9]+\/\d{4}$/.test(key)) : [];
  return clean;
}
const recentSearches = () => readArray(keys.recent, (entry) => entry && typeof entry === "object").map(cleanSnapshot);
const savedSearches = () => readArray(keys.saved, (entry) => entry?.state && typeof entry.state === "object").map(({ name, state: saved }) => ({ name, state: cleanSnapshot(saved) }));
function snapshot() {
  return cleanSnapshot({ ...state, scope: sharedKeys ? [...sharedKeys] : [...loaded] });
}
function addRecent() {
  const entry = snapshot();
  const distinct = recentSearches().filter((item) => {
    if (!item.scope.length) return JSON.stringify(item) !== JSON.stringify({ ...entry, scope: [] });
    return JSON.stringify(item) !== JSON.stringify(entry);
  });
  writeArray(keys.recent, [entry, ...distinct].slice(0, 7));
}
function describeSearch(item) {
  const range = item.scope.length ? [...new Set(item.scope.map((key) => {
    const entry = manifestByKey.get(key);
    if (entry) return shardLabel(entry);
    const [slug, year] = key.split("/");
    return `${manifestEntries.find((candidate) => candidate.key.startsWith(slug + "/"))?.venue || slug.toUpperCase()} ${year}`;
  }))] : [];
  const sort = { "year-desc": "最新优先", "year-asc": "最旧优先", title: "标题 A–Z" }[item.sort];
  return [
    item.q ? `“${item.q}”` : "",
    ...filterKeys.map((key) => item[key]),
    item.any ? "任一词" : "",
    range.length ? (range.length <= 3 ? range.join("、") : `${range.length} 个会议年份`) : "全部已载入",
    sort,
    item.per === 50 ? "每页 50 篇" : "",
  ].filter(Boolean).join(" · ");
}
function applySnapshot(item) {
  clearTimeout(queryTimer);
  previewEntry = false;
  pendingRecent = "";
  const { scope, ...options } = cleanSnapshot(item);
  Object.assign(state, options);
  sharedKeys = scope.length ? new Set(scope) : null;
  selectQuery(state.q);
  closeHistory();
  setView("search");
  syncFilterControls();
  updateScope();
  requestSearch({ url: "push" });
  if (sharedKeys || state.venue) startBatch(urlRange(), "恢复搜索范围");
  else if (state.q && !scopedCount()) rangePrompt();
  if (!$("#scope-dialog").open) queryField.focus({ preventScroll: true });
}
function renderHistory(origin = historyOrigin || queryField) {
  historyOrigin = origin;
  const saved = savedSearches(), recent = recentSearches();
  const groups = [[keys.saved, "已保存的搜索", saved], [keys.recent, "最近搜索", recent]];
  dropdown.replaceChildren();
  for (const [key, heading, items] of groups) {
    const group = document.createElement("section");
    const title = document.createElement("h2");
    title.textContent = heading;
    group.append(title);
    if (!items.length) {
      const empty = document.createElement("p");
      empty.textContent = "暂无记录";
      group.append(empty);
    }
    for (const [index, item] of items.entries()) {
      const condition = item.state || item;
      const label = describeSearch(condition);
      const row = document.createElement("div");
      row.className = "history-row";
      const restore = makeButton(label, () => applySnapshot(condition), "history-item");
      restore.title = label;
      const remove = makeButton("", () => {
        items.splice(index, 1);
        writeArray(key, items);
        renderHistory(origin);
        ($$(".history-item", dropdown)[index] || $(".history-item", dropdown) || $("#search-history")).focus();
      }, "icon-btn");
      remove.innerHTML = icon("close", true);
      remove.setAttribute("aria-label", `删除${heading} ${label}`);
      row.append(restore, remove);
      group.append(row);
    }
    dropdown.append(group);
  }
  if (recent.length) dropdown.append(makeButton("清除最近搜索", () => {
    writeArray(keys.recent, []);
    renderHistory(origin);
    ($(".history-item", dropdown) || $("#search-history")).focus();
  }, "text-btn history-clear"));
  dropdown.hidden = false;
  $("#search-history").setAttribute("aria-expanded", "true");
}
$("#search-history").onclick = () => {
  if (dropdown.hidden) {
    renderHistory($("#search-history"));
    $(".history-item", dropdown)?.focus();
  } else closeHistory(true);
};
function previewQuery() {
  clearTimeout(queryTimer);
  if (composing) return;
  queryTimer = setTimeout(() => {
    const next = queryField.value;
    if (view !== "search" || next === state.q) return;
    state.q = next;
    if (pendingRecent !== next) pendingRecent = "";
    const url = previewEntry ? "replace" : "push";
    if (!scopedCount() && !batch && !queryHasNoSearchTerms(state.q)) syncUrl(url);
    else requestSearch({ url });
    previewEntry = true;
  }, 250);
}
function submitQuery(value) {
  clearTimeout(queryTimer);
  if (composing) return;
  const url = previewEntry ? "replace" : "push";
  previewEntry = false;
  state.q = value;
  pendingRecent = !scopedCount() && state.q.trim() && !queryHasNoSearchTerms(state.q) ? state.q : "";
  selectQuery(state.q);
  closeHistory();
  setView("search", { focus: view !== "search" });
  requestSearch({ url });
  if (state.q.trim() && !queryHasNoSearchTerms(state.q)) addRecent();
  if (state.q.trim() && !queryHasNoSearchTerms(state.q) && !scopedCount() && !batch) rangePrompt();
}
$("#search-form").onsubmit = (event) => {
  if (composing || event.isComposing) { event.preventDefault(); return; }
  event.preventDefault();
  submitQuery(queryField.value);
};
queryField.addEventListener("compositionstart", () => { composing = true; clearTimeout(queryTimer); closeHistory(); });
queryField.addEventListener("compositionend", () => { composing = false; previewQuery(); });
queryField.addEventListener("input", (event) => {
  $("#search-clear").hidden = !queryField.value;
  closeHistory();
  if (!event.isComposing) previewQuery();
});
queryField.addEventListener("focus", () => {
  if (!queryField.value && (recentSearches().length || savedSearches().length)) renderHistory(queryField);
});
$("#search-clear").onclick = () => { selectQuery(""); submitQuery(""); queryField.focus(); };
$("#topics").onclick = (event) => {
  const button = event.target.closest("[data-q]");
  if (button) submitQuery(button.dataset.q);
};
function historyKeys(event) {
  if (event.isComposing || composing || event.keyCode === 229) return;
  if (event.key === "Escape" && !dropdown.hidden) {
    event.preventDefault();
    event.stopPropagation();
    closeHistory(event.target !== queryField);
  }
  if (!["ArrowDown", "ArrowUp"].includes(event.key)) return;
  if (dropdown.hidden && event.key === "ArrowDown" && event.target === queryField) renderHistory(queryField);
  if (dropdown.hidden) return;
  const items = $$(".history-item", dropdown);
  if (!items.length) return;
  event.preventDefault();
  const rowButton = event.target.closest(".history-row")?.querySelector(".history-item") || event.target;
  const position = items.indexOf(rowButton);
  if (event.key === "ArrowUp" && position <= 0) queryField.focus();
  else items[Math.min(items.length - 1, position + (event.key === "ArrowUp" ? -1 : 1))].focus();
}
$(".top-search-wrap").addEventListener("keydown", historyKeys);
document.addEventListener("focusin", (event) => {
  if (!event.target.closest(".top-search-wrap, #search-history")) closeHistory();
});
document.addEventListener("pointerdown", (event) => {
  if (!event.target.closest(".top-search-wrap, #search-history")) closeHistory();
  for (const menu of $$("details.action-menu[open]")) if (!menu.contains(event.target)) menu.open = false;
});


const paperOptional = ["abstract", "track", "topic", "presentation", "url", "pdf_url", "doi", "openreview_id"];
function validStoredPaper(paper) {
  return paper && typeof paper.id === "string" && typeof paper.title === "string" && typeof paper.venue === "string" &&
    Number.isFinite(Number(paper.year)) && Array.isArray(paper.authors) && paper.authors.every((name) => typeof name === "string") &&
    paperOptional.every((field) => paper[field] == null || typeof paper[field] === "string");
}
let readingList = new Map(readArray(keys.list, validStoredPaper).map((paper) => [paper.id, paper]));
// Keep per-ID intent until another tab confirms it in a storage event.
const pendingReadingListChanges = new Map();
let pendingReadingListClear = false;
const compare = new Map();
const expandedAbstracts = new Set();
let rowNumber = 0;
function saveReadingList() {
  const persisted = writeArray(keys.list, [...readingList.values()]);
  syncPaperActions();
  renderReadingList();
  return persisted;
}
async function refreshReadingListForShard(key) {
  const ids = [...readingList.keys()].filter((id) => shardForId(id)?.key === key);
  if (!ids.length) return;
  const current = await Promise.all(ids.map(async (id) => {
    try { return await corpus("paper", { id }); }
    catch { return null; }
  }));
  const updates = current.filter((paper) => paper && JSON.stringify(readingList.get(paper.id)) !== JSON.stringify(paper));
  if (!updates.length) return;
  const saved = await updateReadingList(() => {
    for (const paper of updates) if (readingList.has(paper.id)) {
      pendingReadingListChanges.set(paper.id, paper);
      readingList.set(paper.id, paper);
    }
  });
  if (!saved) for (const paper of updates) {
    if (pendingReadingListChanges.get(paper.id) === paper) pendingReadingListChanges.delete(paper.id);
  }
}
function applyPendingReadingListChanges() {
  if (pendingReadingListClear) readingList.clear();
  for (const [id, paper] of pendingReadingListChanges) {
    if (paper === null) readingList.delete(id);
    else readingList.set(id, paper);
  }
}
async function updateReadingList(change) {
  const update = async () => {
    // Allow queued storage events from the previous lock holder to arrive.
    await new Promise((resolve) => setTimeout(resolve, 0));
    if (!temporaryArrays.has(keys.list)) {
      memory.delete(keys.list);
      unreadableArrays.delete(keys.list);
      readingList = new Map(readArray(keys.list, validStoredPaper).map((paper) => [paper.id, paper]));
    }
    change();
    applyPendingReadingListChanges();
    return saveReadingList();
  };
  if (navigator.locks) {
    try { return await navigator.locks.request(keys.list, update); }
    catch {
      announce("无法更新阅读清单，请重试。", "error");
      return false;
    }
  }
  return update();
}
async function toggleList(paper) {
  const selected = readingList.has(paper.id);
  const active = document.activeElement;
  const fromList = $("#reading-list").contains(active);
  const near = active?.closest(".card")?.nextElementSibling || active?.closest(".card")?.previousElementSibling;
  const mutation = selected ? null : paper;
  pendingReadingListChanges.set(paper.id, mutation);
  const saved = await updateReadingList(() => {
    if (selected) readingList.delete(paper.id);
    else readingList.set(paper.id, paper);
  });
  if (!saved && pendingReadingListChanges.get(paper.id) === mutation) pendingReadingListChanges.delete(paper.id);
  if (saved) announce(selected ? "已从阅读清单移除" : "已加入阅读清单");
  if (fromList && !active.isConnected) {
    const target = near && $$("#reading-list .card").find((card) => card.dataset.id === near.dataset.id);
    (target?.querySelector("[data-list]") || $("#list-title")).focus({ preventScroll: true });
  }
}
function syncPaperActions() {
  for (const button of $$("[data-list]")) paintToggle(button, readingList.has(button.dataset.list), "list");
  for (const button of $$("[data-compare]")) paintToggle(button, compare.has(button.dataset.compare), "compare");
}
function paintToggle(button, pressed, type) {
  const current = String(pressed);
  if (button.getAttribute("aria-pressed") === current) return;
  button.setAttribute("aria-pressed", current);
  const label = type === "list" ? (pressed ? "已收藏" : "收藏") : (pressed ? "已选中" : "加入比较");
  button.innerHTML = icon(type === "list" ? (pressed ? "bookmarked" : "bookmark") : "compare") + label;
  if (button.dataset.paperTitle) button.setAttribute("aria-label", label + "：" + button.dataset.paperTitle);
}
function readingListPapers() {
  return [...readingList.values()].reverse();
}
function renderReadingList() {
  $("#list-count").textContent = readingList.size;
  $("#reading-summary").textContent = `${fmt(readingList.size)} 篇论文 · 保存在当前浏览器${storageProblem ? "。"+storageProblem : ""}`;
  $("#export-list-btn").disabled = readingList.size === 0;
  $("#clear-list-btn").disabled = readingList.size === 0;
  if (view !== "list") return;
  const output = $("#reading-list");
  if (readingList.size) {
    output.replaceChildren(...readingListPapers().map((paper) => paperCard(paper, "")));
    enableLocalScroll(output);
    return;
  }
  output.innerHTML = `<div class="empty-state"><span class="feature-icon">${icon("bookmark")}</span><h2>阅读清单是空的</h2><p>在检索结果或论文详情中选择「收藏」，即可留待稍后阅读。</p><button class="btn primary" type="button" id="go-search">检索论文</button></div>`;
  $("#go-search").onclick = () => { setView("search", { push: true, focus: true }); requestSearch({ reset: false }); };
}
$("#clear-list-btn").onclick = (event) => {
  $("#clear-list-description").textContent = `将移除清单中的 ${fmt(readingList.size)} 篇论文。`;
  openDialog($("#clear-list-dialog"), event.currentTarget);
};
$("#confirm-clear-list").onclick = async () => {
  $("#clear-list-dialog").close();
  const saved = await updateReadingList(() => {
    pendingReadingListClear = true;
    pendingReadingListChanges.clear();
    readingList.clear();
  });
  if (saved) announce("阅读清单已清空");
};
window.addEventListener("storage", (event) => {
  if (event.key && !Object.values(keys).includes(event.key)) return;
  if (event.key && temporaryArrays.has(event.key)) return;
  if (event.key) memory.delete(event.key);
  else for (const key of memory.keys()) if (!temporaryArrays.has(key)) memory.delete(key);
  if (event.key) unreadableArrays.delete(event.key);
  else unreadableArrays.clear();
  if (!event.key || event.key === keys.list) {
    if (event.key === keys.list) {
      memory.set(keys.list, event.newValue);
      unreadableArrays.delete(keys.list);
    }
    const incoming = new Map(readArray(keys.list, validStoredPaper).map((paper) => [paper.id, paper]));
    let repair = false;
    if (pendingReadingListClear) {
      if (!incoming.size) pendingReadingListClear = false;
      else { incoming.clear(); repair = true; }
    }
    for (const [id, paper] of pendingReadingListChanges) {
      const current = incoming.get(id);
      if (paper === null) {
        if (!current) pendingReadingListChanges.delete(id);
        else { incoming.delete(id); repair = true; }
      } else if (current && JSON.stringify(current) === JSON.stringify(paper)) {
        pendingReadingListChanges.delete(id);
      } else {
        incoming.set(id, paper);
        repair = true;
      }
    }
    readingList = incoming;
    syncPaperActions();
    renderReadingList();
    if (repair) updateReadingList(() => {});
  }
  applyAppearance();
  if ($("#settings-dialog").open) settingsStatus();
  if (!dropdown.hidden) closeHistory(true);
});

function safeHref(value) {
  if (typeof value !== "string" || !/^https?:\/\//i.test(value)) return "";
  try {
    const url = new URL(value);
    return url.hostname && !url.username && !url.password ? url.href : "";
  } catch { return ""; }
}
function sourceLinks(paper) {
  const homepage = safeHref(paper.url);
  const doi = /^10\.\d{4,9}\/\S+$/.test(paper.doi || "")
    ? safeHref("https://doi.org/" + paper.doi.replace(/#/g, "%23").replace(/\?/g, "%3F")) : "";
  const pdf = safeHref(paper.pdf_url);
  const candidates = [];
  if (homepage) candidates.push(["论文主页", homepage]);
  if (pdf) candidates.push(["PDF", pdf]);
  if (doi) candidates.push(["DOI", doi]);
  if (/^[A-Za-z0-9_-]{8,14}$/.test(paper.openreview_id || "")) {
    candidates.push(["OpenReview", safeHref("https://openreview.net/forum?id=" + encodeURIComponent(paper.openreview_id))]);
  }
  const priority = { "论文主页": 0, PDF: 1, OpenReview: 2, DOI: 3 };
  const links = [];
  for (const candidate of candidates) {
    const existing = links.findIndex(([, href]) => href === candidate[1]);
    if (existing < 0) links.push(candidate);
    else if (priority[candidate[0]] > priority[links[existing][0]]) links[existing] = candidate;
  }
  return links;
}
function externalLink(label, href) {
  return `<a class="ext-link" href="${esc(href)}" target="_blank" rel="noopener noreferrer">${esc(label)}${icon("external", true)}</a>`;
}
function localPaperLink(paper, q = "") {
  return `<a data-detail="${esc(paper.id)}" href="#paper=${encodeURIComponent(paper.id)}">${renderRichText(paper.title, q, false)}</a>`;
}
function metadata(paper) {
  const values = [paper.track, paper.presentation, paper.topic].filter(Boolean);
  return `<span class="venue-tag">${esc(paper.venue)} · ${esc(paper.year)}</span>${values.map((value) => `<span>${esc(value)}</span>`).join("")}`;
}
function authorLine(paper, limit) {
  const line = document.createElement("div");
  line.className = "authors";
  for (const [index, author] of paper.authors.slice(0, limit).entries()) {
    if (index) line.append(", ");
    line.append(makeButton(author, () => findAuthor(author), "author-link"));
  }
  if (paper.authors.length > limit) line.append(` 等 ${paper.authors.length} 位作者`);
  return line;
}
function findAuthor(author) {
  if (readerId) {
    history.replaceState(null, "", stateUrl(view, sharedKeys, ""));
    $("#modal").close();
  }
  setView("search", { focus: true });
  state.author = author;
  syncFilterControls();
  requestSearch({ url: "push" });
  scrollToView($("#search-title"));
}
function paperCard(paper, q) {
  const card = document.createElement("article");
  card.className = "card";
  card.dataset.id = paper.id;
  const id = `abstract-${++rowNumber}`;
  const opened = expandedAbstracts.has(paper.id);
  const links = sourceLinks(paper);
  const pdf = links.find(([label]) => label === "PDF");
  const extra = links.filter(([label]) => label !== "PDF");
  card.innerHTML = `<h2 class="paper-title">${localPaperLink(paper, q)}</h2>
    <div class="paper-meta">${metadata(paper)}</div>
    ${paper.abstract ? `<div id="${id}" class="paper-abstract${opened ? " expanded" : ""}">${renderRichText(paper.abstract, q, opened)}</div>` : ""}
    <div class="card-actions">
      <div class="row">${paper.abstract ? `<button class="text-btn abstract-toggle" type="button" aria-expanded="${opened}" aria-controls="${id}">${opened ? "收起摘要" : "展开摘要"}${icon("down", true)}</button>` : ""}
        ${pdf ? externalLink(...pdf) : ""}
      </div>
      <div class="row paper-tools">
        <button class="btn quiet" type="button" data-list="${esc(paper.id)}"></button>
        <button class="btn quiet" type="button" data-compare="${esc(paper.id)}"></button>
        <details class="action-menu"><summary class="icon-btn" aria-label="更多论文操作" title="更多论文操作">${icon("more")}</summary>
          <div class="popover menu-panel">${extra.map(([label, href]) => externalLink(label, href)).join("")}<button type="button" data-bib>复制 BibTeX</button><button type="button" data-ris>复制 RIS</button></div>
        </details>
      </div>
    </div>`;
  if (paper.authors.length) $(".paper-title", card).after(authorLine(paper, 5));
  $("[data-detail]", card).onclick = (event) => {
    if (!plainClick(event)) return;
    event.preventDefault();
    openReader(paper.id, { from: view, seed: paper, origin: event.currentTarget });
  };
  const toggle = $(".abstract-toggle", card);
  if (toggle) toggle.onclick = () => {
    const nowOpen = toggle.getAttribute("aria-expanded") !== "true";
    for (const row of $$(".card").filter((element) => element.dataset.id === paper.id)) {
      const content = $(".paper-abstract", row);
      const button = $(".abstract-toggle", row);
      const search = row.closest("#results") ? lastPage.q : "";
      content.classList.toggle("expanded", nowOpen);
      content.innerHTML = renderRichText(paper.abstract, search, nowOpen);
      if (nowOpen) enableLocalScroll(content);
      button.setAttribute("aria-expanded", String(nowOpen));
      button.innerHTML = (nowOpen ? "收起摘要" : "展开摘要") + icon("down", true);
    }
    if (nowOpen) expandedAbstracts.add(paper.id);
    else expandedAbstracts.delete(paper.id);
  };
  const list = $("[data-list]", card), compareButton = $("[data-compare]", card);
  list.dataset.paperTitle = compareButton.dataset.paperTitle = cleanLatex(paper.title);
  paintToggle(list, readingList.has(paper.id), "list");
  paintToggle(compareButton, compare.has(paper.id), "compare");
  list.onclick = () => toggleList(paper);
  compareButton.onclick = () => toggleCompare(paper);
  for (const [kind, formatter] of [["bib", bibtex], ["ris", ris]]) {
    $(`[data-${kind}]`, card).onclick = () => {
      const menu = $("details", card);
      menu.open = false;
      $("summary", menu).focus({ preventScroll: true });
      copyText(formatter(paper), kind === "bib" ? "BibTeX 已复制" : "RIS 已复制");
    };
  }
  return card;
}

let readerId = null, readerFrom = "search", readerSeed = null, readerVersion = 0, readerNeighbors = {}, readerSearch = null;
function paperHash() {
  const match = /^#paper=(.*)$/.exec(location.hash);
  if (!match) return null;
  try { return decodeURIComponent(match[1]); } catch { return ""; }
}
function shardForId(id) {
  const match = /^([a-z0-9]+)-(\d{4})-[A-Za-z0-9_-][A-Za-z0-9._-]*$/.exec(id);
  return match ? manifestByKey.get(match[1] + "/" + match[2]) : undefined;
}
function syncReaderFromHash() {
  const id = paperHash();
  if (id !== null && (readerId !== id || !$("#modal").open)) openReader(id, { from: view, sync: false });
  else if (id === null && $("#modal").open) $("#modal").close();
}
function openReader(id, { from = readerFrom, seed = null, sync = true, origin } = {}) {
  const dialog = $("#modal");
  if (!dialog.open) readerSearch = successfulSearch || staleSearch;
  if (sync) history[dialog.open ? "replaceState" : "pushState"](
    { acpReader: true }, "", stateUrl(view, sharedKeys, "#paper=" + encodeURIComponent(id))
  );
  readerFrom = from;
  readerId = id;
  readerSeed = seed;
  syncDocumentTitle();
  readerNeighbors = {};
  $("#modal-prev").disabled = true;
  $("#modal-next").disabled = true;
  $("#reader-context").textContent = "论文详情";
  $("#modal-body").innerHTML = '<h2 id="paper-title" tabindex="-1">正在打开论文…</h2>';
  openDialog(dialog, origin);
  dialog.scrollTop = 0;
  refreshReader();
}
$("#modal").addEventListener("close", () => {
  if ($("#modal").open) return;
  readerVersion++;
  readerId = null;
  readerSeed = null;
  readerSearch = null;
  readerNeighbors = {};
  syncDocumentTitle();
  if (paperHash() === null) return;
  if (history.state?.acpReader) {
    pendingReaderClose = stateUrl(view, sharedKeys, "");
    history.back();
  }
  else history.replaceState(null, "", stateUrl(view, sharedKeys, ""));
});
async function refreshReader() {
  if (readerId === null || !$("#modal").open) return;
  const version = ++readerVersion;
  const id = readerId;
  let result;
  try {
    const adjacent = readerFrom === "list" ? readingListPapers().map((paper) => paper.id) : null;
    result = await corpus("detail", { id, filters: readerSearch?.filters || queryState(), keys: readerSearch?.keys || searchKeys(), adjacent, savedPaper: readerSeed || readingList.get(id) });
  } catch (error) {
    if (version !== readerVersion) return;
    showMissingReader(id, error.message);
    return;
  }
  if (version !== readerVersion) return;
  if (!result.paper) { showMissingReader(id); return; }
  renderReader(result);
}
function showMissingReader(id, engineError = "") {
  const entry = shardForId(id);
  const downloading = !!entry && batch?.keys.includes(entry.key) && !loaded.has(entry.key);
  let message;
  if (engineError) message = engineError;
  else if (manifestLoading || (!manifest && !manifestError)) message = "正在读取论文目录…";
  else if (manifestError) message = "论文目录暂时无法读取，可重试后定位这篇论文。";
  else if (!entry) message = "无法从论文 ID 和当前目录定位对应的会议年份。请检查链接，或按论文标题检索。";
  else if (loaded.has(entry.key)) message = `已加载 ${shardLabel(entry)}，该届数据中找不到此论文 ID。`;
  else if (downloading) message = batch.paused ? "该届数据在已暂停的加载队列中。" : `正在加载 ${shardLabel(entry)}…`;
  else if (failedLoads.has(entry.key)) message = `${shardLabel(entry)} 加载失败。${failedLoads.get(entry.key)}。`;
  else message = `加载 ${shardLabel(entry)} 后即可查看这篇论文。`;
  const body = $("#modal-body");
  body.innerHTML = `<h2 id="paper-title" tabindex="-1">打开论文</h2><p role="status">${esc(message)}</p><div class="row" id="reader-load-actions"></div>`;
  const buttons = $("#reader-load-actions");
  if (manifestError) buttons.append(makeButton("重试读取目录", loadManifest));
  else if (downloading && batch.paused) buttons.append(makeButton("继续加载", () => { $("#pause-btn").click(); refreshReader(); }));
  else if (entry && !loaded.has(entry.key) && !downloading && !engineError) {
    buttons.append(makeButton(failedLoads.has(entry.key) ? `重试 ${shardLabel(entry)}` : `仅加载 ${shardLabel(entry)}`, () => {
      startBatch([entry.key], "加载论文所在范围");
      refreshReader();
    }, "btn primary"));
  }
  if (document.activeElement === document.body || document.activeElement === $("#modal")) $("#modal-close").focus({ preventScroll: true });
}
function renderReader({ paper, position, length, previous, next, related }) {
  readerNeighbors = { previous, next };
  document.title = `${paper.title} · AI Conference Papers`;
  $("#modal-prev").disabled = !previous;
  $("#modal-next").disabled = !next;
  $("#reader-context").textContent = position >= 0 ? `第 ${fmt(position + 1)} / ${fmt(length)} 篇` : "论文详情";
  const body = $("#modal-body");
  const links = sourceLinks(paper);
  const directoryMayBeStale = [...failedLoads.values()].some((message) => /HTTP 404/.test(message));
  const relatedLists = [["同会议与轨道", related.venueTrack], ["同作者", related.author], ["同研究方向", related.topic]];
  body.innerHTML = `<header class="reader-heading">
    <h2 id="paper-title" tabindex="-1">${renderRichText(paper.title, "", false)}</h2>
    <div class="paper-meta">${metadata(paper)}</div>
    <div class="row reader-actions">${links[0] ? externalLink("查看原文", links[0][1]) : ""}<button class="btn" type="button" data-copy-cite="bib">复制 BibTeX</button><button class="btn" type="button" data-list="${esc(paper.id)}"></button><button class="btn" type="button" data-compare="${esc(paper.id)}"></button></div>
  </header>
  <section class="reader-section" aria-labelledby="abstract-title"><h3 id="abstract-title">摘要</h3>
    <div class="full-abstract">${paper.abstract ? renderRichText(paper.abstract) : '<p class="muted">数据源未提供摘要。</p>'}</div>
  </section>
  <section class="reader-section" aria-labelledby="paper-links-title"><h3 id="paper-links-title">论文来源</h3>
    <p class="muted paper-id">论文 ID <code>${esc(paper.id)}</code></p>
    ${links.length ? `<div class="row source-links">${links.map(([label, href]) => externalLink(label, href)).join("")}</div>` : '<p class="muted">数据源未提供原文链接。</p>'}
  </section>
  <section class="reader-section" aria-labelledby="citations-title"><h3 id="citations-title">引用</h3>
    <details class="citation" open><summary>BibTeX</summary><pre tabindex="0" aria-label="BibTeX 引用文本">${esc(bibtex(paper))}</pre></details>
    <details class="citation"><summary>RIS</summary><button class="btn" type="button" data-copy-cite="ris">复制 RIS</button><pre tabindex="0" aria-label="RIS 引用文本">${esc(ris(paper))}</pre></details>
  </section>
  ${relatedLists.some(([, list]) => list.length) ? `<section class="reader-section" aria-labelledby="related-title"><h3 id="related-title">相关论文</h3><p class="muted">来自已加载论文</p>
    ${relatedLists.filter(([, list]) => list.length).map(([title, list]) => `<details class="related"><summary>${title} · ${list.length} 篇</summary><ul>${list.map((item) => `<li>${localPaperLink(item)}<span>${esc(item.venue)} · ${item.year}</span></li>`).join("")}</ul></details>`).join("")}
  </section>` : ""}`;
  if (directoryMayBeStale) {
    const notice = document.createElement("p");
    notice.className = "notice";
    notice.setAttribute("role", "status");
    notice.append("有论文数据无法读取，目录可能已更新。 ");
    const refreshButton = makeButton("更新目录并恢复此论文", retryFailedLoads, "text-btn");
    refreshButton.dataset.refreshCorpus = "";
    notice.append(refreshButton);
    $(".reader-heading", body).append(notice);
  }
  if (paper.authors.length) $("#paper-title").after(authorLine(paper, Infinity));
  enableLocalScroll(body);
  const list = $("[data-list]", body), compareButton = $("[data-compare]", body);
  paintToggle(list, readingList.has(paper.id), "list");
  paintToggle(compareButton, compare.has(paper.id), "compare");
  list.onclick = () => toggleList(paper);
  compareButton.onclick = () => toggleCompare(paper);
  $("[data-copy-cite=bib]", body).onclick = async (event) => {
    const button = event.currentTarget;
    try {
      await navigator.clipboard.writeText(bibtex(paper));
      button.textContent = "已复制";
      setTimeout(() => { if (button.isConnected) button.textContent = "复制 BibTeX"; }, 2000);
      announce("BibTeX 已复制");
    } catch { copyText(bibtex(paper), "BibTeX 已复制"); }
  };
  $("[data-copy-cite=ris]", body).onclick = () => copyText(ris(paper), "RIS 已复制");
  for (const link of $$("[data-detail]", body)) link.onclick = (event) => {
    if (!plainClick(event)) return;
    event.preventDefault();
    openReader(link.dataset.detail);
  };
  $("#paper-title").focus({ preventScroll: true });
}
$("#modal-prev").onclick = () => { if (readerNeighbors.previous) openReader(readerNeighbors.previous); };
$("#modal-next").onclick = () => { if (readerNeighbors.next) openReader(readerNeighbors.next); };

function toggleCompare(paper) {
  if (compare.has(paper.id)) compare.delete(paper.id);
  else if (compare.size === 5) { announce("最多可同时比较 5 篇论文。请先取消一篇。"); return; }
  else compare.set(paper.id, paper);
  syncPaperActions();
  renderCompareTray();
}
function renderCompareTray() {
  $("#compare-tray").hidden = compare.size === 0;
  $("#compare-count").textContent = compare.size;
  $("#compare-open-btn").disabled = compare.size < 2;
}
$("#compare-clear-btn").onclick = () => {
  compare.clear();
  syncPaperActions();
  renderCompareTray();
  $(`#${view}-title`)?.focus({ preventScroll: true });
  announce("已清空比较选择");
};
const compareFields = [
  ["会议", "venue"], ["年份", "year"], ["轨道", "track"], ["报告形式", "presentation"], ["研究方向", "topic"], ["作者", "authors"],
];
function compareValues(paper, field) {
  return field === "authors" ? paper.authors.join(", ") : (paper[field] == null ? "" : String(paper[field]));
}
function renderComparison() {
  const list = [...compare.values()];
  const tableRegion = $("#compare-body");
  const oldScroll = [tableRegion.scrollLeft, tableRegion.scrollTop];
  $("#compare-title").textContent = `比较 ${list.length} 篇论文`;
  const sameFields = compareFields.filter(([, field]) => new Set(list.map((paper) => compareValues(paper, field))).size === 1);
  const showIdentical = $("#show-identical").checked;
  $("#show-identical").disabled = sameFields.length === 0;
  $("#compare-same-note").textContent = sameFields.length ? (showIdentical ? "相同项已显示。" : "相同项已收起。") : "所选论文的元数据存在差异。";
  const sharedFields = sameFields.filter(([, field]) => field === "venue" || field === "year");
  const sharedContext = !showIdentical && sharedFields.length
    ? `<p class="compare-shared">共同信息：${sharedFields.map(([label, field]) => `${label} ${esc(compareValues(list[0], field))}`).join(" · ")}</p>` : "";
  const renderCells = (label, cells, same = false) => `<tr${same ? ' class="same-attribute"' : ""}><th scope="row">${label}</th>${cells.map((value) => `<td>${value || '<span class="muted">未提供</span>'}</td>`).join("")}</tr>`;
  tableRegion.innerHTML = `${sharedContext}<table class="compare-table" style="--columns:${list.length}">
    <thead><tr><th scope="col">论文</th>${list.map((paper) => `<th scope="col"><span tabindex="0">${renderRichText(paper.title, "", false)}</span><button class="text-btn" type="button" data-drop="${esc(paper.id)}" aria-label="移出比较：${esc(paper.title)}">移出比较</button></th>`).join("")}</tr></thead>
    <tbody>${compareFields.map(([label, field]) => {
      const same = sameFields.some(([, key]) => key === field);
      return same && !showIdentical ? "" : renderCells(label, list.map((paper) => esc(compareValues(paper, field))), same);
    }).join("")}</tbody>
    <tbody>${renderCells("摘要", list.map((paper) => paper.abstract ? renderRichText(paper.abstract) : ""))}</tbody>
    <tbody>${renderCells("原文链接", list.map((paper) => sourceLinks(paper).map(([label, href]) => externalLink(label, href)).join("")))}</tbody></table>
    <div class="compare-mobile">
      <div class="compare-mobile-papers">${list.map((paper, index) => `<section><h3>论文 ${index + 1}</h3><p>${renderRichText(paper.title, "", false)}</p><button class="text-btn" type="button" data-drop="${esc(paper.id)}" aria-label="移出比较：${esc(paper.title)}">移出论文 ${index + 1}</button></section>`).join("")}</div>
      ${compareFields.map(([label, field]) => {
        const same = sameFields.some(([, key]) => key === field);
        if (same && !showIdentical) return "";
        return `<section class="compare-mobile-field"><h3>${label}</h3>${list.map((paper, index) => `<div><strong>论文 ${index + 1}</strong><p>${esc(compareValues(paper, field)) || "未提供"}</p></div>`).join("")}</section>`;
      }).join("")}
      <section class="compare-mobile-field"><h3>摘要</h3>${list.map((paper, index) => `<details><summary>论文 ${index + 1} · 查看摘要</summary><p>${paper.abstract ? renderRichText(paper.abstract) : "未提供"}</p></details>`).join("")}</section>
      <section class="compare-mobile-field"><h3>原文链接</h3>${list.map((paper, index) => `<div><strong>论文 ${index + 1}</strong><p>${sourceLinks(paper).map(([label, href]) => externalLink(label, href)).join("") || "未提供"}</p></div>`).join("")}</section>
    </div>`;
  tableRegion.scrollTo(oldScroll[0], oldScroll[1]);
  if ($("#compare-modal").open) enableLocalScroll(tableRegion);
  for (const button of $$("[data-drop]", tableRegion)) button.onclick = () => {
    const removedId = button.dataset.drop;
    const oldIndex = list.findIndex((paper) => paper.id === removedId);
    compare.delete(removedId);
    syncPaperActions();
    renderCompareTray();
    if (compare.size < 2) {
      const trigger = $$(`[data-compare]`).find((item) => item.dataset.compare === removedId && item.getClientRects().length && !item.disabled)
        || $("#compare-clear-btn");
      dialogOrigins.set($("#compare-modal"), trigger);
      $("#compare-modal").close();
      return;
    }
    const remaining = [...compare.values()];
    const nextId = remaining[Math.min(oldIndex, remaining.length - 1)].id;
    renderComparison();
    const nextButton = $$(`[data-drop]`, tableRegion).find((item) => item.dataset.drop === nextId && item.getClientRects().length);
    nextButton?.focus({ preventScroll: true });
  };
}
$("#compare-open-btn").onclick = (event) => {
  if (compare.size < 2) return;
  $("#show-identical").checked = false;
  renderComparison();
  openDialog($("#compare-modal"), event.currentTarget);
  enableLocalScroll($("#compare-body"));
  $("#compare-body").scrollTo(0, 0);
};
$("#show-identical").onchange = renderComparison;
$("#compare-export").onclick = () => {
  const list = [...compare.values()];
  const rows = [["属性", ...list.map((paper) => paper.title)]];
  for (const [label, field] of compareFields) rows.push([label, ...list.map((paper) => compareValues(paper, field))]);
  rows.push(["摘要首句", ...list.map((paper) => (paper.abstract || "").split(/(?<=[.!?])\s/)[0])]);
  for (const [label, field] of [["完整摘要", "abstract"], ["论文 ID", "id"], ["论文主页", "url"], ["PDF", "pdf_url"], ["DOI", "doi"], ["OpenReview ID", "openreview_id"]]) {
    rows.push([label, ...list.map((paper) => compareValues(paper, field))]);
  }
  download("compare.csv", rows.map((row) => row.map(csvCell).join(",")).join("\n"), "text/csv;charset=utf-8");
};


async function copyText(value, feedback) {
  try {
    await navigator.clipboard.writeText(value);
    announce(feedback);
  } catch {
    const field = $("#copy-value");
    field.value = value;
    openDialog($("#copy-dialog"));
    field.focus();
    field.select();
  }
}
function csvCell(value) {
  return '"' + String(value ?? "").replace(/"/g, '""') + '"';
}
function download(name, value, type = "text/plain;charset=utf-8") {
  try {
    const link = document.createElement("a");
    const url = URL.createObjectURL(new Blob(Array.isArray(value) ? value : [value], { type }));
    link.href = url;
    link.download = name;
    document.body.append(link);
    try { link.click(); }
    finally {
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      link.remove();
    }
    announce(`已发起下载 ${name}`);
  } catch {
    announce("无法创建下载文件，请重试。", "error");
  }
}
function formatPapers(papers, kind) {
  switch (kind) {
    case "bib": return papers.map(bibtex).join("\n\n");
    case "ris": return papers.map(ris).join("\n");
    case "md": return papers.map((paper) => {
      const meta = [`${paper.venue} ${paper.year}`, paper.track, paper.presentation, paper.topic].filter(Boolean);
      const sources = sourceLinks(paper).map(([label, href]) => `${label}：${href}`);
      return [`## ${paper.title}`, "", `- ${meta.join(" · ")}`, `- 作者：${paper.authors.join(", ")}`,
        ...sources.map((source) => "- " + source), "", paper.abstract || "", ""].join("\n");
    }).join("\n");
    case "csv": {
      const columns = ["id", "venue", "year", "title", "authors", "track", "topic", "presentation", "url", "pdf_url", "doi", "openreview_id", "abstract"];
      const rows = papers.map((paper) => columns.map((field) => csvCell(field === "authors" ? paper.authors.join("; ") : paper[field])).join(","));
      return rows.join("\n");
    }
    default: return papers.map((paper) => JSON.stringify(paper)).join(",\n");
  }
}
function closeResultsMenu() {
  $("#results-menu").open = false;
  $("#results-menu summary").focus({ preventScroll: true });
}
$("#save-search-btn").onclick = () => {
  closeResultsMenu();
  const saved = savedSearches(), entry = snapshot();
  if (saved.some((item) => JSON.stringify(item.state) === JSON.stringify(entry))) {
    announce("此搜索已保存");
    return;
  }
  if (writeArray(keys.saved, [{ name: describeSearch(entry), state: entry }, ...saved])) announce("已保存当前搜索");
};
$("#share-search-btn").onclick = () => {
  closeResultsMenu();
  const scope = new Set(searchScopeKeys());
  copyText(new URL(stateUrl("search", scope, ""), location.href).href, "已复制检索链接");
};

let exportSelection;
function openExport(isList) {
  const papers = isList ? readingListPapers() : null;
  const search = successfulSearch;
  const count = isList ? papers.length : lastPage.total;
  if (!isList && (!search || !searchScopeComplete(search) || staleSearch)) {
    const progress = searchProgress(search);
    announce(progress
      ? `检索范围尚未完成：已检索 ${progress.searched}/${progress.total} 届${progress.failed ? `，${progress.failed} 届加载失败` : ""}。`
      : "请先完成当前范围的检索。", "error");
    return;
  }
  if (!count) { announce("当前范围没有匹配结果，无法导出。"); return; }
  const scopeKeys = isList ? [] : [...search.scopeKeys];
  const scopeLabel = isList ? "" : `检索范围：${scopeKeys.map((key) => manifestByKey.get(key)).filter(Boolean).map(shardLabel).join("、")}。`;
  const sortLabel = { relevance: "相关度", "year-desc": "最新优先", "year-asc": "最旧优先", title: "标题 A–Z" }[isList ? "" : search.filters.sort] || "清单顺序";
  exportSelection = {
    isList, papers, count, scopeLabel, sortLabel,
    filters: search ? { ...search.filters } : null,
    keys: search ? [...search.keys] : [],
    scopeKeys,
  };
  $("#export-title").textContent = isList ? "导出阅读清单" : "导出匹配结果";
  $("#export-description").textContent = `导出 ${fmt(count)} 篇论文。${scopeLabel}排序：${sortLabel}。`;
  openDialog($("#export-dialog"));
}
$("#export-results-btn").onclick = () => { closeResultsMenu(); openExport(false); };
$("#export-list-btn").onclick = () => openExport(true);
$("#export-form").onsubmit = async (event) => {
  event.preventDefault();
  const selection = exportSelection;
  if (!selection) return;
  const button = $("#export-download");
  const kind = $("#export-kind").value;
  let snapshotOpen = false;
  let snapshotId = null;
  button.disabled = true;
  try {
    const list = selection.isList ? selection.papers : null;
    const snapshot = list ? null : await corpus("export-start", selection);
    const count = list ? list.length : snapshot.count;
    snapshotId = snapshot?.id ?? null;
    snapshotOpen = !list;
    if (!count) { announce("当前没有可导出的论文。"); return; }
    if (count !== selection.count) throw new Error("导出快照与窗口显示的篇数不一致，请重新打开导出窗口。");
    const parts = [];
    if (kind === "json") parts.push("[\n");
    if (kind === "csv") parts.push("id,venue,year,title,authors,track,topic,presentation,url,pdf_url,doi,openreview_id,abstract\n");
    const separator = kind === "json" ? ",\n" : kind === "bib" ? "\n\n" : "\n";
    for (let offset = 0; offset < count; offset += 500) {
      if (!$("#export-dialog").open || selection !== exportSelection) return;
      const papers = list ? list.slice(offset, offset + 500) : await corpus("export-batch", { id: snapshotId, offset, size: 500 });
      if (offset) parts.push(separator);
      parts.push(formatPapers(papers, kind));
      $("#export-description").textContent = `正在准备 ${fmt(Math.min(offset + papers.length, count))} / ${fmt(count)} 篇论文…`;
      await new Promise((resolve) => setTimeout(resolve, 0));
    }
    if (!$("#export-dialog").open || selection !== exportSelection) return;
    if (kind === "json") parts.push("\n]");
    $("#export-dialog").close();
    const type = { csv: "text/csv;charset=utf-8", json: "application/json", md: "text/markdown;charset=utf-8" }[kind];
    download(`${selection.isList ? "reading-list" : "results"}.${kind}`, parts, type);
  } catch (error) {
    if (selection === exportSelection && $("#export-dialog").open) announce(error.message || "导出失败，请重试。", "error");
  } finally {
    if (snapshotOpen) await corpus("export-end", { id: snapshotId }).catch(() => {});
    if (selection === exportSelection) button.disabled = false;
  }
};

function editing(target) {
  return !!target.closest("input, select, textarea, [contenteditable]");
}
function pageShortcutTarget(target) {
  return !editing(target) && !target.closest("button, a, summary, [role='button'], [role='link']");
}
document.addEventListener("keydown", (event) => {
  if (event.defaultPrevented || event.isComposing || composing || event.keyCode === 229) return;
  const target = event.target;
  const key = event.key.toLowerCase();
  if (key === "escape") {
    if (!dropdown.hidden) { closeHistory(true); return; }
    const menu = target.closest("details.action-menu[open]");
    if (menu) {
      event.preventDefault();
      menu.open = false;
      $("summary", menu).focus();
    }
    return;
  }
  if (dialogOrigins.size) {
    const readerText = $("#modal").open && !!target.closest(".reader-content") &&
      !target.closest("a, button, input, select, textarea, summary, pre, code, .katex, [contenteditable]");
    const unmodified = !event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey;
    if (readerText && dialogOrigins.size === 1 && unmodified) {
      const button = event.key === "ArrowLeft" ? $("#modal-prev") : event.key === "ArrowRight" ? $("#modal-next") : null;
      if (button && !button.disabled) { event.preventDefault(); button.click(); }
    }
    return;
  }
  const searchShortcut = key === "k" && (event.ctrlKey || event.metaKey) && !event.altKey;
  const unmodifiedPageKey = pageShortcutTarget(target) && !event.ctrlKey && !event.metaKey && !event.altKey;
  if (searchShortcut || (key === "/" && unmodifiedPageKey && !event.shiftKey)) {
    event.preventDefault();
    queryField.focus();
    queryField.select();
    return;
  }
  if (editing(target) || event.ctrlKey || event.metaKey || event.altKey) return;
  if (key === "?" && unmodifiedPageKey) {
    event.preventDefault();
    openDialog($("#help-modal"));
    return;
  }
  if (view !== "search" || !target.closest("#results .card")) return;
  if (key === "j" || key === "k") {
    if (!lastPage.papers.length) return;
    event.preventDefault();
    const focused = $$("#results .card").indexOf(target.closest(".card"));
    if (focused >= 0) keyboardIndex = focused;
    keyboardIndex = Math.max(0, Math.min(lastPage.papers.length - 1, keyboardIndex + (key === "j" ? 1 : -1)));
    const link = $$("#results .paper-title a")[keyboardIndex];
    link.focus({ preventScroll: true });
    link.scrollIntoView({ block: "nearest", behavior: reducedMotion.matches ? "instant" : "smooth" });
  } else if (key === "s") {
    const id = target.closest("#results .card")?.dataset.id;
    const paper = lastPage.papers.find((item) => item.id === id);
    if (paper) { event.preventDefault(); toggleList(paper); }
  }
});

// Keep native dialog focus and keyboard behavior while offering the same
// navigation affordances across a sticky sidebar and the mobile filter sheet.
applyAppearance();
if (typeof ResizeObserver !== "undefined") {
  new ResizeObserver(([entry]) => document.documentElement.style.setProperty("--header-height", entry.target.offsetHeight + "px")).observe($(".topbar"));
}
initialState();
renderReadingList();
updateScope();
renderFilterTokens();
renderCompareTray();
syncReaderFromHash();
loadManifest();

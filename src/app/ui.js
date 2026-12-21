export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
export const fmt = (number) => Number(number).toLocaleString("en-US");
// Download sizes are the gzip-compressed shard bytes the browser actually
// fetches, not the uncompressed JSON size. One decimal, trailing ".0" trimmed.
export const formatBytes = (bytes) => {
  if (!Number.isSafeInteger(bytes) || bytes < 0) return "";
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes;
  let unit = -1;
  do { value /= 1024; unit++; } while (value >= 1024 && unit < units.length - 1);
  return `${value.toFixed(1).replace(/\.0$/, "")} ${units[unit]}`;
};
export const icon = (name, small = false) => `<svg class="icon${small ? " icon-sm" : ""}" aria-hidden="true"><use href="assets/icons.svg#${name}"/></svg>`;
export const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
// Width breakpoints key on effective width (body width in root rems),
// matching the @container viewport rules in style.css: a media query's
// rem is the initial font size, so matchMedia("(max-width: 58rem)")
// cannot see a doubled root font and script would disagree with the
// layout it places filters and the reader into. Body width (not
// innerWidth) is the container's width, so the two agree even with a
// classic scrollbar. matches is computed live; change fires on window
// resize and on root-font changes (the documentElement resize an
// enlarged root font causes, plus the media-query flip a changed
// browser default font size causes).
const effectiveRem = () =>
  typeof document === "undefined" || !document.body ? Infinity
    : document.body.clientWidth / parseFloat(getComputedStyle(document.documentElement).fontSize);
const effectiveQueries = new Set();
let lastEffectiveRem = null;
function syncEffectiveWidth() {
  if (typeof document === "undefined" || !document.body) return;
  const rem = effectiveRem();
  if (rem === lastEffectiveRem) return;
  lastEffectiveRem = rem;
  // The one width rule the body container cannot reach is html's own
  // scroll padding: reserve the tab bar's height while it is fixed
  // (narrow, but not extreme where it returns to the flow).
  document.documentElement.style.scrollPaddingBottom =
    rem <= 17 ? "0" : rem <= 58
      ? "calc(var(--tab-bar) + env(safe-area-inset-bottom) + var(--s2))" : "";
  for (const query of effectiveQueries) query.update(rem);
}
function effectiveWidthQuery(test) {
  const listeners = new Set();
  let last = test(effectiveRem());
  const query = {
    get matches() { return test(effectiveRem()); },
    addEventListener(type, listener) { if (type === "change") listeners.add(listener); },
    removeEventListener(type, listener) { listeners.delete(listener); },
    update(rem) {
      const matches = test(rem);
      if (matches === last) return;
      last = matches;
      for (const listener of listeners) listener({ matches });
    },
  };
  effectiveQueries.add(query);
  return query;
}
export const narrow = effectiveWidthQuery((rem) => rem <= 58);
// Wide enough for the third column: the reader docks as an inspector
// pane instead of covering the results it was opened from.
export const wide = effectiveWidthQuery((rem) => rem >= 80);
globalThis.addEventListener?.("resize", syncEffectiveWidth);
globalThis.visualViewport?.addEventListener("resize", syncEffectiveWidth);
matchMedia("(max-width: 58rem)").addEventListener("change", syncEffectiveWidth);
matchMedia("(min-width: 80rem)").addEventListener("change", syncEffectiveWidth);
if (typeof ResizeObserver !== "undefined" && typeof document !== "undefined")
  new ResizeObserver(syncEffectiveWidth).observe(document.documentElement);
syncEffectiveWidth();
export const plainClick = (event) => event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey;

export function makeButton(text, callback, className = "btn") {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.textContent = text;
  button.onclick = callback;
  return button;
}

export const dialogOrigins = new Map();
const originResolvers = new WeakMap();
// The element the browser itself refocuses when a dialog closes: the
// one focused when it was shown. That is not always where focus should
// land — the reader's return target moves with in-reader navigation,
// a peeked card differs from the clicked one — and the native restore
// cannot be re-aimed, only suppressed (see closeDialog). Recorded at
// show time so the close can tell whether native and intended
// landings coincide.
const nativeFocusTargets = new Map();
let toastTimer;

// A toast may carry one action (undoing a deletion). The action makes
// the toast interactive and keeps it up long enough to reach; a plain
// announcement stays pointer-transparent and brief.
export function announce(message, kind = "", action = null) {
  const toast = $("#toast");
  const open = [...dialogOrigins.keys()].findLast((dialog) => dialog.open);
  (open || document.body).append(toast);
  clearTimeout(toastTimer);
  toast.className = "toast" + (kind ? " " + kind : "") + (action ? " has-action" : "");
  toast.textContent = message;
  if (action) {
    const button = makeButton(action.label, () => {
      clearTimeout(toastTimer);
      toast.textContent = "";
      toast.className = "toast";
      action.run();
    }, "toast-action");
    toast.append(button);
  }
  toastTimer = setTimeout(() => { toast.textContent = ""; toast.className = "toast"; }, action ? 10000 : 3800);
}

function syncDialogOpenClass() {
  document.body.classList.toggle("dialog-open",
    $$("dialog").some((dialog) => dialog.open && dialog.matches(":modal")));
}

export function openDialog(dialog, origin = document.activeElement, resolveOrigin = null, { pane = false } = {}) {
  // Re-anchoring an already-open dialog (the reader pane beside the
  // results) updates where focus returns; only showing is skipped.
  if (origin) originResolvers.delete(origin);
  if (origin && resolveOrigin) originResolvers.set(origin, resolveOrigin);
  if (origin) dialogOrigins.set(dialog, origin);
  if (dialog.open) return;
  nativeFocusTargets.set(dialog, document.activeElement);
  // A pane dialog stays in the layout: results remain visible and
  // keyboard-operable beside it, and the page keeps scrolling.
  if (pane) dialog.show();
  else dialog.showModal();
  syncDialogOpenClass();
}

// Dialogs stack in open order (dialogOrigins insertion order; every
// dialog opens through openDialog). A modal dialog opened after this
// one sits above it; one opened before (comparison under the reader)
// stays below.
export function hasModalAbove(dialog) {
  const stack = [...dialogOrigins.keys()];
  return stack.slice(stack.indexOf(dialog) + 1)
    .some((above) => above.open && above.matches(":modal"));
}

// A modal opened before this one (comparison under the reader). A
// non-modal pane cannot sit above it — the modal's top layer covers
// and inerts everything outside itself — so a reader opened from
// comparison must itself be modal even on wide screens. A dialog
// that is not open yet stacks above every open modal.
export function hasModalBelow(dialog) {
  const stack = [...dialogOrigins.keys()];
  const index = dialog.open ? stack.indexOf(dialog) : -1;
  return stack.slice(0, index === -1 ? stack.length : index)
    .some((below) => below.open && below.matches(":modal"));
}

// Closing a dialog natively refocuses the element focused when it
// was shown, inside close(). When the intended landing differs (the
// reader returns to the last-read paper, not the first opened) that
// is a spurious first jump screen readers announce before the app's
// own restore jumps again. The native target cannot be re-aimed, but
// making it inert for the duration of close() makes the browser skip
// it with no focus event; the caller then lands focus once. No
// suppression when the native landing already is the intended one,
// the currently focused element (peek), inside the dialog, or the
// body — none produce a visible intermediate landing.
function suppressNativeFocusRestore(dialog, target) {
  const native = nativeFocusTargets.get(dialog);
  if (!native || native === target || native === document.activeElement ||
      native === document.body || !native.isConnected || dialog.contains(native) ||
      native.inert)
    return () => {};
  native.inert = true;
  return () => { native.inert = false; };
}

// Where focus should land when this dialog closes: the recorded
// origin, re-resolved if its element was re-rendered away. The body
// (deep link, nothing focused at open) and elements inside the dialog
// itself are not return targets.
function dialogReturnTarget(dialog, origin = dialogOrigins.get(dialog)) {
  if (!origin || origin === document.body || dialog.contains(origin)) return null;
  // A connected but hidden origin (the comparison's desktop title
  // after shrinking to its mobile layout) re-resolves to its visible
  // counterpart when a resolver knows one.
  if (origin.isConnected && origin.getClientRects().length) return origin;
  return originResolvers.get(origin)?.() || (origin.isConnected ? origin : null);
}

// Land focus on the dialog's return target now, scrolling it into
// view if needed; fall back to the view title when the target is
// gone, hidden, or disabled. Returns the element focus landed on, or
// null when neither could take it (e.g. inert behind another modal).
function focusDialogReturn(dialog, origin, getView) {
  const target = dialogReturnTarget(dialog, origin);
  if (target?.isConnected && target.getClientRects().length && !target.disabled) {
    if (document.activeElement !== target) target.focus({ preventScroll: true });
    if (document.activeElement === target) {
      // History traversal restores the scroll of the entry it lands
      // on, which is not always where the opener sits (peek, then
      // open another card). The opener must be visible, not just
      // focused; when it already is, leave the scroll untouched.
      const rect = target.getBoundingClientRect();
      if (rect.bottom < 0 || rect.top > innerHeight)
        target.scrollIntoView({ block: "nearest", behavior: "instant" });
      return target;
    }
  }
  const fallback = getView ? $(`#${getView()}-title`) : null;
  if (fallback && document.activeElement !== fallback)
    fallback.focus({ preventScroll: true });
  return fallback && document.activeElement === fallback ? fallback : null;
}

// Close a dialog landing focus exactly once, synchronously:
// suppress the native restore when it would land elsewhere, close,
// focus the return target in the same task. target: undefined lands
// on the recorded origin, an element lands there, null lands nowhere
// (the caller moves focus itself, e.g. author navigation).
export function closeDialog(dialog, { getView = null, target = undefined } = {}) {
  if (!dialog.open) return null;
  // A deferred restore (reader closing over a fragment entry, where
  // traversal itself would move focus) lands after traversal instead;
  // the native landing is still suppressed so it cannot jump first.
  const deferred = target === undefined && dialog.dataset.deferFocusRestore === "true";
  const intended = target === undefined ? dialogReturnTarget(dialog) : target;
  const release = suppressNativeFocusRestore(dialog, intended);
  dialog.close();
  release();
  if (target === null || deferred) return null;
  const landed = focusDialogReturn(dialog, intended ?? dialogOrigins.get(dialog), getView);
  if (landed) return landed;
  // The intended landing could not take focus (inert behind a modal
  // above, removed mid-close). The native target is the one landing
  // the browser would have made; make it ourselves rather than
  // leaving focus inside the closed dialog.
  const native = nativeFocusTargets.get(dialog);
  if (native?.isConnected && native !== document.body && !dialog.contains(native) &&
      native.getClientRects().length && !native.disabled) {
    native.focus({ preventScroll: true });
    if (document.activeElement === native) return native;
  }
  return null;
}

// A dialog's modality is fixed when it is shown, but the reader's form
// follows the current viewport: docked pane on wide screens, modal
// below. Crossing the breakpoint while it is open therefore re-shows
// it in the other mode. The close/reopen pair is synchronous, so the
// queued close event lands after the dialog is open again and the
// close handlers' already-open guard keeps the session (origin, note
// draft, history) intact; only scroll and focus need carrying over.
// Returns false when a modal dialog opened after this one sits above
// it: re-showing would leapfrog that dialog (and re-showing the one
// above instead would fire its close handlers), so the caller defers
// until it closes. A modal opened before this one (comparison under
// the reader) stays below, as it was when the reader opened.
export function setDialogPane(dialog, pane) {
  if (!dialog.open || dialog.matches(":modal") === !pane) return true;
  if (hasModalAbove(dialog)) return false;
  const scrollTop = dialog.scrollTop;
  const focus = document.activeElement;
  const focusInDialog = dialog.contains(focus);
  const selection = focusInDialog && typeof focus.selectionStart === "number"
    ? [focus.selectionStart, focus.selectionEnd] : null;
  // The close half of the pair would natively refocus the element
  // focused at first show — a focus jump out of the reader and back
  // within the conversion. Suppress it the same way closeDialog does;
  // the re-show then records the surviving focus as the native target.
  const release = suppressNativeFocusRestore(dialog, focusInDialog ? focus : null);
  dialog.close();
  release();
  nativeFocusTargets.set(dialog, document.activeElement);
  // Re-showing modal autofocuses the first focusable descendant;
  // point that at the carried focus so conversion does not jump
  // through the close button on its way back to the reading place.
  const autofocus = focusInDialog && focus !== dialog && !focus.hasAttribute("autofocus");
  if (autofocus) focus.setAttribute("autofocus", "");
  if (pane) dialog.show();
  else dialog.showModal();
  if (autofocus) focus.removeAttribute("autofocus");
  syncDialogOpenClass();
  if (focusInDialog && focus.isConnected) {
    focus.focus({ preventScroll: true });
    if (selection) {
      try { focus.setSelectionRange(selection[0], selection[1]); } catch { /* not a text field after all */ }
    }
  }
  dialog.scrollTop = scrollTop;
  return true;
}

// Re-assert the return target after the fact, unless focus has moved
// since the dialog closed. The normal close path lands focus
// synchronously (closeDialog); this remains for closes the app did
// not initiate through it and for the reader's history traversal,
// where the browser may move focus to a fragment target after the
// landing. Two frames let traversal and fragment-focus behavior
// settle, but frames can land arbitrarily late on a slow or throttled
// page, so the restore must compare against the focus at close time:
// anything else — including a deliberate move to the main landmark —
// is the user's, and stealing it back to the opener is the bug behind
// the intermittent CI Firefox help-shortcut failures. The reader's
// traversal passes no snapshot and forces: there the browser itself
// moved focus, and re-asserting the origin is the point.
export function restoreDialogFocus(dialog, origin, getView, focusAtClose = null, { force = false } = {}) {
  requestAnimationFrame(() => requestAnimationFrame(() => {
    if (dialogOrigins.size) return;
    const current = document.activeElement;
    const nativeFallback = !current || current === document.body ||
      current === dialog || current.matches?.(":disabled") || dialog.contains(current);
    if (!force) {
      if (focusAtClose) {
        if (!nativeFallback && current !== focusAtClose && current !== origin) return;
      } else if (!nativeFallback && current !== $("#main") && current !== origin) return;
    }
    focusDialogReturn(dialog, origin, getView);
  }));
}

export function installDialogControls(getView) {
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
      if (event.target.closest("[data-close]")?.closest("dialog") === dialog || (event.target === dialog && outside))
        closeDialog(dialog, { getView });
      outside = false;
    });
    // Esc on a modal dialog fires cancel, then the browser closes it
    // and natively refocuses the show-time element. Intercept so the
    // close lands focus once, on the return target, instead.
    dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      closeDialog(dialog, { getView });
    });
    dialog.addEventListener("close", () => {
      if (dialog.open) return;
      const origin = dialogOrigins.get(dialog);
      dialogOrigins.delete(dialog);
      nativeFocusTargets.delete(dialog);
      syncDialogOpenClass();
      const toast = $("#toast");
      if (toast.parentElement === dialog) {
        toast.textContent = "";
        document.body.append(toast);
      }
      const focus = document.activeElement;
      // closeDialog already landed focus synchronously; the deferred
      // restore below is only a safety net for a landing destroyed
      // right after close (Back traversal re-rendering the results
      // replaces the card focus landed on). It re-lands only if focus
      // was lost, never refocuses the landed element, and never
      // steals focus the user has moved.
      const nativeFallback = focus === $("#main") || focus === dialog || focus?.matches(":disabled");
      if (dialog.dataset.deferFocusRestore === "true") return;
      if (focus && focus !== document.body && !nativeFallback && focus !== origin &&
          focus !== dialogReturnTarget(dialog, origin) && !dialog.contains(focus)) return;
      restoreDialogFocus(dialog, origin, getView, focus);
    });
  });
}

export function scrollToView(element) {
  element.scrollIntoView({ block: "start", behavior: reducedMotion.matches ? "instant" : "smooth" });
}

export function enableLocalScroll(root) {
  for (const formula of $$(".katex", root)) {
    // A formula is a Tab stop only when it can actually be scrolled with
    // the keyboard: its own overflow-x must allow scrolling (expanded
    // abstract, reader, compare table) and its content must overflow.
    // A formula in a collapsed abstract is clipped by the abstract and
    // cannot be scrolled, so giving it a Tab stop only strands focus.
    const overflowX = getComputedStyle(formula).overflowX;
    const scrollable = (overflowX === "auto" || overflowX === "scroll") &&
      formula.clientWidth && formula.scrollWidth > formula.clientWidth + 1;
    if (!formula.closest("a") && scrollable) formula.tabIndex = 0;
    else formula.removeAttribute("tabindex");
  }
}

export const csvCell = (value) => '"' + String(value ?? "").replace(/"/g, '""') + '"';

export function download(name, value, type = "text/plain;charset=utf-8") {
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

export async function copyText(value, feedback) {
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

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
export const narrow = matchMedia("(max-width: 58rem)");
// Wide enough for the third column: the reader docks as an inspector
// pane instead of covering the results it was opened from.
export const wide = matchMedia("(min-width: 80rem)");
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
  dialog.close();
  if (pane) dialog.show();
  else dialog.showModal();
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

// Return focus to the element that opened the dialog, unless focus has
// moved since the dialog closed. Two frames let history traversal and
// browser fragment-focus behavior settle before applying the fallback,
// but frames can land arbitrarily late on a slow or throttled page, so
// the restore must compare against the focus at close time: anything
// else — including a deliberate move to the main landmark — is the
// user's, and stealing it back to the opener is the bug behind the
// intermittent CI Firefox help-shortcut failures. The reader's history
// traversal passes no snapshot: there the browser itself moves focus
// to the fragment target, and re-asserting the origin is the point.
export function restoreDialogFocus(dialog, origin, getView, focusAtClose = null, { force = false } = {}) {
  requestAnimationFrame(() => requestAnimationFrame(() => {
    if (dialogOrigins.size) return;
    const target = origin?.isConnected ? origin : (origin && originResolvers.get(origin)?.());
    const current = document.activeElement;
    const nativeFallback = !current || current === document.body ||
      current === dialog || current.matches?.(":disabled") || dialog.contains(current);
    // force: the reader's history traversal re-asserts its opener after
    // the browser's own close-time focus restore, which points at
    // whatever was focused when the pane first opened (a peeked card,
    // not necessarily the card the reader was finally opened from).
    if (!force) {
      if (focusAtClose) {
        if (!nativeFallback && current !== focusAtClose && current !== origin) return;
      } else if (!nativeFallback && current !== $("#main") && current !== origin) return;
    }
    if (target?.isConnected && target.getClientRects().length && !target.disabled) {
      target.focus({ preventScroll: true });
      // History traversal restores the scroll of the entry it lands on,
      // which is not always where the opener sits (peek, then open
      // another card). The opener must be visible, not just focused;
      // when it already is, leave the restored scroll untouched.
      const rect = target.getBoundingClientRect();
      if (rect.bottom < 0 || rect.top > innerHeight)
        target.scrollIntoView({ block: "nearest", behavior: "instant" });
    }
    else $(`#${getView()}-title`)?.focus({ preventScroll: true });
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
      if (event.target.closest("[data-close]")?.closest("dialog") === dialog || (event.target === dialog && outside)) dialog.close();
      outside = false;
    });
    dialog.addEventListener("close", () => {
      if (dialog.open) return;
      const origin = dialogOrigins.get(dialog);
      dialogOrigins.delete(dialog);
      syncDialogOpenClass();
      const toast = $("#toast");
      if (toast.parentElement === dialog) {
        toast.textContent = "";
        document.body.append(toast);
      }
      const focus = document.activeElement;
      const nativeFallback = focus === $("#main") || focus === dialog || focus?.matches(":disabled");
      if (dialog.dataset.deferFocusRestore === "true") return;
      if (focus && focus !== document.body && !nativeFallback && focus !== origin && !dialog.contains(focus)) return;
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

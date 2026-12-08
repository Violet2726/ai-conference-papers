import { createCorpus } from "../corpus.js";

// The worker owns the loaded papers, so a crash cannot be papered over by
// silently switching to the empty in-page corpus: the user would get zero
// results for a range the UI still claims is loaded. Instead the client
// restarts the worker once, replays the shard loads that had succeeded, and
// re-posts the requests that were in flight when it died. Only when that
// restart also fails does the caller hear about it (onWorkerFailure) and the
// page reload becomes the recovery path. A worker that never gets going is
// different: nothing is loaded yet, so the in-page engine takes over for the
// session — but it says so once (onWorkerFallback) instead of degrading
// silently.
export function connectCorpus({ workerUrl = new URL("../corpus.js", import.meta.url), onWorkerFailure = () => {}, onWorkerFallback = () => {}, onWorkerRecovered = () => {} } = {}) {
  // The in-page corpus is built only if the worker path actually needs it:
  // a page whose worker starts normally never pays for a second engine.
  let fallback;
  const getFallback = () => (fallback ??= createCorpus());
  const refreshError = () => new Error("检索进程中断，请刷新页面恢复已加载范围");
  let worker;
  try { worker = new Worker(workerUrl, { type: "module" }); }
  catch { onWorkerFallback(); return getFallback(); }

  let number = 0;
  let ready = false;
  let fallbackMode = false;
  let terminal = false;
  let restarts = 0;
  let restarting = null;
  let restartReject = null;
  let readyResolve = null;
  const pending = new Map();
  const loadedPayloads = new Map();

  function send(action, payload) {
    return new Promise((resolve, reject) => {
      const id = ++number;
      pending.set(id, { action, payload, resolve, reject });
      worker.postMessage({ id, action, payload });
    });
  }

  // Terminal state is reached once and only once: the worker is gone, the
  // restart budget is spent, and only a page reload can bring the loaded
  // range back. Every waiter hears the same refresh message.
  function failTerminal() {
    if (terminal) return;
    terminal = true;
    readyResolve = null;
    worker.terminate();
    onWorkerFailure();
    for (const request of pending.values()) request.reject(refreshError());
    pending.clear();
    if (restartReject) {
      const reject = restartReject;
      restartReject = null;
      restarting = null;
      reject(refreshError());
    }
  }

  function enterFallback(instance) {
    fallbackMode = true;
    instance.terminate();
    onWorkerFallback();
    const queued = [...pending.values()];
    pending.clear();
    (async () => {
      // Replay in order: a search must not run against the empty in-page
      // corpus before the load it was waiting on has landed.
      for (const request of queued) {
        try { request.resolve(await getFallback()(request.action, request.payload)); }
        catch (error) { request.reject(error); }
      }
    })();
  }

  function startRestart() {
    ready = false;
    let next;
    try { next = new Worker(workerUrl, { type: "module" }); }
    catch { failTerminal(); return; }
    worker = next;
    attach(next);
    restarting = new Promise((resolve, reject) => {
      restartReject = reject;
      readyResolve = async () => {
        try {
          for (const payload of loadedPayloads.values()) await send("load", payload);
          for (const [id, request] of pending) next.postMessage({ id, action: request.action, payload: request.payload });
          restarting = null;
          restartReject = null;
          readyResolve = null;
          onWorkerRecovered();
          resolve();
        } catch { failTerminal(); }
      };
    });
    // A failed restart may have no waiter: requests made before the crash
    // were sent directly, not chained on this promise. Mark the rejection
    // handled here; callers chained through the dispatcher still see it.
    restarting.catch(() => {});
  }

  function attach(instance) {
    instance.addEventListener("message", ({ data }) => {
      if (instance !== worker || fallbackMode || terminal) return;
      if (data.ready) {
        ready = true;
        const hook = readyResolve;
        readyResolve = null;
        if (hook) hook();
        return;
      }
      const request = pending.get(data.id);
      if (!request) return;
      pending.delete(data.id);
      if (data.error) {
        // The worker reports failures as { message, status }; rebuild the
        // Error with its status so the main thread sees the same failure the
        // in-page corpus would have thrown directly.
        const error = new Error(data.error.message);
        error.status = data.error.status ?? null;
        request.reject(error);
      } else {
        if (request.action === "load" && request.payload?.key) loadedPayloads.set(request.payload.key, request.payload);
        // An evicted edition must not come back: a later worker restart
        // replays loadedPayloads, and replaying the old payload would
        // resurrect the old revision under the new directory.
        if (request.action === "unload" && request.payload?.key) loadedPayloads.delete(request.payload.key);
        request.resolve(data.value);
      }
    });
    instance.addEventListener("error", (event) => {
      event.preventDefault();
      if (instance !== worker || terminal || fallbackMode) return;
      // A failure while a restart is already running means the new worker
      // died too; the budget is spent either way.
      if (restarting || !ready) {
        if (restarting) failTerminal();
        else enterFallback(instance);
        return;
      }
      if (restarts >= 1) { failTerminal(); return; }
      restarts++;
      instance.terminate();
      startRestart();
    });
  }
  attach(worker);

  return (action, payload) => {
    if (fallbackMode) return getFallback()(action, payload);
    if (terminal) return Promise.reject(refreshError());
    // While a restart is running, wait for it instead of failing the call:
    // the replayed loads land first, then this request goes to the new
    // worker. A failed restart rejects with the same refresh message.
    if (restarting) return restarting.then(() => send(action, payload));
    return send(action, payload);
  };
}

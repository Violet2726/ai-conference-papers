// The Services connection lifecycle: handshake, capability/readiness
// gating, and the generation + abort guard that keeps a superseded or
// disconnected attempt from ever becoming the live connection. The
// workbench closure owns the form UI and injects the HTTP client;
// this module owns the connection state alone, so the race rules are
// node-testable without DOM globals.
//
// Capabilities are granular: a service whose PDF engine is down still
// translates titles and abstracts (translations.title_abstract), and
// says so. Connection follows that split instead of treating overall
// readiness as all-or-nothing; /readyz is only required when the PDF
// path claims to be ready.
export function createServiceConnection({ requestJSON }) {
  let base = "";
  let token = "";
  let clientId = "";
  let capabilities = null;
  let connected = false;
  let generation = 0;
  let controller = null;

  function clear() {
    connected = false;
    base = "";
    token = "";
    clientId = "";
    capabilities = null;
  }

  function snapshot() {
    if (!connected || !controller || controller.signal.aborted) return null;
    return { base, token, clientId, capabilities, generation, controller };
  }

  function isCurrent(connection) {
    return Boolean(
      connection && connected && connection.generation === generation &&
      connection.controller === controller && !connection.controller.signal.aborted,
    );
  }

  function request(connection, path, options = {}) {
    return requestJSON(connection.base, path, {
      ...options,
      token: connection.token,
      signal: connection.controller.signal,
    });
  }

  // Returns { session, capabilities, connection } on success, null
  // when this attempt was superseded (a newer connect, a disconnect,
  // or pagehide) before it could become live, and throws the
  // handshake error otherwise. A failed attempt leaves no live
  // connection behind, including a previously healthy one: starting
  // a reconnect aborts the old connection's requests first.
  async function connect(nextBase, nextToken) {
    controller?.abort();
    const attempt = ++generation;
    const attemptController = new AbortController();
    controller = attemptController;
    clear();
    try {
      const nextCapabilities = await requestJSON(nextBase, "/v1/capabilities", {
        signal: attemptController.signal,
      });
      if (attempt !== generation) return null;
      const textAvailable = nextCapabilities.translations?.title_abstract === true;
      const pdfReady = nextCapabilities.translations?.full_pdf === true;
      if (!textAvailable && !pdfReady) {
        const checks = ["database", "engine", "worker", "assets"]
          .filter((name) => nextCapabilities.service?.[name] === false);
        throw new Error(`Services 尚未就绪${checks.length ? `（${checks.join("、")} 检查未通过）` : ""}。`);
      }
      if (pdfReady) {
        const readiness = await requestJSON(nextBase, "/readyz", {
          signal: attemptController.signal,
        });
        if (attempt !== generation) return null;
        if (readiness.status !== "ready") {
          throw new Error("Services 尚未就绪。请检查 PDF 引擎、数据源和清理任务状态。");
        }
      }
      const session = await requestJSON(nextBase, "/v1/session", {
        token: nextToken,
        signal: attemptController.signal,
      });
      if (attempt !== generation) return null;
      base = nextBase;
      token = nextToken;
      clientId = session.client_id;
      capabilities = nextCapabilities;
      connected = true;
      return { session, capabilities, connection: snapshot() };
    } catch (error) {
      if (attempt !== generation) return null;
      clear();
      attemptController.abort();
      if (controller === attemptController) controller = null;
      throw error;
    }
  }

  // Invalidates every outstanding snapshot and any handshake still in
  // flight: the generation bump is what stops a slow connect that
  // resolves after disconnect (or after pagehide into the back/forward
  // cache) from resurrecting a connection whose token was cleared.
  function disconnect() {
    generation++;
    controller?.abort();
    controller = null;
    clear();
  }

  return {
    connect,
    disconnect,
    snapshot,
    isCurrent,
    request,
    get connected() { return connected; },
    get capabilities() { return capabilities; },
    get base() { return base; },
    get clientId() { return clientId; },
    // PDF availability follows the granular capability split; before
    // connecting, the PDF section stays enabled so the form can be
    // prepared, and connecting applies the real answer.
    get pdfAvailable() {
      return !connected || capabilities?.translations?.full_pdf === true;
    },
  };
}

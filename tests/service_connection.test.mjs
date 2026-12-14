// Behavioural tests for the Services connection lifecycle
// (src/app/service-connection.js): granular capability gating, and
// the generation/abort guard that keeps a superseded, disconnected,
// or pagehide-invalidated handshake from becoming the live
// connection.
import { strict as assert } from "node:assert";
import test from "node:test";
import { createServiceConnection } from "../src/app/service-connection.js";

const caps = (translations, service = {}) => ({ translations, service });
const both = caps({ title_abstract: true, full_pdf: true });

function fakeClient(routes) {
  const calls = [];
  const requestJSON = async (base, path, options = {}) => {
    calls.push({ base, path, options });
    const route = routes[path];
    if (route instanceof Error) throw route;
    return typeof route === "function" ? route(options) : route;
  };
  return { calls, requestJSON };
}

const ready = {
  "/v1/capabilities": both,
  "/readyz": { status: "ready" },
  "/v1/session": { client_id: "client-1", label: "lab" },
};

test("connect handshakes capabilities, readiness, then session", async () => {
  const { calls, requestJSON } = fakeClient(ready);
  const link = createServiceConnection({ requestJSON });
  const result = await link.connect("https://svc.example", "tok");
  assert.equal(result.session.client_id, "client-1");
  assert.equal(link.connected, true);
  assert.equal(link.base, "https://svc.example");
  assert.equal(link.clientId, "client-1");
  assert.equal(link.pdfAvailable, true);
  assert.deepEqual(calls.map((call) => call.path),
    ["/v1/capabilities", "/readyz", "/v1/session"]);
  assert.equal(calls[2].options.token, "tok");
  const snapshot = link.snapshot();
  assert.equal(link.isCurrent(snapshot), true);
  await link.request(snapshot, "/v1/translations");
  assert.equal(calls[3].options.token, "tok");
  assert.equal(calls[3].options.signal, snapshot.controller.signal);
});

test("text-only service connects without the PDF readiness gate", async () => {
  const { calls, requestJSON } = fakeClient({
    ...ready,
    "/v1/capabilities": caps({ title_abstract: true, full_pdf: false }),
  });
  const link = createServiceConnection({ requestJSON });
  await link.connect("https://svc.example", "tok");
  assert.equal(link.connected, true);
  assert.equal(link.pdfAvailable, false);
  assert.deepEqual(calls.map((call) => call.path),
    ["/v1/capabilities", "/v1/session"]);
});

test("neither capability ready rejects and names failed checks", async () => {
  const { requestJSON } = fakeClient({
    ...ready,
    "/v1/capabilities": caps(
      { title_abstract: false, full_pdf: false },
      { database: true, engine: false, worker: false, assets: true },
    ),
  });
  const link = createServiceConnection({ requestJSON });
  await assert.rejects(link.connect("https://svc.example", "tok"),
    /Services 尚未就绪（engine、worker 检查未通过）/);
  assert.equal(link.connected, false);
  assert.equal(link.snapshot(), null);
  assert.equal(link.pdfAvailable, true); // form stays preparable
});

test("PDF claimed ready but readyz not ready rejects", async () => {
  const { requestJSON } = fakeClient({ ...ready, "/readyz": { status: "starting" } });
  const link = createServiceConnection({ requestJSON });
  await assert.rejects(link.connect("https://svc.example", "tok"), /尚未就绪/);
  assert.equal(link.connected, false);
  assert.equal(link.capabilities, null);
});

test("disconnect invalidates snapshots and aborts their signal", async () => {
  const { requestJSON } = fakeClient(ready);
  const link = createServiceConnection({ requestJSON });
  await link.connect("https://svc.example", "tok");
  const snapshot = link.snapshot();
  link.disconnect();
  assert.equal(link.connected, false);
  assert.equal(link.snapshot(), null);
  assert.equal(link.isCurrent(snapshot), false);
  assert.equal(snapshot.controller.signal.aborted, true);
});

test("a handshake resolving after disconnect never becomes live", async () => {
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const { requestJSON } = fakeClient({
    ...ready,
    "/v1/capabilities": async () => { await gate; return both; },
  });
  const link = createServiceConnection({ requestJSON });
  const attempt = link.connect("https://svc.example", "tok");
  link.disconnect(); // e.g. pagehide while connecting
  release();
  assert.equal(await attempt, null);
  assert.equal(link.connected, false);
  assert.equal(link.snapshot(), null);
});

test("a superseded attempt cannot overwrite the newer connection", async () => {
  let releaseFirst;
  const gate = new Promise((resolve) => { releaseFirst = resolve; });
  let capabilityCalls = 0;
  const { requestJSON } = fakeClient({
    ...ready,
    "/v1/capabilities": async () => {
      capabilityCalls++;
      if (capabilityCalls === 1) await gate;
      return both;
    },
    "/v1/session": (options) => ({
      client_id: options.token === "tok-a" ? "client-a" : "client-b",
      label: "lab",
    }),
  });
  const link = createServiceConnection({ requestJSON });
  const first = link.connect("https://a.example", "tok-a");
  const second = await link.connect("https://b.example", "tok-b");
  assert.equal(second.session.client_id, "client-b");
  releaseFirst();
  assert.equal(await first, null);
  assert.equal(link.base, "https://b.example");
  assert.equal(link.clientId, "client-b");
  assert.equal(link.isCurrent(second.connection), true);
});

test("failed reconnect leaves no live connection behind", async () => {
  const { requestJSON } = fakeClient(ready);
  const link = createServiceConnection({ requestJSON });
  await link.connect("https://svc.example", "tok");
  const snapshot = link.snapshot();
  const failing = createServiceConnection({
    requestJSON: async () => { throw new Error("down"); },
  });
  await assert.rejects(failing.connect("https://x.example", "tok"), /down/);
  assert.equal(failing.connected, false);
  // The healthy link is untouched by the other instance; reconnecting
  // the same link to a dead service clears it instead.
  const routes = { ...ready, "/v1/capabilities": new Error("down") };
  const dead = fakeClient(routes);
  const relink = createServiceConnection({ requestJSON: dead.requestJSON });
  await assert.rejects(relink.connect("https://svc.example", "tok"), /down/);
  assert.equal(relink.snapshot(), null);
  assert.equal(link.isCurrent(snapshot), true);
});

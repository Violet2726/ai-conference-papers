// Task card actions against Services: cancel, delete, and artifact
// download. Every result is applied only while the connection that
// issued it is still current, so a disconnect or reconnect mid-flight
// can never resurrect a task or save a file from the old identity.
// The workbench closure owns the DOM anchor download and the error
// surface; this module owns the request rules, node-testable alone.
import { ApiError, NetworkFailure } from "./translation-service.js";

// The card was showing state the service no longer holds (artifact
// expired or pruned, task deleted): resync the card from the service
// record instead of leaving a dead download button behind.
const STALE_CARD_CODES = new Set([
  "TASK_NOT_FOUND", "ARTIFACT_EXPIRED", "ARTIFACT_NOT_FOUND", "ARTIFACT_NOT_READY",
]);

export function createTaskActions({
  link, board, onError, fetchImpl, saveBlob,
}) {
  async function resync(id, connection) {
    try {
      board.store(await link.request(
        connection, `/v1/translations/${encodeURIComponent(id)}`,
      ), connection);
    } catch (error) {
      if (error?.code === "TASK_NOT_FOUND" && link.isCurrent(connection)) {
        board.remove(id);
      }
    }
  }

  async function cancelTask(id) {
    const task = board.get(id);
    const connection = link.snapshot();
    if (!task || !connection) return;
    try {
      board.store(await link.request(
        connection, `/v1/translations/${encodeURIComponent(id)}/cancel`,
        { method: "POST" },
      ), connection);
    } catch (error) {
      if (!link.isCurrent(connection)) return;
      if (error?.code === "TASK_NOT_FOUND") board.remove(id);
      onError(error);
    }
  }

  async function deleteTask(id) {
    const connection = link.snapshot();
    if (!connection) return;
    try {
      await link.request(connection, `/v1/translations/${encodeURIComponent(id)}`, {
        method: "DELETE",
      });
      if (!link.isCurrent(connection)) return;
      board.remove(id);
    } catch (error) {
      if (!link.isCurrent(connection)) return;
      // Already gone is the state delete was asked for; the card
      // must not outlive it.
      if (error?.code === "TASK_NOT_FOUND") board.remove(id);
      onError(error);
    }
  }

  async function downloadTask(id, kind) {
    const connection = link.snapshot();
    if (!connection) return;
    try {
      const response = await fetchImpl(
        `${connection.base}/v1/translations/${encodeURIComponent(id)}/artifacts/${encodeURIComponent(kind)}`,
        { headers: { Authorization: `Bearer ${connection.token}` }, signal: connection.controller.signal, cache: "no-store" },
      );
      if (!link.isCurrent(connection)) return;
      if (!response.ok) {
        let value = null;
        try { value = await response.json(); } catch {}
        throw new ApiError(value?.error?.code || `HTTP_${response.status}`, value?.error?.message || "PDF 下载失败。", response.status, value?.usage);
      }
      const blob = await response.blob();
      if (!link.isCurrent(connection)) return;
      saveBlob(blob, board.artifactFilename(board.get(id) || {}, kind));
    } catch (error) {
      if (!link.isCurrent(connection)) return;
      if (STALE_CARD_CODES.has(error?.code)) await resync(id, connection);
      if (!link.isCurrent(connection)) return;
      // Raw fetch failures ("Failed to fetch") are browser internals,
      // not user information; name the actual problem.
      onError(error instanceof ApiError ? error
        : new NetworkFailure("下载中断，未能从服务取得 PDF。请检查连接后重试。"));
    }
  }

  return Object.freeze({ cancelTask, deleteTask, downloadTask });
}

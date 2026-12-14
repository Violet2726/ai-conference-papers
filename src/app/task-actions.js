// Task card actions against Services: cancel, delete, and artifact
// download. Every result is applied only while the connection that
// issued it is still current, so a disconnect or reconnect mid-flight
// can never resurrect a task or save a file from the old identity.
// The workbench closure owns the DOM anchor download and the error
// surface; this module owns the request rules, node-testable alone.
export function createTaskActions({
  link, board, ApiError, onError, fetchImpl, saveBlob,
}) {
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
      if (link.isCurrent(connection)) onError(error);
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
      if (link.isCurrent(connection)) onError(error);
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
      if (link.isCurrent(connection)) onError(error);
    }
  }

  return Object.freeze({ cancelTask, deleteTask, downloadTask });
}

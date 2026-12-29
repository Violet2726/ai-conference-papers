// Only public, build-hashed modules may be retried here. Never repeat an
// application request or discard a reader's unsaved work by reloading the tab.
export async function loadModule<T>(load: () => Promise<T>) {
  try {
    return await load()
  } catch (error) {
    if (!navigator.onLine) throw error
    await new Promise((done) => setTimeout(done, 220))
    return load()
  }
}

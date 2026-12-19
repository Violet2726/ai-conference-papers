"""Frontend Exports real-data browser scenarios."""
from .frontend_support import *

def export_and_tabs(browser, url):
    context = fixture_context(browser, )
    first = context.new_page()
    second = context.new_page()
    open_site(first, url)
    open_site(second, url)
    first.locator("#start-load").click()
    wait_rows(first)
    second.locator("#start-load").click()
    wait_rows(second)
    ids = first.locator("#results .card").evaluate_all("(rows) => rows.slice(0, 2).map(row => row.dataset.id)")
    # Hold the cross-tab lock until both updates have been queued.
    first.evaluate("""() => { window.releaseListLock = null;
      void navigator.locks.request('acp-reading-list-v1', () => new Promise(resolve => { window.releaseListLock = resolve; }));
    }""")
    first.wait_for_function("() => !!window.releaseListLock")
    for page in (first, second):
        page.evaluate("""() => {
          const request = navigator.locks.request.bind(navigator.locks);
          window.__listUpdateRequests = 0;
          window.__listLockTrace = [];
          const nativeSet = Storage.prototype.setItem;
          Storage.prototype.setItem = function (name, value) {
            if (name === 'acp-reading-list-v1') window.__listLockTrace.push({phase:'write', ids:JSON.parse(value).map(p=>p.id)});
            return nativeSet.call(this, name, value);
          };
          window.addEventListener('storage', event => {
            if (event.key === 'acp-reading-list-v1') window.__listLockTrace.push({phase:'storage', ids:JSON.parse(event.newValue || '[]').map(p=>p.id)});
          });
          navigator.locks.request = (name, ...args) => {
            if (name === 'acp-reading-list-v1') {
              window.__listUpdateRequests++;
              const callback = args[0];
              args[0] = async (...values) => {
                window.__listLockTrace.push({phase:'acquired', ids:JSON.parse(localStorage.getItem(name) || '[]').map(p=>p.id)});
                try { return await callback(...values); }
                finally { window.__listLockTrace.push({phase:'released', ids:JSON.parse(localStorage.getItem(name) || '[]').map(p=>p.id)}); }
              };
            }
            return request(name, ...args);
          };
        }""")
    first.locator("#results [data-list]").first.click()
    second.locator(f'#results [data-list="{ids[1]}"]').click()
    first.wait_for_function("() => window.__listUpdateRequests === 1")
    second.wait_for_function("() => window.__listUpdateRequests === 1")
    first.evaluate("releaseListLock()")
    try:
        first.wait_for_function("(ids) => ids.every(id => JSON.parse(localStorage.getItem('acp-reading-list-v1') || '[]').some(p => p.id === id))", arg=ids)
    except Exception:
        print("Cross-tab list state", first.evaluate("() => ({ids:[...readingList.keys()],raw:localStorage.getItem('acp-reading-list-v1')})"),
              second.evaluate("() => ({ids:[...readingList.keys()],raw:localStorage.getItem('acp-reading-list-v1')})"), ids, flush=True)
        print("Cross-tab lock trace", first.evaluate("() => __listLockTrace"), second.evaluate("() => __listLockTrace"), flush=True)
        raise
    for kind in ("json", "csv", "bib", "ris", "md"):
        first.locator("#results-menu summary").click()
        first.locator("#export-results-btn").click()
        first.locator("#export-kind").select_option(kind)
        _, content = download(first, first.locator("#export-download"))
        if kind == "json":
            assert len(json.loads(content)) == SHARD_COUNT
        elif kind == "csv":
            assert len(list(csv.reader(io.StringIO(content)))) == SHARD_COUNT + 1
        else:
            marker = {"bib": "@inproceedings{", "ris": "TY  - CONF", "md": "## "}[kind]
            assert content.count(marker) == SHARD_COUNT
    context.close()

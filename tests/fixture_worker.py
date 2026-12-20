"""Worker browser acceptance scenarios."""
from .fixture_support import *

def check_failed_worker_restart(browser, url):
    # A worker crash after loading heals in place: the client restarts the
    # worker, replays the loaded shard, and re-posts the search — no reload,
    # no retry button. The reading list, pager, reader and export must all
    # still work on the recovered range.
    rows = ROWS + RECOVERY_ROWS
    context = fixture_context(browser, viewport={"width": 390, "height": 844}, has_touch=True)
    route_fixture(context, RECOVERY_MANIFEST, rows)
    context.add_init_script("""(() => {
      const NativeWorker = window.Worker;
      window.Worker = class extends NativeWorker {
        postMessage(data) {
          if (data.action === 'search' && data.payload.filters.q === 'recovery' &&
              !sessionStorage.getItem('worker-failed-once')) {
            sessionStorage.setItem('worker-failed-once', '1');
            setTimeout(() => this.dispatchEvent(new ErrorEvent('error', {message:'fixture worker terminated'})), 20);
          } else super.postMessage(data);
        }
      };
    })();""")
    page = context.new_page()
    page.goto(url)
    page.evaluate("localStorage.setItem('acp-remember-range-v1','off')")
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && lastPage.total === 31")
    page.locator("#results .card [data-list]").first.click()
    saved_id = page.locator("#results .card").first.get_attribute("data-id")
    page.locator("#top-search").fill("recovery")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => typeof successfulSearch !== 'undefined' && successfulSearch?.filters.q === 'recovery' && lastPage.total === 25 && !batch && document.querySelector('#toast')?.textContent.includes('已自动恢复')", timeout=20000)
    expect(page.locator("#retry-search")).to_be_hidden()
    assert page.evaluate("corpusInstanceFailed") == False
    assert page.evaluate("loaded.size") == 1
    assert page.evaluate("localStorage.getItem('acp-remember-range-v1')") == "off"
    assert page.evaluate("(id) => readingList.has(id)", saved_id)
    expect(page.locator("#pager-bottom")).to_be_visible()
    page.locator("#pager-bottom button").last.click()
    page.wait_for_function("() => lastPage.page === 2 && lastPage.total === 25")
    assert page.locator("#results .card").count() == 5
    # Opening the first card then reading the next one makes the second
    # card the last-read paper: closing lands focus on it, not back on
    # the originating card.
    last_read_id = page.locator("#results .card").nth(1).get_attribute("data-id")
    page.locator("#results .card [data-detail]").first.click()
    page.wait_for_function("() => document.querySelector('#paper-title')?.textContent.includes('Recovery Search Target')")
    page.locator("#modal-next").click()
    page.wait_for_function("() => document.querySelector('#paper-title')?.textContent.includes('Recovery Search Target') && readerNeighbors.previous")
    page.locator("#modal-close").click()
    page.wait_for_function("() => !document.querySelector('#modal').open && !location.hash && state.page === 2")
    page.wait_for_function(
        "(id) => document.activeElement.closest('#results .card')?.dataset.id === id",
        arg=last_read_id)
    # Focus must settle on the last-read card, not bounce afterwards.
    page.wait_for_timeout(400)
    assert page.evaluate(
        "document.activeElement.closest('#results .card')?.dataset.id") == last_read_id

    page.locator("#results .card .author-link").first.focus()
    page.locator("#results .card .author-link").first.press("Enter")
    page.wait_for_function("() => lastPage.page === 1 && lastPage.total === 25 && !document.querySelector('#results .card').dataset.id.includes('recovery24')")
    assert page.evaluate("document.activeElement.id") == "search-title"
    page.locator("#results-menu summary").click()
    page.locator("#export-results-btn").click()
    page.locator("#export-kind").select_option("json")
    with page.expect_download() as result:
        page.locator("#export-download").click()
    exported = json.loads(result.value.path().read_text(encoding="utf-8"))
    assert len(exported) == 25
    context.close()

def check_search_failure_shows_reason(browser, url):
    # A search killed by a worker crash must name the failure instead of a
    # bare "检索失败，请重试。" — the reason is what tells the user the search
    # process died and the retry button must reload to recover it. The crash
    # is staged twice: the first crash is healed by the automatic restart,
    # the replayed search crashes the new worker too, so the restart budget
    # is spent and the terminal reload path is what the user sees. The third
    # attempt, after the reload, succeeds.
    rows = ROWS + RECOVERY_ROWS
    context = fixture_context(browser, viewport={"width": 390, "height": 844}, has_touch=True)
    route_fixture(context, RECOVERY_MANIFEST, rows)
    context.add_init_script("""(() => {
      const NativeWorker = window.Worker;
      window.Worker = class extends NativeWorker {
        postMessage(data) {
          const crashes = Number(sessionStorage.getItem('worker-crash-count') || '0');
          if (data.action === 'search' && data.payload.filters.q === 'recovery' && crashes < 2) {
            sessionStorage.setItem('worker-crash-count', String(crashes + 1));
            setTimeout(() => this.dispatchEvent(new ErrorEvent('error', {message:'fixture worker terminated'})), 20);
          } else super.postMessage(data);
        }
      };
    })();""")
    page = context.new_page()
    page.goto(url)
    page.evaluate("localStorage.setItem('acp-remember-range-v1','off')")
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && lastPage.total === 31")
    page.locator("#top-search").fill("recovery")
    page.locator("#top-search").press("Enter")
    expect(page.locator("#retry-search")).to_be_visible()
    expect(page.locator("#retry-search")).to_have_text("重新加载并恢复检索")
    expect(page.locator("#result-count")).to_contain_text("检索失败：检索进程中断，请刷新页面恢复已加载范围。")
    assert page.evaluate("failedSearchCapture?.error") == "检索进程中断，请刷新页面恢复已加载范围"
    assert page.evaluate("failedSearchCapture?.scopeKeys.join(',')") == "neurips/2026"
    page.locator("#retry-search").click()
    page.wait_for_function("() => typeof successfulSearch !== 'undefined' && successfulSearch?.filters.q === 'recovery' && lastPage.total === 25 && !batch", timeout=20000)
    context.close()
    print("PASS a failed search names its cause and the recorded capture keeps it")

def check_worker_main_thread_fallback(browser, url):
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_fixture(context)
    context.add_init_script("window.Worker = class { constructor() { throw new Error('Worker unavailable'); } };")
    page = context.new_page()
    page.goto(url)
    # The fallback is no longer silent: starting without a worker announces
    # the in-page engine once, before any loading begins.
    expect(page.locator("#toast")).to_contain_text("浏览器无法启动检索进程，已改用页面内检索。")
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && lastPage.total === 6")
    page.locator("#top-search").fill("multi-agent debate")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => !batch && successfulSearch?.filters.q === 'multi-agent debate' && lastPage.total === 3")
    # Same field-weight tier, refined within the tier: fixture0's title
    # is the exact phrase "Multi-Agent Debate …", fixture5 carries the
    # phrase inside a long title, fixture1 only scatters the terms.
    # The in-page engine must reproduce the worker's order exactly.
    expected = ["neurips-2026-fixture0", "neurips-2026-fixture5", "neurips-2026-fixture1"]
    assert page.locator("#results .card").evaluate_all("rows => rows.map(row => row.dataset.id)") == expected
    page.locator("#results [data-detail]").first.click()
    expect(page.locator("#paper-title")).to_contain_text("Multi-Agent Debate")
    page.keyboard.press("Escape")
    page.locator("#results-menu summary").click()
    page.locator("#export-results-btn").click()
    page.locator("#export-kind").select_option("json")
    with page.expect_download() as result:
        page.locator("#export-download").click()
    exported = json.loads(result.value.path().read_text(encoding="utf-8"))
    assert [paper["id"] for paper in exported] == expected
    context.close()
    print("PASS in-page corpus fallback preserves search, reading and export results")

def check_worker_failure_restores_full_scope(browser, url):
    # A worker crash mid-search heals in place: the restart replays the
    # loaded NeurIPS shard and re-posts the held ICML load (the wrapper
    # lets it through the second time), so both originally intended editions
    # are restored with no reload and no retry button.
    context = fixture_context(browser, viewport={"width":390,"height":844}, has_touch=True)
    route_fixture(context)
    context.add_init_script("""(() => {
      const NativeWorker = window.Worker;
      window.Worker = class extends NativeWorker {
        postMessage(request) {
          if (request.action === 'load' && request.payload.key === 'icml/2025' &&
              sessionStorage.getItem('held-icml-once') !== '1') {
            sessionStorage.setItem('held-icml-once', '1');
            window.__releaseICML = () => NativeWorker.prototype.postMessage.call(this, request);
            return;
          }
          if (request.action === 'search' && request.payload.filters.q === 'crash' &&
              sessionStorage.getItem('worker-crashed-once') !== '1') {
            sessionStorage.setItem('worker-crashed-once', '1');
            setTimeout(() => this.dispatchEvent(new ErrorEvent('error', {message:'fixture worker terminated'})), 20);
            return;
          }
          NativeWorker.prototype.postMessage.call(this, request);
        }
      };
    })();""")
    page = context.new_page()
    page.goto(url + "?q=multi&scope=neurips%2F2026%2Cicml%2F2025")
    page.wait_for_function("() => window.__releaseICML && successfulSearch?.keys.join(',') === 'neurips/2026' && lastPage.total === 3")
    page.locator("#top-search").fill("crash")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => !batch && loaded.size === 2 && successfulSearch?.filters.q === 'crash' && successfulSearch.scopeKeys.join(',') === 'neurips/2026,icml/2025' && document.querySelector('#toast')?.textContent.includes('已自动恢复')", timeout=20_000)
    expect(page.locator("#retry-search")).to_be_hidden()
    assert page.evaluate("corpusInstanceFailed") == False
    assert parse_qs(urlparse(page.url).query)["scope"] == ["neurips/2026,icml/2025"]
    page.locator("#top-search").fill("multi")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch?.filters.q === 'multi' && lastPage.total === 4")
    assert set(page.locator("#results .card").evaluate_all("rows=>rows.map(row=>row.dataset.id)")) == {
        "neurips-2026-fixture0", "neurips-2026-fixture1", "neurips-2026-fixture5", "icml-2025-fixture"
    }
    context.close()
    print("PASS failed Worker recovery restores all originally intended editions")

def check_fixture_worker_failure_export_flow(browser, url):
    context2 = fixture_context(browser, )
    route_fixture(context2)
    context2.add_init_script("""(() => {
      const NativeWorker = window.Worker;
      window.__slowCompleted = false;
      window.Worker = class extends NativeWorker {
        constructor(...args) {
          super(...args);
          this.slowId = null;
          this.addEventListener('message', event => {
            if (event.data.id === this.slowId) window.__slowCompleted = true;
          });
        }
        postMessage(data) {
          if (data.action === 'search' && data.payload.filters.q === 'failure' && !this.failedOnce) {
            this.failedOnce = true;
            setTimeout(() => this.dispatchEvent(new MessageEvent('message', {data: {id: data.id, error: {message: 'fixture failure', status: null}}})), 20);
          } else if (data.action === 'search' && data.payload.filters.q === 'slow') {
            this.slowId = data.id;
            setTimeout(() => super.postMessage(data), 300);
          } else if (data.action === 'load' && data.payload.key === 'acl/2024') {
            setTimeout(() => super.postMessage(data), 1500);
          } else if (data.action === 'search' && data.payload.filters.q === 'gpt' && data.payload.keys.length > 1) {
            setTimeout(() => super.postMessage(data), 1200);
          } else if (data.action === 'export-batch') {
            setTimeout(() => super.postMessage(data), 300);
          } else super.postMessage(data);
        }
      };
    })();""")
    failure = context2.new_page()
    failure.goto(url)
    expect(failure.locator("#start-load")).to_be_enabled()
    failure.locator("#start-load").click()
    failure.wait_for_function("() => lastPage.total === 6")
    failure.locator("#top-search").fill("gpt")
    failure.locator("#top-search").press("Enter")
    failure.wait_for_function("() => lastPage.q === 'gpt' && lastPage.total === 1")
    failure.locator("#top-search").fill("failure")
    failure.locator("#top-search").press("Enter")
    expect(failure.locator("#retry-search")).to_be_visible()
    expect(failure.locator("#result-count")).to_contain_text("检索失败：fixture failure。")
    expect(failure.locator("#results .card")).to_have_count(0)
    assert failure.evaluate("lastPage.total === 0 && lastPage.q === 'failure'")
    assert failure.locator("#export-results-btn").is_disabled()
    failure.locator("#retry-search").click()
    failure.wait_for_function("() => successfulSearch?.filters.q === 'failure'")
    expect(failure.locator("#retry-search")).to_be_hidden()
    failure.locator("#top-search").fill("slow")
    failure.locator("#top-search").press("Enter")
    failure.locator("#top-search").fill("gpt")
    failure.locator("#top-search").press("Enter")
    failure.wait_for_function("() => lastPage.q === 'gpt' && lastPage.total === 1")
    failure.wait_for_function("() => window.__slowCompleted")
    assert failure.evaluate("lastPage.q") == "gpt"
    original_ids = failure.locator("#results .card").evaluate_all("rows => rows.map(row => row.dataset.id)")
    original_scroll = failure.evaluate("scrollY")
    failure.locator("#result-scope").click()
    failure.locator("#load-all-btn").click()
    failure.keyboard.press("Escape")
    expect(failure.locator("#scope-dialog")).to_be_hidden()
    failure.wait_for_function("() => document.activeElement.matches('button.result-scope')")
    failure.wait_for_function("() => !document.querySelector('#result-stale').hidden")
    assert failure.locator("#results .card").count() == 1
    assert failure.locator("#results .card").evaluate_all("rows => rows.map(row => row.dataset.id)") == original_ids
    assert abs(failure.evaluate("scrollY") - original_scroll) < 2
    assert failure.locator("#export-results-btn").is_disabled()
    expect(failure.locator("#result-stale")).to_contain_text("NeurIPS 2026")
    failure.locator("#results [data-detail]").first.click()
    expect(failure.locator("#paper-title")).to_contain_text("GPT-4")
    assert failure.evaluate("readerSearch?.keys.join(',') === 'neurips/2026'")
    failure.keyboard.press("Escape")
    failure.wait_for_function("() => !document.querySelector('#modal').open")
    failure.wait_for_function("() => !batch && loaded.size === 3", timeout=15000)
    failure.wait_for_function("() => successfulSearch?.filters.q === 'gpt' && successfulSearch.keys.length === 3", timeout=15000)
    failure.evaluate("sharedKeys = new Set(['neurips/2026']); updateScope(); requestSearch({reset: false})")
    failure.wait_for_function("() => lastPage.q === 'gpt' && lastPage.total === 1 && successfulSearch !== null")
    failure.locator("#results-menu summary").click()
    failure.locator("#export-results-btn").click()
    failure.locator("#export-kind").select_option("json")
    with failure.expect_download() as result:
        failure.locator("#export-download").click()
        failure.evaluate("sharedKeys = new Set(['icml/2025']); updateScope(); submitQuery('multi')")
    exported = json.loads(result.value.path().read_text(encoding="utf-8"))
    assert len(exported) == 1 and exported[0]["title"] == "GPT-4 and Müller ﬁ"
    context2.close()


def check_search_skeleton_rows(browser, url):
    # A slow search shows five skeleton rows shaped like real result cards,
    # and results replacing them do not move the header above them: the
    # skeleton rows reuse .card geometry, so each row's padding, separators
    # and line boxes must measure the same as a real card's.
    context = fixture_context(browser)
    route_fixture(context)
    context.add_init_script("""(() => {
      const NativeWorker = window.Worker;
      window.Worker = class extends NativeWorker {
        postMessage(data) {
          // Hold the 'slow' search long enough to observe the skeleton: the
          // skeleton timer fires at 220 ms, so a 1200 ms delay leaves a
          // comfortable observation window before the search completes.
          if (data.action === 'search' && data.payload.filters.q === 'slow') {
            setTimeout(() => super.postMessage(data), 1200);
          } else super.postMessage(data);
        }
      };
    })();""")
    page = context.new_page()
    page.goto(url)
    expect(page.locator("#start-load")).to_be_enabled()
    page.locator("#start-load").click()
    page.wait_for_function("() => lastPage.total === 6")
    page.locator("#top-search").fill("slow")
    page.locator("#top-search").press("Enter")
    page.locator("#search-skeleton").wait_for(state="visible", timeout=5000)
    skeleton = page.locator("#search-skeleton")
    assert skeleton.locator(".skeleton-row").count() == 5
    for row in skeleton.locator(".skeleton-row").all():
        assert "card" in (row.get_attribute("class") or "")
        assert row.locator(":scope > span, :scope > div").count() == 6
        assert row.locator(".skeleton-actions span").count() == 2
    measured = page.evaluate("""() => {
      const row = document.querySelector('#search-skeleton .skeleton-row');
      const cs = getComputedStyle(row);
      const segment = (selector) => {
        const el = row.querySelector(selector);
        return el ? el.offsetHeight : null;
      };
      return {
        height: row.offsetHeight,
        paddingTop: cs.paddingTop, paddingBottom: cs.paddingBottom,
        borderBottom: cs.borderBottomWidth,
        title: segment('.skeleton-title'), authors: segment('.skeleton-authors'),
        meta: segment('.skeleton-meta'), abstract: segment('.skeleton-abstract'),
        actions: row.querySelector('.skeleton-actions').offsetHeight,
        rowTop: row.getBoundingClientRect().top,
        countTop: document.querySelector('#result-count').getBoundingClientRect().top,
      };
    }""")
    page.wait_for_function("() => lastPage.q === 'slow' && lastPage.total === 0")
    expect(page.locator("#search-skeleton")).to_be_hidden()
    # 'multi' matches 3 of the 6 NeurIPS rows (rows 0, 1, 5 — "multiple" in
    # row 2 does not prefix-match); fixture0's title is single-line and its
    # abstract is long, so its line boxes must match the skeleton row's
    # segment for segment.
    page.locator("#top-search").fill("multi")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => lastPage.q === 'multi' && lastPage.total === 3")
    card = page.evaluate("""() => {
      const card = document.querySelector('#results .card[data-id="neurips-2026-fixture0"]');
      const first = document.querySelector('#results .card');
      const cs = getComputedStyle(card);
      return {
        height: card.offsetHeight,
        paddingTop: cs.paddingTop, paddingBottom: cs.paddingBottom,
        borderBottom: cs.borderBottomWidth,
        title: card.querySelector('.paper-title').offsetHeight,
        authors: card.querySelector('.authors').offsetHeight,
        meta: card.querySelector('.paper-meta').offsetHeight,
        abstract: card.querySelector('.paper-abstract').offsetHeight,
        actions: card.querySelector('.card-actions').offsetHeight,
        cardTop: first.getBoundingClientRect().top,
        countTop: document.querySelector('#result-count').getBoundingClientRect().top,
      };
    }""")
    assert measured["paddingTop"] == card["paddingTop"]
    assert measured["paddingBottom"] == card["paddingBottom"]
    assert measured["borderBottom"] == card["borderBottom"]
    for key in ("title", "authors", "meta", "actions"):
        assert abs(measured[key] - card[key]) <= 1, (key, measured[key], card[key])
    # The abstract is clamped to two lines in the card; the skeleton shows
    # two lines, so the card's abstract block is twice one skeleton span —
    # fixture0's abstract is long, so both are two lines.
    assert abs(measured["abstract"] * 2 - card["abstract"]) <= 1
    assert abs(measured["height"] - card["height"]) <= 2, (measured["height"], card["height"])
    # Replacing the skeleton with results must not move the header, and the
    # first card must start where the first skeleton row started.
    assert abs(measured["countTop"] - card["countTop"]) <= 1
    assert abs(measured["rowTop"] - card["cardTop"]) <= 1
    context.close()

"""Fixture Loading browser acceptance scenarios."""
from .fixture_support import *

def check_unavailable_scope(browser, url):
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_fixture(context)
    context.add_init_script("""window.__clipboardText='';
      Object.defineProperty(navigator,'clipboard',{configurable:true,value:{
        writeText:async value=>{window.__clipboardText=value},readText:async()=>window.__clipboardText
      }});""")
    page = context.new_page()
    page.goto(url + "?q=Retrieval&scope=acl%2F2024%2Cneurips%2F2099")
    page.wait_for_function("() => document.querySelector('#results .card')?.dataset.id === 'acl-2024-fixture'")
    assert page.evaluate("successfulSearch?.filters.q === 'Retrieval' && lastPage.total === 1")
    expect(page.locator("#result-count")).to_contain_text("已检索 1/2 届 · 1 篇结果 · 1 届未收录")
    assert page.locator("#export-results-btn").is_disabled()
    expect(page.locator("#result-scope")).to_contain_text("NeurIPS 2099")

    page.locator("#results-menu summary").click()
    page.locator("#share-search-btn").click()
    page.wait_for_function("() => !!window.__clipboardText")
    shared = page.evaluate("window.__clipboardText")
    query = parse_qs(urlparse(shared).query)
    assert query["scope"] == ["acl/2024,neurips/2099"] and query["q"] == ["Retrieval"]
    target_context = fixture_context(browser, )
    route_fixture(target_context)
    target = target_context.new_page()
    target.goto(shared)
    target.wait_for_function("() => !batch && successfulSearch?.filters.q === 'Retrieval' && lastPage.total === 1")
    assert target.evaluate("[...sharedKeys].join(',')") == "acl/2024,neurips/2099"
    target_context.close()

    page.locator("#result-scope").click()
    expect(page.locator("#scope-dialog")).to_be_visible()
    expect(page.locator("#scope-intent")).to_contain_text("NeurIPS 2099 未收录")
    page.locator("#scope-intent").get_by_role("button", name="移除未收录项，继续使用 ACL 2024").click()
    page.wait_for_function("() => successfulSearch?.scopeKeys.join(',') === 'acl/2024' && lastPage.total === 1")
    assert page.evaluate("new URL(location.href).searchParams.get('scope') === 'acl/2024'")
    assert page.locator("#export-results-btn").is_enabled()
    page.locator("#results-menu summary").click()
    page.locator("#export-results-btn").click()
    page.locator("#export-kind").select_option("json")
    with page.expect_download() as result:
        page.locator("#export-download").click()
    assert [paper["id"] for paper in json.loads(result.value.path().read_text(encoding="utf-8"))] == ["acl-2024-fixture"]
    context.close()

    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_fixture(context)
    page = context.new_page()
    page.goto(url + "?q=GPT&scope=neurips%2F2099")
    expect(page.locator("#result-count")).to_contain_text("NeurIPS 2099 未收录")
    assert page.locator("#export-results-btn").is_disabled()
    page.locator("#result-scope").click()
    expect(page.locator("#scope-intent")).to_contain_text("改用 NeurIPS 2026")
    page.locator("#scope-intent").get_by_role("button", name="改用 NeurIPS 2026").click()
    page.wait_for_function("() => !batch && successfulSearch?.scopeKeys.join(',') === 'neurips/2026' && lastPage.total === 1")
    assert page.evaluate("state.q === 'GPT' && new URL(location.href).searchParams.get('scope') === 'neurips/2026'")
    context.close()

    context = fixture_context(browser, )
    route_fixture(context)
    page = context.new_page()
    page.goto(url + "?q=GPT&venue=NeurIPS&year=2099")
    expect(page.locator("#result-count")).to_contain_text("NeurIPS 2099 未收录")
    assert page.locator("#export-results-btn").is_disabled()
    page.locator("#result-scope").click()
    page.locator("#scope-intent").get_by_role("button", name="改用 NeurIPS 2026").click()
    page.wait_for_function("() => !batch && successfulSearch?.scopeKeys.join(',') === 'neurips/2026' && state.year === '2026' && lastPage.total === 1")
    assert page.evaluate("state.q === 'GPT' && state.venue === 'NeurIPS'")
    context.close()
    print("PASS unavailable linked editions stay explicit until a valid range is confirmed")

def check_stale_snapshot_recovery(browser, url):
    old_manifest = json.loads(json.dumps(MANIFEST))
    new_manifest = json.loads(json.dumps(MANIFEST))
    old_manifest["revision"] = "a" * 40
    new_manifest["revision"] = "b" * 40
    for index, entry in enumerate(new_manifest["files"]):
        entry["hash"] = chr(ord("d") + index) * 64

    old_neurips = json.loads(json.dumps(ROWS))
    old_neurips[0][3] = "Release Sentinel Old NeurIPS Title"
    old_neurips[0][5] = "Old directory abstract"
    new_neurips = json.loads(json.dumps(ROWS))
    new_neurips[0][3] = "Release Sentinel Current NeurIPS Title"
    new_neurips[0][5] = "Current directory abstract"
    old_icml = json.loads(json.dumps(OTHER))
    old_icml[0][3] = "Release Sentinel Old ICML Title"
    new_icml = json.loads(json.dumps(OTHER))
    new_icml[0][3] = "Release Sentinel Current ICML Title"
    version = {"name": "old"}

    def manifest_route(route):
        route.fulfill(json=old_manifest if version["name"] == "old" else new_manifest)

    def data_route(route):
        path = route.request.url
        if "/icml/" in path and version["name"] == "old":
            route.fulfill(status=404, body="old shard removed after publication")
        elif "/neurips/" in path:
            route.fulfill(json=old_neurips if version["name"] == "old" else new_neurips)
        elif "/icml/" in path:
            route.fulfill(json=new_icml)
        else:
            route.fulfill(json=ACL_ROW)

    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    context.route("**/assets/manifest.json", manifest_route)
    context.route("**/assets/data/**", data_route)
    saved = {"id": ROWS[0][0], "venue": "NeurIPS", "year": 2026, "title": "Saved old directory title",
             "authors": ["Müller", "Li"], "abstract": "Saved snapshot", "track": "Main", "topic": None,
             "presentation": None, "url": "https://example.com/old", "pdf_url": None, "doi": None, "openreview_id": None}
    context.add_init_script("localStorage.setItem('acp-reading-list-v1', " + json.dumps(json.dumps([saved])) + ");")
    page = context.new_page()
    page.goto(url + "?q=release+sentinel&scope=neurips%2F2026%2Cicml%2F2025")
    page.wait_for_function("() => typeof batch !== 'undefined' && typeof successfulSearch !== 'undefined' && typeof lastPage !== 'undefined' && !batch && successfulSearch?.keys.join(',') === 'neurips/2026' && lastPage.total === 1")
    assert page.locator("#results .card").get_attribute("data-id") == ROWS[0][0]
    expect(page.locator("#result-count")).to_contain_text("1 届加载失败")
    expect(page.locator("#retry-load-btn")).to_have_text("更新目录并恢复")
    page.locator("#results [data-detail]").first.click()
    expect(page.locator("#paper-title")).to_contain_text("Release Sentinel Old NeurIPS Title")
    page.wait_for_function("() => document.querySelector('#modal-body .notice')?.textContent.includes('目录可能已更新')")
    version["name"] = "new"
    page.locator("#modal-body [data-refresh-corpus]").click()
    page.wait_for_function("""() => typeof manifestLoading !== "undefined" && !manifestLoading && !batch && loaded.size === 2 &&
      successfulSearch?.scopeKeys.join(',') === 'neurips/2026,icml/2025' &&
      successfulSearch.keys.length === 2 && lastPage.total === 2""", timeout=30_000)
    assert page.evaluate("successfulSearch?.scopeKeys.join(',') === 'neurips/2026,icml/2025' && lastPage.total === 2")
    page.wait_for_function("() => document.querySelector('#paper-title')?.textContent.includes('Release Sentinel Current NeurIPS Title')", timeout=20_000)
    assert "#paper=" + ROWS[0][0] in page.url
    assert page.evaluate("[...loaded].sort().join(',') === 'icml/2025,neurips/2026'")
    assert page.evaluate("readingList.get('neurips-2026-fixture0')?.title === 'Release Sentinel Current NeurIPS Title'")
    page.keyboard.press("Escape")
    page.locator("#results-menu summary").click()
    page.locator("#export-results-btn").click()
    page.locator("#export-kind").select_option("json")
    with page.expect_download() as result:
        page.locator("#export-download").click()
    exported = json.loads(result.value.path().read_text(encoding="utf-8"))
    assert {paper["id"] for paper in exported} == {ROWS[0][0], OTHER[0][0]}
    assert {paper["title"] for paper in exported} == {"Release Sentinel Current NeurIPS Title", "Release Sentinel Current ICML Title"}
    context.close()
    print("PASS changed data revision reloads one consistent corpus and restores query, list and paper")

def check_missing_shard_status(browser, url):
    # A shard that answers 404 is a removed edition: the retry control offers
    # a directory refresh, the failure line names the status, and the reader
    # warns the directory may be stale. A 500 is an ordinary failure: plain
    # retry, no stale-directory warning. Both decisions must come from the
    # recorded HTTP status, not from matching the message wording.
    for status, retry_label, reader_warns in [(404, "更新目录并恢复", True), (500, "重试失败项", False)]:
        def make_data_route(status):
            def data_route(route):
                path = route.request.url
                if "/icml/" in path:
                    route.fulfill(status=status, body="shard unavailable")
                elif "/neurips/" in path:
                    route.fulfill(json=ROWS)
                else:
                    route.fulfill(json=ACL_ROW)
            return data_route

        context = fixture_context(browser, viewport={"width": 390, "height": 844})
        context.route("**/assets/manifest.json", lambda route: route.fulfill(json=MANIFEST))
        context.route("**/assets/data/**", make_data_route(status))
        page = context.new_page()
        page.goto(url + "?q=scope-sentinel&scope=neurips%2F2026%2Cicml%2F2025")
        page.wait_for_function("() => !batch && failedLoads.has('icml/2025')")
        assert page.evaluate("failedLoads.get('icml/2025').status") == status
        assert page.evaluate("failedLoads.get('icml/2025').message") == f"下载失败（HTTP {status}）"
        expect(page.locator("#retry-load-btn")).to_have_text(retry_label)
        expect(page.locator("#load-error")).to_contain_text(f"下载失败（HTTP {status}）")
        expect(page.locator("#result-count")).to_contain_text("1 届加载失败")
        assert page.evaluate("successfulSearch?.keys.join(',') === 'neurips/2026' && lastPage.total === 1")
        page.locator("#results [data-detail]").first.click()
        page.wait_for_function("() => document.querySelector('#paper-title')")
        if reader_warns:
            page.wait_for_function("() => document.querySelector('#modal-body .notice')?.textContent.includes('目录可能已更新')")
        else:
            assert page.evaluate("!document.querySelector('#modal-body [data-reader-recovery]')")
        page.keyboard.press("Escape")
        context.close()
    print("PASS a 404 shard offers a directory refresh and warns in the reader; a 500 is a plain retry")

def check_total_shard_failure_start_panel(browser, url):
    # When the only intended edition fails and nothing is loaded, the
    # start panel is the whole surface: the failure must persist there
    # (not only in the expiring toast or the closed scope dialog), the
    # load button must say it retries, and retrying after recovery must
    # load the edition and run the pending search.
    failing = {"on": True}
    def data_route(route):
        if failing["on"]:
            route.abort()
        else:
            shard(route)
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    context.route("**/assets/manifest.json", lambda route: route.fulfill(json=MANIFEST))
    context.route("**/assets/data/**", data_route)
    page = context.new_page()
    page.goto(url + "?q=scope-sentinel&scope=neurips%2F2026")
    page.wait_for_function("() => !batch && failedLoads.has('neurips/2026') && loaded.size === 0")
    expect(page.locator("#start-description")).to_contain_text("NeurIPS 2026 加载失败")
    expect(page.locator("#start-description")).to_contain_text("网络连接中断")
    expect(page.locator("#start-load")).to_contain_text("重试加载")
    failing["on"] = False
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total === 1")
    assert page.locator("#results .card").count() == 1
    context.close()
    print("PASS a total shard failure persists on the start panel and its retry recovers")

def check_same_revision_404_recovery(browser, url):
    # P1-2: the same directory, same revision, shard still 404. The retry
    # must NOT re-fetch the dead shard URL: it marks the failure confirmed,
    # says the directory is current, and the scope dialog offers removing
    # the unreadable edition so the user can keep working. A changed hash
    # under the same revision IS a stale directory: the retry reloads into
    # the new directory and restores the range.
    counts = {"icml": 0}

    def make_data_route(version):
        def data_route(route):
            path = route.request.url
            if "/icml/" in path:
                counts["icml"] += 1
                if version["name"] == "old":
                    route.fulfill(status=404, body="shard removed from deployment")
                else:
                    route.fulfill(json=OTHER)
            elif "/neurips/" in path:
                route.fulfill(json=ROWS)
            else:
                route.fulfill(json=ACL_ROW)
        return data_route

    version = {"name": "old"}
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    context.route("**/assets/manifest.json", lambda route: route.fulfill(json=MANIFEST))
    context.route("**/assets/data/**", make_data_route(version))
    page = context.new_page()
    page.goto(url + "?q=scope-sentinel&scope=neurips%2F2026%2Cicml%2F2025")
    page.wait_for_function("() => !batch && failedLoads.has('icml/2025')")
    assert counts["icml"] == 1
    assert page.evaluate("failedLoads.get('icml/2025').status") == 404
    assert not page.evaluate("failedLoads.get('icml/2025').confirmedCurrent")
    expect(page.locator("#retry-load-btn")).to_have_text("更新目录并恢复")
    page.locator("#results [data-detail]").first.click()
    page.wait_for_function("() => document.querySelector('#modal-body .notice')?.textContent.includes('目录可能已更新')")
    page.locator("#modal-body [data-refresh-corpus]").click()
    page.wait_for_function("() => document.querySelector('#toast')?.textContent.includes('已是最新')")
    assert page.evaluate("failedLoads.get('icml/2025').confirmedCurrent") is True
    assert counts["icml"] == 1, "confirmed 404 must not re-fetch the same shard URL"
    page.wait_for_function("() => document.querySelector('#modal-body .notice')?.textContent.includes('已是最新')")
    assert page.evaluate("!document.querySelector('#modal-body .notice')?.textContent.includes('可能已更新')")
    page.keyboard.press("Escape")
    page.locator("#result-scope").click()
    expect(page.locator("#scope-dialog")).to_be_visible()
    expect(page.locator("#scope-intent")).to_contain_text("在当前目录中无法读取")
    page.locator("#scope-intent").get_by_role("button", name="移除无法读取的届，继续使用 NeurIPS 2026").click()
    page.wait_for_function("() => successfulSearch?.scopeKeys.join(',') === 'neurips/2026' && lastPage.total === 1")
    assert page.evaluate("new URL(location.href).searchParams.get('scope') === 'neurips/2026'")
    assert page.locator("#export-results-btn").is_enabled()
    context.close()

    # The same revision with a changed shard hash is a stale directory:
    # the retry reloads and restores the range with the new data.
    new_manifest = json.loads(json.dumps(MANIFEST))
    for entry in new_manifest["files"]:
        if entry["path"] == "papers/icml/2025.jsonl":
            entry["hash"] = "d" * 64
    version = {"name": "old"}

    def manifest_route(route):
        route.fulfill(json=MANIFEST if version["name"] == "old" else new_manifest)

    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    context.route("**/assets/manifest.json", manifest_route)
    context.route("**/assets/data/**", make_data_route(version))
    page = context.new_page()
    page.goto(url + "?q=scope-sentinel&scope=neurips%2F2026%2Cicml%2F2025")
    page.wait_for_function("() => !batch && failedLoads.has('icml/2025')")
    version["name"] = "new"
    page.locator("#result-scope").click()
    page.locator("#retry-load-btn").click()
    page.wait_for_function("""() => typeof manifestLoading !== "undefined" && !manifestLoading && !batch && loaded.size === 2 &&
      successfulSearch?.scopeKeys.join(',') === 'neurips/2026,icml/2025' && lastPage.total === 2""", timeout=30_000)
    assert page.evaluate("[...loaded].sort().join(',') === 'icml/2025,neurips/2026'")
    assert page.evaluate("failedLoads.size === 0")
    context.close()

    # A paper in a failed shard reports the failure reason, not an object.
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    context.route("**/assets/manifest.json", lambda route: route.fulfill(json=MANIFEST))
    context.route("**/assets/data/**", make_data_route({"name": "old"}))
    page = context.new_page()
    page.goto(url + "?q=scope-sentinel&scope=neurips%2F2026%2Cicml%2F2025#paper=icml-2025-fixture")
    page.wait_for_function("() => document.querySelector('#modal-body [role=status]')?.textContent.includes('加载失败')")
    assert "下载失败（HTTP 404）" in page.locator("#modal-body").inner_text()
    assert "[object Object]" not in page.locator("#modal-body").inner_text()
    context.close()
    print("PASS same-revision 404 stops re-fetching, offers removal, and a changed hash reloads")

def check_stale_manifest_refresh_before_load(browser, url):
    # P1-5: a tab left open across a deployment holds shard URLs that no
    # longer exist. A batch started from a directory older than the
    # threshold revalidates first and loads from the fresh URLs, so the
    # dead shards are never requested. A fresh directory is not re-fetched,
    # and a failed revalidation (offline) still loads from the old one.
    old_manifest = json.loads(json.dumps(MANIFEST))
    old_manifest["revision"] = "a" * 40
    new_manifest = json.loads(json.dumps(MANIFEST))
    new_manifest["revision"] = "b" * 40
    for index, entry in enumerate(new_manifest["files"]):
        entry["hash"] = chr(ord("d") + index) * 64

    def make_routes(version, counts, data_urls):
        def manifest_route(route):
            counts["manifest"] += 1
            route.fulfill(json=old_manifest if version["name"] == "old" else new_manifest)

        def data_route(route):
            data_urls.append(route.request.url)
            path = route.request.url
            route.fulfill(json=ROWS if "/neurips/" in path else ACL_ROW if "/acl/" in path else OTHER)
        return manifest_route, data_route

    # Two batch requests can arrive while the first stale-directory refresh
    # is pending. Neither may start a shard request using the old map.
    version = {"name": "old"}
    counts = {"manifest": 0}
    data_urls = []
    manifest_route, data_route = make_routes(version, counts, data_urls)
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    context.route("**/assets/manifest.json", manifest_route)
    context.route("**/assets/data/**", data_route)
    page = context.new_page()
    page.goto(url + "?q=scope-sentinel")
    page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
    version["name"] = "new"
    page.evaluate("""() => {
        manifestFetchedAt = Date.now() - 31 * 60 * 1000;
        startBatch(["neurips/2026"], "fixture concurrent refresh first");
        startBatch(["acl/2024"], "fixture concurrent refresh second");
    }""")
    page.wait_for_function(
        "() => !batch && loaded.has('neurips/2026') && loaded.has('acl/2024')"
    )
    assert counts["manifest"] == 2
    assert page.evaluate("manifest.revision") == "b" * 40
    assert any("d" * 64 in data_url and "/neurips/" in data_url for data_url in data_urls)
    assert any("f" * 64 in data_url and "/acl/" in data_url for data_url in data_urls)
    assert not any(
        any(char * 64 in data_url for char in "abc") for data_url in data_urls
    )
    context.close()

    # Stale directory: the batch revalidates, applies the new directory and
    # loads the new-hash shard; the old hash is never requested.
    version = {"name": "old"}
    counts = {"manifest": 0}
    data_urls = []
    manifest_route, data_route = make_routes(version, counts, data_urls)
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    context.route("**/assets/manifest.json", manifest_route)
    context.route("**/assets/data/**", data_route)
    page = context.new_page()
    page.goto(url + "?q=scope-sentinel")
    page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
    assert counts["manifest"] == 1
    page.evaluate("manifestFetchedAt = Date.now() - 31*60*1000")
    version["name"] = "new"
    page.evaluate("startBatch(['neurips/2026'], 'fixture stale refresh')")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && successfulSearch?.filters.q === 'scope-sentinel' && lastPage.total === 1")
    assert counts["manifest"] == 2
    assert page.evaluate("manifest.revision") == "b" * 40
    assert any("d" * 64 in data_url and "/neurips/" in data_url for data_url in data_urls)
    assert not any("a" * 64 in data_url for data_url in data_urls), "stale shard URL must never be requested"
    assert page.evaluate("failedLoads.size === 0")
    assert page.evaluate("localStorage.getItem('acp-manifest-v1')?.includes('" + "d" * 64 + "')")
    assert page.locator("#results .card").get_attribute("data-id") == "neurips-2026-fixture0"
    context.close()

    # Fresh directory: no revalidation, the original URLs are used.
    version = {"name": "old"}
    counts = {"manifest": 0}
    data_urls = []
    manifest_route, data_route = make_routes(version, counts, data_urls)
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    context.route("**/assets/manifest.json", manifest_route)
    context.route("**/assets/data/**", data_route)
    page = context.new_page()
    page.goto(url + "?q=scope-sentinel")
    page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
    version["name"] = "new"
    page.evaluate("startBatch(['neurips/2026'], 'fixture fresh directory')")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total === 1")
    assert counts["manifest"] == 1, "a fresh directory must not be re-fetched before a load"
    assert page.evaluate("manifest.revision") == "a" * 40
    assert any("a" * 64 in data_url and "/neurips/" in data_url for data_url in data_urls)
    assert page.evaluate("failedLoads.size === 0")
    context.close()

    # Stale directory, revalidation fails: the load proceeds from the old
    # directory instead of blocking on the refresh.
    version = {"name": "old"}
    counts = {"manifest": 0}
    data_urls = []

    def manifest_route(route):
        counts["manifest"] += 1
        route.fulfill(json=old_manifest)

    def data_route(route):
        data_urls.append(route.request.url)
        route.fulfill(json=ROWS if "/neurips/" in route.request.url else OTHER)

    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    context.route("**/assets/manifest.json", manifest_route)
    context.route("**/assets/data/**", data_route)
    page = context.new_page()
    page.goto(url + "?q=scope-sentinel")
    page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
    page.evaluate("manifestFetchedAt = Date.now() - 31*60*1000")

    def failing_manifest_route(route):
        counts["manifest"] += 1
        route.abort("failed")

    context.unroute("**/assets/manifest.json")
    context.route("**/assets/manifest.json", failing_manifest_route)
    page.evaluate("startBatch(['neurips/2026'], 'fixture offline refresh')")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total === 1")
    assert counts["manifest"] == 2
    assert page.evaluate("manifest.revision") == "a" * 40
    assert any("a" * 64 in data_url and "/neurips/" in data_url for data_url in data_urls)
    assert page.evaluate("failedLoads.size === 0")
    context.close()
    print("PASS stale directory refreshes before loading, fresh one is not re-fetched, failed refresh still loads")

def check_manifest_refresh_evicts_changed_editions(browser, url):
    # Cross-version mixing: a manifest refresh that applies a changed
    # directory must evict loaded editions whose hash moved, or results
    # would mix two index revisions under the new revision's freshness line
    # and export stamp. The data rows are identical under both hashes, so a
    # second fetch of the same edition proves the eviction: load() is a
    # no-op for a key already in shards, and only an unload lets it load
    # again. Editions outside the current search scope are evicted but not
    # re-queued; they stay unloaded until the user loads them again.
    old_manifest = json.loads(json.dumps(MANIFEST))
    old_manifest["revision"] = "a" * 40
    new_manifest = json.loads(json.dumps(MANIFEST))
    new_manifest["revision"] = "b" * 40
    new_manifest["files"][0]["hash"] = "d" * 64
    new_manifest["files"][2]["hash"] = "e" * 64

    def make_routes(version, counts, data_urls):
        def manifest_route(route):
            counts["manifest"] += 1
            route.fulfill(json=old_manifest if version["name"] == "old" else new_manifest)

        def data_route(route):
            data_urls.append(route.request.url)
            path = route.request.url
            route.fulfill(json=ROWS if "/neurips/" in path else ACL_ROW if "/acl/" in path else OTHER)
        return manifest_route, data_route

    # In-scope leg: neurips/2026 is loaded, its hash moves, and a batch for
    # acl/2024 revalidates first. The evicted edition is still in the
    # current scope (no shared range), so it joins the batch and reloads
    # from the new hash; the old hash is never fetched again.
    version = {"name": "old"}
    counts = {"manifest": 0}
    data_urls = []
    manifest_route, data_route = make_routes(version, counts, data_urls)
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    context.route("**/assets/manifest.json", manifest_route)
    context.route("**/assets/data/**", data_route)
    page = context.new_page()
    page.goto(url + "?q=scope-sentinel")
    page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
    page.evaluate("startBatch(['neurips/2026'], 'fixture evict setup')")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total === 1")
    assert counts["manifest"] == 1
    page.evaluate("manifestFetchedAt = Date.now() - 31*60*1000")
    version["name"] = "new"
    page.evaluate("startBatch(['acl/2024'], 'fixture evict refresh')")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && loaded.has('acl/2024') && lastPage.total === 1")
    assert counts["manifest"] == 2, "the stale directory must be revalidated once before the batch"
    assert page.evaluate("manifest.revision") == "b" * 40
    assert sum(1 for data_url in data_urls if "a" * 64 in data_url and "/neurips/" in data_url) == 1, "old hash fetched once, at setup"
    assert sum(1 for data_url in data_urls if "d" * 64 in data_url and "/neurips/" in data_url) == 1, "changed edition must reload from the new hash"
    assert sum(1 for data_url in data_urls if "e" * 64 in data_url and "/acl/" in data_url) == 1
    assert page.evaluate("stats.total") == len(ROWS) + len(ACL_ROW)
    assert page.evaluate("failedLoads.size === 0")
    context.close()

    # Out-of-scope leg: the shared range is acl/2024 only, so the evicted
    # neurips/2026 is dropped and stays unloaded; its new hash is never
    # requested and the corpus holds only the new revision's acl papers.
    version = {"name": "old"}
    counts = {"manifest": 0}
    data_urls = []
    manifest_route, data_route = make_routes(version, counts, data_urls)
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    context.route("**/assets/manifest.json", manifest_route)
    context.route("**/assets/data/**", data_route)
    page = context.new_page()
    page.goto(url + "?q=scope-sentinel")
    page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
    page.evaluate("startBatch(['neurips/2026'], 'fixture evict setup')")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total === 1")
    page.evaluate("sharedKeys = new Set(['acl/2024'])")
    page.evaluate("manifestFetchedAt = Date.now() - 31*60*1000")
    version["name"] = "new"
    page.evaluate("startBatch(['acl/2024'], 'fixture evict refresh')")
    page.wait_for_function("() => !batch && loaded.has('acl/2024') && !loaded.has('neurips/2026')")
    assert counts["manifest"] == 2
    assert page.evaluate("manifest.revision") == "b" * 40
    assert not any("d" * 64 in data_url for data_url in data_urls), "out-of-scope edition must not be re-fetched"
    assert sum(1 for data_url in data_urls if "a" * 64 in data_url and "/neurips/" in data_url) == 1
    assert page.evaluate("stats.total") == len(ACL_ROW)
    assert page.evaluate("failedLoads.size === 0")
    context.close()
    print("PASS manifest refresh evicts changed editions and reloads only the in-scope ones")

def check_offline_manifest_cache(browser, url):
    # First visit caches the directory; a later offline start reuses it and says so.
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_fixture(context)
    page = context.new_page()
    page.goto(url + "?q=scope-sentinel&scope=neurips%2F2026")
    page.wait_for_function("() => !batch && successfulSearch?.filters.q === 'scope-sentinel' && lastPage.total === 1")
    assert page.evaluate("!!localStorage.getItem('acp-manifest-v1')?.includes('neurips')")
    page.close()
    context.unroute("**/assets/manifest.json")
    context.route("**/assets/manifest.json", lambda route: route.abort("failed"))
    offline = context.new_page()
    offline.goto(url + "?q=scope-sentinel&scope=neurips%2F2026")
    offline.wait_for_function("() => !manifestLoading && !!manifest && manifestStale && !batch && successfulSearch?.filters.q === 'scope-sentinel' && lastPage.total === 1")
    expect(offline.locator("#load-error")).to_contain_text("本地缓存")
    offline.locator("#result-scope").click()
    expect(offline.locator("#scope-dialog")).to_be_visible()
    assert offline.locator("#manifest-retry").is_visible()
    expect(offline.locator("#scope-data-details")).to_contain_text("本地缓存")
    context.unroute("**/assets/manifest.json")
    context.route("**/assets/manifest.json", lambda route: route.fulfill(json=MANIFEST))
    offline.locator("#manifest-retry").click()
    offline.wait_for_function("() => !manifestLoading && !!manifest && !manifestStale && document.querySelector('#load-error[hidden]')")
    offline.close()
    context.close()
    # A first-ever visit with no cached copy still fails honestly.
    fresh = fixture_context(browser, viewport={"width": 390, "height": 844})
    fresh.route("**/assets/manifest.json", lambda route: route.abort("failed"))
    fresh_page = fresh.new_page()
    fresh_page.goto(url)
    expect(fresh_page.locator("#load-error")).to_contain_text("网络连接中断")
    assert fresh_page.evaluate("!manifest")
    assert fresh_page.evaluate("!document.querySelector('#manifest-retry').hidden")
    fresh.close()
    print("PASS offline start reuses the cached directory and says so; first visit still fails honestly")

def check_load_cost_disclosure(browser, url):
    # The selected edition's cost is visible before its shard is loaded.
    initial = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_fixture(initial)
    initial_page = initial.new_page()
    initial_page.goto(url)
    initial_page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
    expect(initial_page.locator("#start-description")).to_contain_text("NeurIPS 2026")
    expect(initial_page.locator("#start-description")).to_contain_text("下载约 5 MB")
    assert initial_page.locator("#start-load").is_enabled()
    initial.close()

    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_fixture(context)
    page = context.new_page()
    page.goto(url + "?q=scope-sentinel")
    page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
    page.locator("#start-venue").select_option("ICML")
    page.locator("#start-year").select_option("2025")
    expect(page.locator("#start-description")).to_contain_text("将检索“scope-sentinel” · ICML 2025 · 1 篇（全库 8 篇） · 下载约 1 MB。")
    context.close()

    # The scope dialog states the whole-library cost, the per-edition cost,
    # and the bytes already downloaded while a batch is in flight.
    held = fixture_context(browser, viewport={"width": 1440, "height": 900})
    held.add_init_script("""(() => {
      const NativeWorker = window.Worker;
      window.__heldShard = null;
      window.__releaseShard = null;
      window.Worker = class extends NativeWorker {
        postMessage(request) {
          if (request.action === 'load' && request.payload.key === 'icml/2025' && !window.__heldShard) {
            window.__heldShard = request.id;
            window.__releaseShard = () => NativeWorker.prototype.postMessage.call(this, request);
            return;
          }
          super.postMessage(request);
        }
      };
    })();""")
    route_fixture(held)
    page = held.new_page()
    page.goto(url)
    page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
    assert page.evaluate("totalDownloadBytes()") == 6815744
    page.locator(".rail-scope [data-open-scope]").click()
    expect(page.locator("#scope-dialog")).to_be_visible()
    expect(page.locator("#load-all-btn")).to_have_text("加载全库（3 个分片 · 约 6.5 MB）")
    expect(page.locator("#scope-data-details")).to_contain_text("下载约 6.5 MB")
    expect(page.locator("#scope-data-details")).to_contain_text("当前已加载 0 届")
    page.locator("#scope-dialog .scope-details > summary").click()
    page.locator("#loaded-entries .venue-group").filter(has_text="NeurIPS").first.locator("> summary").click()
    neurips = page.locator("#loaded-entries .edition-detail").filter(has_text="NeurIPS 2026").first
    expect(neurips.locator("> summary")).to_contain_text("下载约 5 MB")
    page.evaluate("startBatch(['neurips/2026', 'icml/2025'], 'fixture load cost')")
    page.wait_for_function("() => window.__heldShard && document.querySelector('#load-status').textContent.includes('已完成 1 / 2 个分片')")
    expect(page.locator("#load-status")).to_contain_text("已完成 1 / 2 个分片 · 已下载约 5 MB")
    assert page.evaluate("batchDownloadedBytes()") == 5242880
    page.evaluate("window.__releaseShard()")
    page.wait_for_function("() => !batch && loaded.size === 2")
    held.close()

    # A directory without sizes (older cache, old manifest) shows no size
    # rather than a guessed one.
    legacy_manifest = json.loads(json.dumps(MANIFEST))
    legacy_manifest["totals"].pop("bytes_gz", None)
    for entry in legacy_manifest["files"]:
        entry.pop("bytes_gz", None)
    legacy = fixture_context(browser, viewport={"width": 1440, "height": 900})
    route_fixture(legacy, manifest=legacy_manifest)
    page = legacy.new_page()
    page.goto(url)
    page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
    assert page.evaluate("totalDownloadBytes()") is None
    page.locator(".rail-scope [data-open-scope]").click()
    expect(page.locator("#scope-dialog")).to_be_visible()
    expect(page.locator("#load-all-btn")).to_have_text("加载全库（3 个分片）")
    assert "下载约" not in page.locator("#scope-data-details").inner_text()
    page.locator("#scope-dialog .scope-details > summary").click()
    page.locator("#loaded-entries .venue-group").filter(has_text="NeurIPS").first.locator("> summary").click()
    neurips = page.locator("#loaded-entries .edition-detail").filter(has_text="NeurIPS 2026").first
    assert "下载约" not in neurips.locator("> summary").inner_text()
    legacy.close()
    print("PASS load cost is disclosed before loading and while loading; missing sizes stay hidden")

def check_scope_dialog_venue_groups(browser, url):
    # Scope dialog directory groups editions by venue (Finder grouping):
    # one collapsible group per venue, years newest first inside, group
    # header shows total papers and the loaded fraction. A group opens on
    # first sight only when it holds a loaded or failed edition; a group
    # the user closed stays closed across re-renders.
    counts = {entry["venue"]: entry["papers"] for entry in MANIFEST["files"]}
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    page.goto(url)
    page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
    page.locator(".rail-scope [data-open-scope]").click()
    expect(page.locator("#scope-dialog")).to_be_visible()
    page.locator("#scope-dialog .scope-details > summary").click()
    groups = page.locator("#loaded-entries .venue-group")
    expect(groups).to_have_count(3)
    headers = groups.locator("> summary").all_inner_texts()
    assert [h.split("\n")[0] for h in headers] == ["NeurIPS", "ICML", "ACL"], headers
    for venue in ("NeurIPS", "ICML", "ACL"):
        header = groups.filter(has_text=venue).first.locator("> summary")
        expect(header).to_contain_text(f"{counts[venue]:,} 篇 · 已加载 0/1 届")
    neurips_edition = page.locator("#loaded-entries .edition-detail").filter(has_text="NeurIPS 2026").first
    expect(neurips_edition.locator("> summary")).not_to_be_visible()
    neurips_group = groups.filter(has_text="NeurIPS").first
    neurips_group.locator("> summary").click()
    expect(neurips_edition.locator("> summary")).to_be_visible()
    expect(neurips_edition.locator("> summary")).to_contain_text("NeurIPS 2026")
    expect(neurips_edition.locator("> summary")).to_contain_text("待加载")
    # A group the user closed stays closed while a load re-renders the list.
    neurips_group.locator("> summary").click()
    expect(neurips_edition.locator("> summary")).not_to_be_visible()
    page.evaluate("startBatch(['neurips/2026'], 'fixture venue groups')")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    expect(neurips_group.locator("> summary")).to_contain_text("已加载 1/1 届")
    assert not neurips_group.evaluate("node => node.open")
    expect(neurips_edition.locator("> summary")).not_to_be_visible()
    context.close()

    # A group holding a loaded edition opens on first sight; the others stay
    # collapsed.
    loaded_context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(loaded_context)
    loaded_page = loaded_context.new_page()
    loaded_page.goto(url + "?q=scope-sentinel&scope=neurips%2F2026")
    loaded_page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    loaded_page.locator(".rail-scope [data-open-scope]").click()
    loaded_page.locator("#scope-dialog .scope-details > summary").click()
    loaded_groups = loaded_page.locator("#loaded-entries .venue-group")
    assert loaded_groups.filter(has_text="NeurIPS").first.evaluate("node => node.open")
    assert not loaded_groups.filter(has_text="ICML").first.evaluate("node => node.open")
    assert not loaded_groups.filter(has_text="ACL").first.evaluate("node => node.open")
    expect(loaded_page.locator("#loaded-entries .edition-detail").filter(has_text="NeurIPS 2026").first.locator("> summary")).to_be_visible()
    expect(loaded_groups.filter(has_text="NeurIPS").first.locator("> summary")).to_contain_text("已加载 1/1 届")
    loaded_context.close()
    print("PASS scope dialog groups editions by venue; loaded group opens on first sight, user-closed group stays closed")

def check_incremental_scope(browser, url):
    scope_url = url + "?q=scope-sentinel&scope=neurips%2F2026%2Cicml%2F2025"

    def controlled_context(mode):
        context = fixture_context(browser, viewport={"width": 390, "height": 844}, has_touch=True)
        route_fixture(context)
        context.add_init_script("""(() => {
          const NativeWorker = window.Worker;
          window.__scopeMode = MODE;
          window.__bLoads = 0;
          window.__heldShard = null;
          window.__snapshotStarted = [];
          window.__snapshotEnded = [];
          window.__exportBatchResponses = 0;
          window.__holdExportBatch = false;
          window.__failExportBatchOnce = false;
          Object.defineProperty(navigator, 'clipboard', {configurable:true, value:{
            writeText:async value=>{window.__clipboardText=value},
            readText:async()=>window.__clipboardText || ''
          }});
          class ControlledWorker extends NativeWorker {
            constructor(...args) {
              super(...args);
              this.requests = new Map();
              this.addEventListener('message', event => {
                const request = this.requests.get(event.data.id);
                if (!request) return;
                if (request.action === 'export-start' && event.data.value) window.__snapshotStarted.push(event.data.value.id);
                if (request.action === 'export-end') window.__snapshotEnded.push(request.payload.id);
                if (request.action === 'export-batch') window.__exportBatchResponses++;
                this.requests.delete(event.data.id);
              });
            }
            respond(request, fail=false) {
              if (fail) this.dispatchEvent(new MessageEvent('message', {data:{id:request.id, error:{message:'fixture shard failure', status:null}}}));
              else NativeWorker.prototype.postMessage.call(this, request);
            }
            postMessage(request) {
              this.requests.set(request.id, request);
              if (request.action === 'load' && request.payload.key === 'icml/2025') {
                window.__bLoads++;
                const shouldHold = window.__bLoads === 1 && ['success','failure'].includes(window.__scopeMode);
                if (shouldHold) {
                  window.__heldShard = {key:request.payload.key, id:request.id};
                  window.__releaseShard = fail => this.respond(request, fail);
                  return;
                }
              }
              if (request.action === 'export-batch' && window.__holdExportBatch) {
                window.__heldExportBatch = request.id;
                window.__releaseExportBatch = () => this.respond(request);
                return;
              }
              if (request.action === 'export-batch' && window.__failExportBatchOnce) {
                window.__failExportBatchOnce = false;
                setTimeout(() => this.respond(request, true), 0);
                return;
              }
              NativeWorker.prototype.postMessage.call(this, request);
            }
          }
          window.Worker = ControlledWorker;
        })();""".replace("MODE", json.dumps(mode)))
        return context
    # A late shard must not move a mobile drawer target while it is open;
    # structural changes apply on close, with no refresh button to find.
    stable = controlled_context("success")
    mobile = stable.new_page()
    mobile.goto(scope_url)
    mobile.wait_for_function("() => window.__heldShard && window.successfulSearch && window.lastPage")
    mobile.locator("#filter-btn").click()
    year = mobile.locator('#facet-year .facet-opt[data-facet-value="2026"]')
    expect(year).to_be_visible()
    mobile.evaluate("window.__yearNode = document.querySelector('#facet-year .facet-opt')")
    mobile.evaluate("() => Promise.all(document.querySelector('#filter-dialog').getAnimations().map(a => a.finished)).then(() => null)")
    before_y = year.bounding_box()["y"]
    mobile.evaluate("window.__releaseShard(false)")
    mobile.wait_for_function("() => loaded.has('icml/2025') && lastPage.total === 2")
    assert mobile.locator("#drawer-refresh").count() == 0
    assert mobile.evaluate("window.__yearNode === document.querySelector('#facet-year .facet-opt')")
    assert abs(year.bounding_box()["y"] - before_y) < 1, (before_y, year.bounding_box())
    assert mobile.locator('#facet-year .facet-opt[data-facet-value="2025"]').count() == 0
    mobile.keyboard.press("Escape")
    mobile.locator("#filter-btn").click()
    new_year = mobile.locator('#facet-year .facet-opt[data-facet-value="2025"]')
    expect(new_year).to_be_visible()
    new_year.click()
    mobile.locator("#drawer-apply").click()
    mobile.wait_for_function("() => state.year === '2025' && lastPage.total === 1")
    stable.close()

    successful = controlled_context("success")
    page = successful.new_page()
    page.goto(scope_url)
    page.wait_for_function("() => window.__heldShard && typeof successfulSearch !== 'undefined' && successfulSearch && typeof lastPage !== 'undefined' && lastPage.total === 1 && successfulSearch.keys.length === 1")
    assert page.evaluate("successfulSearch.keys[0] === 'neurips/2026' && successfulSearch.scopeKeys.join(',') === 'neurips/2026,icml/2025'")
    assert page.locator("#results .card").get_attribute("data-id") == "neurips-2026-fixture0"
    expect(page.locator("#result-count")).to_have_text("已检索 1/2 届 · 1 篇结果")
    assert page.locator("#result-count").get_attribute("role") == "status"
    spoken_count = page.locator("#result-count").get_attribute("aria-label") or ""
    assert "已检索 1/2 届" in spoken_count and "1 篇结果" in spoken_count and "显示 1–1 篇" in spoken_count, spoken_count
    assert page.locator("#export-results-btn").is_disabled()

    page.locator("#results [data-detail]").first.click()
    expect(page.locator("#paper-title")).to_contain_text("Multi-Agent Debate")
    assert page.evaluate("readerSearch.keys.join(',') === 'neurips/2026'")
    page.keyboard.press("Escape")
    expect(page.locator("#modal")).to_be_hidden()

    page.locator("#results-menu summary").click()
    page.locator("#share-search-btn").click()
    copied = page.evaluate("window.__clipboardText")
    copied_scope = parse_qs(urlparse(copied).query)["scope"][0].split(",")
    # P1-6: the link records the range actually searched. The held edition
    # is still loading, not searched, so it stays out of the link; reopening
    # the link reproduces the one searched edition, not the expansion.
    assert copied_scope == ["neurips/2026"], copied
    assert parse_qs(urlparse(copied).query)["q"] == ["scope-sentinel"]

    reopened = fixture_context(browser, viewport={"width":390,"height":844})
    route_fixture(reopened)
    target = reopened.new_page()
    target.goto(copied)
    target.wait_for_function("() => !batch && successfulSearch?.keys.length === 1 && lastPage.total === 1")
    assert target.evaluate("lastPage.papers.map(paper=>paper.id)") == ["neurips-2026-fixture0"]
    assert target.evaluate("[...sharedKeys].join(',')") == "neurips/2026"
    reopened.close()

    page.evaluate("window.__releaseShard(false)")
    page.wait_for_function("() => !batch && successfulSearch?.keys.length === 2 && lastPage.total === 2 && searchScopeComplete(successfulSearch)")
    assert page.locator("#results .card").evaluate_all("rows=>rows.map(row=>row.dataset.id)") == ["neurips-2026-fixture0", "icml-2025-fixture"]
    assert page.locator("#export-results-btn").is_enabled()
    page.locator("#top-search").fill("no-such-scope-term")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch?.filters.q === 'no-such-scope-term' && lastPage.total === 0 && searchScopeComplete(successfulSearch)")
    expect(page.locator("#result-count")).to_have_text("0 篇结果")
    assert page.locator("#export-results-btn").is_disabled()
    page.locator("#top-search").fill("scope-sentinel")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch?.filters.q === 'scope-sentinel' && lastPage.total === 2 && searchScopeComplete(successfulSearch)")

    page.locator("#result-scope").click()
    expect(page.locator("#scope-dialog")).to_be_visible()
    expect(page.locator("#loaded-entries .venue-group")).to_have_count(3)
    expect(page.locator("#loaded-entries .edition-detail")).to_have_count(3)
    page.keyboard.press("Escape")
    page.wait_for_function("() => document.activeElement.matches('button.result-scope')")

    # Cancellation releases A while the list export B opens immediately. A's
    # late failure must not rewrite B's scope, progress or file.
    saved_id = page.locator("#results .card").first.get_attribute("data-id")
    page.locator("#results [data-list]").first.click()
    page.wait_for_function("() => readingList.size === 1")
    page.locator("#results-menu summary").click()
    page.locator("#export-results-btn").click()
    page.locator("#export-kind").select_option("json")
    page.evaluate("window.__holdExportBatch=true")
    page.locator("#export-download").click()
    page.wait_for_function("() => window.__heldExportBatch && window.__snapshotStarted.length === 1")
    page.keyboard.press("Escape")
    expect(page.locator("#export-dialog")).to_be_hidden()
    page.locator(".workspace-nav [data-view='list']").click()
    page.locator("#export-list-btn").click()
    expect(page.locator("#export-title")).to_contain_text("导出阅读清单")
    expect(page.locator("#export-description")).to_contain_text("导出 1 篇论文")
    assert page.locator("#export-download").is_enabled()
    list_description = page.locator("#export-description").inner_text()
    page.evaluate("window.__holdExportBatch=false")
    page.evaluate("window.__releaseExportBatch()")
    page.wait_for_function("() => window.__exportBatchResponses === 1 && window.__snapshotEnded.length === 1")
    assert page.locator("#export-description").inner_text() == list_description
    with page.expect_download() as list_result:
        page.locator("#export-kind").select_option("json")
        page.locator("#export-download").click()
    list_export = json.loads(list_result.value.path().read_text(encoding="utf-8"))
    assert [paper["id"] for paper in list_export] == [saved_id]
    page.locator(".workspace-nav [data-view='search']").click()

    page.locator("#results-menu summary").click()
    page.locator("#export-results-btn").click()
    page.evaluate("window.__failExportBatchOnce=true")
    page.locator("#export-download").click()
    expect(page.locator("#toast")).to_contain_text("fixture shard failure")
    page.wait_for_function("() => window.__snapshotEnded.length === 2")
    page.keyboard.press("Escape")

    # A results export is cancelled while its batch is held; a different
    # query opens B before A returns and B alone produces the final file.
    page.locator("#top-search").fill("multi")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch?.filters.q === 'multi' && lastPage.total === 4")
    page.locator("#results-menu summary").click()
    page.locator("#export-results-btn").click()
    page.evaluate("window.__holdExportBatch=true")
    page.locator("#export-kind").select_option("json")
    page.locator("#export-download").click()
    page.wait_for_function("() => window.__heldExportBatch && window.__snapshotStarted.length === 3")
    page.keyboard.press("Escape")
    page.locator("#top-search").fill("gpt-4")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch?.filters.q === 'gpt-4' && lastPage.total === 1")
    page.locator("#results-menu summary").click()
    page.locator("#export-results-btn").click()
    expect(page.locator("#export-description")).to_contain_text("导出 1 篇论文")
    result_description = page.locator("#export-description").inner_text()
    assert page.locator("#export-download").is_enabled()
    page.evaluate("window.__holdExportBatch=false; window.__releaseExportBatch()")
    page.wait_for_function("() => window.__exportBatchResponses === 3 && window.__snapshotEnded.length === 3")
    assert page.locator("#export-description").inner_text() == result_description
    with page.expect_download() as result_b:
        page.locator("#export-kind").select_option("json")
        page.locator("#export-download").click()
    result_export = json.loads(result_b.value.path().read_text(encoding="utf-8"))
    assert [paper["id"] for paper in result_export] == ["neurips-2026-fixture3"]
    page.wait_for_function("() => window.__snapshotEnded.length === 4")

    # Freeze A+B and relevance order in the dialog, then move the page to B
    # alone before submitting. The file must still match the frozen dialog.
    page.locator("#top-search").fill("scope-sentinel")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch?.filters.q === 'scope-sentinel' && lastPage.total === 2")
    page.locator("#results-menu summary").click()
    page.locator("#export-results-btn").click()
    expect(page.locator("#export-description")).to_contain_text("导出 2 篇论文")
    expect(page.locator("#export-description")).to_contain_text("NeurIPS 2026、ICML 2025")
    expect(page.locator("#export-description")).to_contain_text("排序：相关度")
    page.evaluate("sharedKeys=new Set(['icml/2025']); updateScope(); requestSearch({reset:false,url:'replace'})")
    page.wait_for_function("() => successfulSearch?.scopeKeys.join(',') === 'icml/2025' && lastPage.total === 1")
    assert page.locator("#export-description").inner_text().startswith("导出 2 篇论文。检索范围：NeurIPS 2026、ICML 2025。排序：相关度")
    page.locator("#export-kind").select_option("json")
    with page.expect_download() as result:
        page.locator("#export-download").click()
    exported = json.loads(result.value.path().read_text(encoding="utf-8"))
    assert [paper["id"] for paper in exported] == ["neurips-2026-fixture0", "icml-2025-fixture"]
    page.wait_for_function("() => window.__snapshotEnded.length === 5")
    assert page.evaluate("window.__snapshotStarted.slice().sort().join(',') === window.__snapshotEnded.slice().sort().join(',')")
    successful.close()

    failed = controlled_context("failure")
    page = failed.new_page()
    reader_errors = []
    page.on("pageerror", lambda error: reader_errors.append(f"{error}\n{getattr(error, 'stack', '')}"))
    page.goto(scope_url)
    page.wait_for_function("() => window.__heldShard && successfulSearch?.keys.length === 1 && lastPage.total === 1")
    expect(page.locator("#result-count")).to_have_text("已检索 1/2 届 · 1 篇结果")
    assert page.locator("#export-results-btn").is_disabled()
    page.locator("#results [data-detail]").first.click()
    expect(page.locator("#paper-title")).to_contain_text("Multi-Agent Debate")
    page.locator(".citation").nth(1).locator("summary").click()
    page.locator("[data-copy-cite=ris]").focus()
    page.locator("#modal").evaluate("dialog => {dialog.scrollTop = dialog.scrollHeight; const range=document.createRange(); range.selectNodeContents(document.querySelector('.full-abstract')); getSelection().removeAllRanges(); getSelection().addRange(range)}")
    reader_state = page.evaluate("() => ({id:readerId,title:document.querySelector('#paper-title')?.textContent,scroll:document.querySelector('#modal').scrollTop,selection:getSelection().toString(),focused:document.activeElement.matches('[data-copy-cite=ris]'),risOpen:document.querySelectorAll('.citation')[1].open})")
    assert reader_state["selection"] and reader_state["risOpen"], reader_state
    page.evaluate("window.__releaseShard(true)")
    page.wait_for_function("() => !batch && successfulSearch?.keys.length === 1 && failedLoads.has('icml/2025')")
    expect(page.locator("#result-count")).to_contain_text("1 届加载失败")
    after_failure = page.evaluate("() => ({scroll:document.querySelector('#modal').scrollTop,selection:getSelection().toString(),focused:document.activeElement.matches('[data-copy-cite=ris]'),risOpen:document.querySelectorAll('.citation')[1]?.open})")
    assert after_failure["focused"] and after_failure["risOpen"] and after_failure["selection"] == reader_state["selection"], (reader_state, after_failure, reader_errors)
    assert after_failure["scroll"] == reader_state["scroll"]
    assert not reader_errors, reader_errors
    page.keyboard.press("Escape")
    page.wait_for_function("() => !document.querySelector('#modal').open && !batch && failedLoads.has('icml/2025')")
    assert page.locator("#results .card").get_attribute("data-id") == "neurips-2026-fixture0"
    assert page.locator("#export-results-btn").is_disabled()
    page.locator("#result-scope").click()
    expect(page.locator("#retry-load-btn")).to_be_visible()
    page.locator("#retry-load-btn").click()
    page.wait_for_function("() => !batch && !failedLoads.size && searchScopeComplete(successfulSearch) && lastPage.total === 2")
    assert page.locator("#export-results-btn").is_enabled()
    failed.close()

    print("PASS cold-start dual-scope search, share, retry and export snapshot")

def check_provenance_progress_preserves_focus(browser, url):
    context = fixture_context(browser, viewport={"width": 1440, "height": 900})
    route_fixture(context)
    context.add_init_script("""(() => {
      const NativeWorker = window.Worker;
      window.__heldLoad = null;
      window.__releaseLoad = null;
      window.Worker = class extends NativeWorker {
        postMessage(request) {
          if (request.action === 'load' && request.payload.key === 'neurips/2026' && !window.__heldLoad) {
            window.__heldLoad = request.id;
            window.__releaseLoad = () => NativeWorker.prototype.postMessage.call(this, request);
            return;
          }
          super.postMessage(request);
        }
      };
    })();""")
    page = context.new_page()
    page.goto(url)
    page.wait_for_function("() => typeof window.manifest !== \"undefined\" && !window.manifestLoading")
    page.locator(".rail-scope [data-open-scope]").click()
    page.locator("#scope-dialog .scope-details > summary").click()
    page.locator("#loaded-entries .venue-group").filter(has_text="NeurIPS").first.locator("> summary").click()
    edition = page.locator("#loaded-entries .edition-detail").filter(has_text="NeurIPS 2026").first
    edition.locator("> summary").click()
    group = edition.locator(".source-group").filter(has_text="元数据补全").first
    group.locator("summary").click()
    focus = group.locator("summary")
    focus.focus()
    page.locator("#loaded-entries").evaluate("node => {node.style.paddingBottom = '400px'; node.scrollTop = 40}")
    page.locator("#scope-dialog .dialog-content").evaluate("node => node.style.paddingBottom = '1000px'")
    page.locator("#scope-dialog").evaluate("node => node.scrollTop = 60")
    page.evaluate("startBatch(['neurips/2026'], 'fixture source progress')")
    page.wait_for_function("() => window.__heldLoad !== null")
    expect(focus).to_be_focused()
    assert edition.evaluate("node => node.open")
    assert group.evaluate("node => node.open")
    assert page.locator("#loaded-entries").evaluate("node => node.scrollTop") == 40
    assert page.locator("#scope-dialog").evaluate("node => node.scrollTop") == 60
    page.evaluate("window.__releaseLoad()")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    restored = page.locator("#loaded-entries .edition-detail").filter(has_text="NeurIPS 2026").first
    expect(restored.locator(".source-group").filter(has_text="元数据补全").locator("summary")).to_be_focused()
    assert restored.locator(".source-group").filter(has_text="元数据补全").evaluate("node => node.open")
    assert page.locator("#loaded-entries").evaluate("node => node.scrollTop") == 40
    assert page.locator("#scope-dialog").evaluate("node => node.scrollTop") == 60
    context.close()
    print("PASS edition source disclosure, scroll and keyboard focus survive shard progress")

def check_manifest_revision_validation(browser, url):
    # P1-11: validateManifest verifies the directory revision. The generator
    # always writes a 40-char lowercase hex commit SHA; a malformed value
    # must be rejected instead of silently degrading the refresh/retry
    # comparisons that branch on it. Absence stays tolerated — the consumers
    # fall back to comparing directory entries.
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_fixture(context)
    page = context.new_page()
    page.goto(url)
    page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")

    def verdict(manifest):
        return page.evaluate(
            "(m) => { try { validateManifest(m); return 'ok'; } catch (e) { return e.message; } }",
            manifest)

    base = json.loads(json.dumps(MANIFEST))
    base["revision"] = "a" * 40
    assert verdict(base) == "ok"
    assert verdict(json.loads(json.dumps(MANIFEST))) == "ok", "a missing revision is tolerated"
    for bad in (123, "badrev", "A" * 40, {}, None, "a" * 64, "a" * 41):
        variant = json.loads(json.dumps(MANIFEST))
        variant["revision"] = bad
        assert verdict(variant) == "目录中的版本格式异常", bad
    context.close()

    # End to end: a directory with a malformed revision fails the load
    # honestly instead of serving results from a directory it cannot trust.
    bad_manifest = json.loads(json.dumps(MANIFEST))
    bad_manifest["revision"] = 123
    shard_hits = []

    def bad_manifest_route(route):
        route.fulfill(json=bad_manifest)

    def counting_data_route(route):
        shard_hits.append(route.request.url)
        route.fulfill(json=ROWS)

    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    context.route("**/assets/manifest.json", bad_manifest_route)
    context.route("**/assets/data/**", counting_data_route)
    page = context.new_page()
    page.goto(url + "?q=scope-sentinel&scope=neurips%2F2026")
    page.wait_for_function("() => !manifestLoading && document.querySelector('#load-error').textContent.includes('目录中的版本格式异常')")
    assert page.evaluate("typeof manifest === 'undefined'")
    assert not shard_hits, "no shard may load from a rejected directory"
    context.close()

    # And a directory without a revision still loads and searches.
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_fixture(context)
    page = context.new_page()
    page.goto(url + "?q=scope-sentinel&scope=neurips%2F2026")
    page.wait_for_function("() => !batch && successfulSearch?.filters.q === 'scope-sentinel' && lastPage.total === 1")
    context.close()
    print("PASS malformed directory revision is rejected, missing revision still loads")

def check_index_freshness(browser, url):
    # §3.4 stale state / §3.5 per-list freshness: the results header names the
    # index date and its age; a directory older than 7 days says newer papers
    # may be missing. A failed search shows its reason and retry, nothing else.
    import datetime
    today = datetime.date.today().isoformat()
    old = (datetime.date.today() - datetime.timedelta(days=30)).isoformat()
    fresh_manifest = json.loads(json.dumps(MANIFEST))
    fresh_manifest["updated"] = today
    stale_manifest = json.loads(json.dumps(MANIFEST))
    stale_manifest["updated"] = old

    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_fixture(context, fresh_manifest)
    page = context.new_page()
    page.goto(url + "?q=scope-sentinel&scope=neurips%2F2026")
    page.wait_for_function("() => !batch && successfulSearch?.filters.q === 'scope-sentinel' && lastPage.total === 1")
    expect(page.locator("#result-freshness")).to_be_visible()
    expect(page.locator("#result-freshness")).to_contain_text(f"索引 {today} · 今天")
    assert "可能缺新论文" not in page.locator("#result-freshness").inner_text()
    page.close()
    context.close()

    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_fixture(context, stale_manifest)
    page = context.new_page()
    page.goto(url + "?q=scope-sentinel&scope=neurips%2F2026")
    page.wait_for_function("() => !batch && successfulSearch?.filters.q === 'scope-sentinel' && lastPage.total === 1")
    expect(page.locator("#result-freshness")).to_be_visible()
    expect(page.locator("#result-freshness")).to_contain_text(f"索引 {old}")
    expect(page.locator("#result-freshness")).to_contain_text("可能缺新论文")
    page.close()
    context.close()

    # The failure id reuses the double-crash staging from
    # check_search_failure_shows_reason: the first crash heals, the second
    # spends the restart budget, so the terminal reload path is what shows.
    rows = ROWS + RECOVERY_ROWS
    recovery_manifest = json.loads(json.dumps(RECOVERY_MANIFEST))
    recovery_manifest["updated"] = today
    context = fixture_context(browser, viewport={"width": 390, "height": 844}, has_touch=True)
    route_fixture(context, recovery_manifest, rows)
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
    expect(page.locator("#result-count")).to_contain_text("检索失败：")
    assert page.locator("#result-request-id").count() == 0
    page.locator("#retry-search").click()
    page.wait_for_function("() => typeof successfulSearch !== 'undefined' && successfulSearch?.filters.q === 'recovery' && lastPage.total === 25 && !batch", timeout=20000)
    assert page.locator("#result-freshness").is_visible()
    context.close()
    print("PASS results header shows index freshness and stale warning; failure shows reason only")

def check_narrow_header_no_shift(browser, url):
    # §3.4 CLS at narrow widths: the summary must not move between the
    # pending and result phases at 390px (single-column grid), 720px (the
    # toolbar-wrap band that only appears once the pending span is gone:
    # without the explicit grid the summary narrows in the pending phase
    # and .result-controls wraps onto a second line in the result phase
    # only) and 768px (the old flex wrap boundary, -23.2px). Two fixes
    # pin it: #result-pending is removed (it duplicated #result-count's
    # "正在检索…"), and the summary is an explicit grid with the count's
    # minimum width holding the toolbar width steady across phases.
    import datetime
    today = datetime.date.today().isoformat()
    rows = ROWS + RECOVERY_ROWS
    manifest = json.loads(json.dumps(RECOVERY_MANIFEST))
    manifest["updated"] = today
    measure = """() => ({
      rowTop: document.querySelector('#search-skeleton .skeleton-row')?.getBoundingClientRect().top ?? document.querySelector('#results .card')?.getBoundingClientRect().top,
      cardTop: document.querySelector('#results .card')?.getBoundingClientRect().top ?? null,
      controlsTop: document.querySelector('.result-controls').getBoundingClientRect().top,
      summaryHeight: document.querySelector('.result-summary').getBoundingClientRect().height,
      navHeight: document.querySelector('.result-navigation').getBoundingClientRect().height,
      pendingGone: document.querySelector('#result-pending') === null,
    })"""
    for width in (390, 720, 768):
        context = fixture_context(browser, viewport={"width": width, "height": 1000}, has_touch=True)
        route_fixture(context, manifest, rows)
        context.add_init_script("""(() => {
          const NativeWorker = window.Worker;
          window.Worker = class extends NativeWorker {
            postMessage(data) {
              if (data.action === 'search' && data.payload.filters.q === 'recovery') {
                setTimeout(() => super.postMessage(data), 1200);
              } else super.postMessage(data);
            }
          };
        })();""")
        page = context.new_page()
        page.goto(url)
        page.evaluate("localStorage.setItem('acp-remember-range-v1','off')")
        page.wait_for_function("() => manifest && !manifestLoading && !document.querySelector('#start-load')?.disabled")
        page.locator("#start-load").click()
        page.wait_for_function("() => !batch && lastPage.total === 31")
        page.locator("#top-search").fill("recovery")
        page.locator("#top-search").press("Enter")
        page.locator("#search-skeleton").wait_for(state="visible", timeout=5000)
        pending = page.evaluate(measure)
        assert pending["pendingGone"], f"{width}px: #result-pending still in the DOM"
        page.wait_for_function("() => lastPage.q === 'recovery' && lastPage.total === 25")
        page.wait_for_selector("#results .card")
        after = page.evaluate(measure)
        assert abs(after["cardTop"] - pending["rowTop"]) <= 1, (width, pending["rowTop"], after["cardTop"])
        assert abs(after["controlsTop"] - pending["controlsTop"]) <= 1, (width, pending["controlsTop"], after["controlsTop"])
        assert abs(after["summaryHeight"] - pending["summaryHeight"]) <= 1, (width, pending["summaryHeight"], after["summaryHeight"])
        assert abs(after["navHeight"] - pending["navHeight"]) <= 1, (width, pending["navHeight"], after["navHeight"])
        context.close()
    print("PASS narrow widths keep the results header still (390/720/768px, no duplicate pending span)")


def check_first_search_header_no_shift(browser, url):
    # §3.4 CLS: the first search must not move the results header. The
    # freshness line renders when the search starts (not when it succeeds)
    # and the navigation row reserves exactly one pager row, so the skeleton
    # rows and the first result card start at the same offset — in the
    # multi-page case (the pager appears, 25 results over 2 pages) the
    # reserved row is the pager, and the navigation row must not grow.
    import datetime
    today = datetime.date.today().isoformat()
    rows = ROWS + RECOVERY_ROWS
    manifest = json.loads(json.dumps(RECOVERY_MANIFEST))
    manifest["updated"] = today
    context = fixture_context(browser)
    route_fixture(context, manifest, rows)
    context.add_init_script("""(() => {
      const NativeWorker = window.Worker;
      window.Worker = class extends NativeWorker {
        postMessage(data) {
          // Hold the 'recovery' search long enough to observe the skeleton:
          // the skeleton timer fires at 220 ms, so a 1200 ms delay leaves a
          // comfortable observation window before the search completes.
          if (data.action === 'search' && data.payload.filters.q === 'recovery') {
            setTimeout(() => super.postMessage(data), 1200);
          } else super.postMessage(data);
        }
      };
    })();""")
    page = context.new_page()
    page.goto(url)
    page.evaluate("localStorage.setItem('acp-remember-range-v1','off')")
    page.wait_for_function("() => manifest && !manifestLoading && !document.querySelector('#start-load')?.disabled")
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && lastPage.total === 31")
    page.locator("#top-search").fill("recovery")
    page.locator("#top-search").press("Enter")
    page.locator("#search-skeleton").wait_for(state="visible", timeout=5000)
    # The freshness line is already visible while the skeleton is up: it
    # renders when the search starts, not when it succeeds.
    expect(page.locator("#result-freshness")).to_be_visible()
    measure = """() => ({
      rowTop: document.querySelector('#search-skeleton .skeleton-row')?.getBoundingClientRect().top ?? document.querySelector('#results .card')?.getBoundingClientRect().top,
      cardTop: document.querySelector('#results .card')?.getBoundingClientRect().top ?? null,
      controlsTop: document.querySelector('.result-controls').getBoundingClientRect().top,
      navHeight: document.querySelector('.result-navigation').getBoundingClientRect().height,
      pagerHidden: document.querySelector('#pager-top').hidden,
      pagerHeight: document.querySelector('#pager-top').hidden ? 0 : document.querySelector('#pager-top').getBoundingClientRect().height,
    })"""
    pending = page.evaluate(measure)
    assert pending["pagerHidden"]
    page.wait_for_function("() => lastPage.q === 'recovery' && lastPage.total === 25")
    page.wait_for_selector("#results .card")
    after = page.evaluate(measure)
    assert abs(after["cardTop"] - pending["rowTop"]) <= 1, (pending["rowTop"], after["cardTop"])
    assert abs(after["controlsTop"] - pending["controlsTop"]) <= 1, (pending["controlsTop"], after["controlsTop"])
    assert not after["pagerHidden"] and after["pagerHeight"] > 0
    assert abs(after["navHeight"] - after["pagerHeight"]) <= 1, (after["navHeight"], after["pagerHeight"])
    assert abs(pending["navHeight"] - after["navHeight"]) <= 1, (pending["navHeight"], after["navHeight"])
    # Same query, same page, scope cleared: loading the remaining shards
    # sets sharedKeys = null, which hides #search-all-loaded. The summary
    # row must stay the same height — before the fix it was 2.875px taller
    # in the scoped state, because the button was a plain .text-btn
    # (min-height var(--control-height), 40px) while the scope button is
    # 37.125px, so the scoped state sat 3px lower. The re-search after the
    # batch is delayed 1200ms by the init script, so wait it out.
    page.locator("#result-scope").click()
    page.locator("#load-all-btn").click()
    page.wait_for_function("() => document.querySelector('#search-all-loaded').hidden")
    page.wait_for_function("() => !batch")
    page.wait_for_timeout(2000)
    unscoped = page.evaluate(measure)
    assert abs(unscoped["cardTop"] - after["cardTop"]) <= 1, (after["cardTop"], unscoped["cardTop"])
    assert abs(unscoped["controlsTop"] - after["controlsTop"]) <= 1, (after["controlsTop"], unscoped["controlsTop"])
    context.close()
    print("PASS first search does not shift the results header (freshness at search start, one pager row reserved)")


def check_first_scope_expand(browser, url):
    # First visit: a top-bar search auto-loads the starter edition only.
    # The results must offer the widening step in place — visible on a
    # phone, naming the remaining editions and their download cost —
    # and one click must reach the whole library. Once everything is
    # loaded, the same button clears a narrowed scope instead.
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_fixture(context)
    page = context.new_page()
    page.goto(url)
    page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
    expect(page.locator("#start-description")).to_contain_text("NeurIPS 2026 · 6 篇（全库 8 篇）")
    page.fill("#top-search", "scope-sentinel")
    page.press("#top-search", "Enter")
    page.wait_for_function("() => !batch && loaded.size === 1 && lastPage.total === 1")
    expect(page.locator("#result-scope")).to_contain_text("NeurIPS 2026")
    action = page.locator("#search-all-loaded")
    expect(action).to_be_visible()
    expect(action).to_have_text("扩大到全库检索（再载入 2 届 · 约 1.5 MB）")
    action.click()
    page.wait_for_function("() => !batch && loaded.size === 3 && lastPage.total === 2")
    expect(action).to_be_hidden()
    assert page.evaluate("new URL(location.href).searchParams.get('scope') === null")
    expect(page.locator("#result-scope")).to_contain_text("全部已加载")
    # Narrow to one loaded edition (browse matrix): with the whole
    # library already here, the button now clears the scope instead.
    page.locator("[data-view='browse']").first.click()
    page.locator(".matrix-cell[data-key='icml/2025']").click()
    page.wait_for_function("() => successfulSearch?.scopeKeys.join(',') === 'icml/2025' && lastPage.total === 1")
    expect(action).to_be_visible()
    expect(action).to_have_text("在全部已加载论文中检索")
    action.click()
    page.wait_for_function("() => !sharedKeys && lastPage.total === 8")
    expect(action).to_be_hidden()
    context.close()
    print("PASS first-visit partial scope offers one-click expand to the whole library, with cost")

"""Reading List browser acceptance scenarios."""
from .fixture_support import *

def check_saved_paper_refresh(browser, url):
    context = fixture_context(browser, viewport={"width":390,"height":844})
    route_fixture(context)
    context.add_init_script("""(() => {
      const saved = {id:'neurips-2026-fixture0',venue:'NeurIPS',year:2026,title:'Saved snapshot title',authors:['Old Author'],abstract:'Saved snapshot abstract',track:'Main',topic:null,presentation:null,url:'https://example.com/old',pdf_url:null,doi:null,openreview_id:null};
      const second = {id:'neurips-2026-list-second',venue:'NeurIPS',year:2026,title:'Keep second paper',authors:['Author'],abstract:'Second snapshot',track:'Main',topic:null,presentation:null,url:null,pdf_url:null,doi:null,openreview_id:null};
      localStorage.setItem('acp-reading-list-v1', JSON.stringify([saved, second]));
      const NativeWorker = window.Worker;
      window.__releaseListShard = null;
      window.Worker = class extends NativeWorker {
        postMessage(request) {
          if (request.action === 'load' && request.payload.key === 'neurips/2026' && !window.__releaseListShard) {
            window.__releaseListShard = () => NativeWorker.prototype.postMessage.call(this, request);
            return;
          }
          NativeWorker.prototype.postMessage.call(this, request);
        }
      };
    })();""")
    page = context.new_page()
    page.goto(url+"?view=list&scope=neurips%2F2026")
    page.wait_for_function("() => window.__releaseListShard && window.readingList?.size === 2")
    expect(page.locator("#reading-list")).to_contain_text("Saved snapshot title")
    expect(page.locator("#reading-list")).to_contain_text("Keep second paper")
    page.locator("#reading-list [data-compare]").last.click()
    assert page.evaluate("compare.get('neurips-2026-fixture0')?.title === 'Saved snapshot title'")
    page.locator("#reading-list [data-detail]").last.click()
    expect(page.locator("#paper-title")).to_have_text("Saved snapshot title")
    expect(page.locator(".full-abstract")).to_contain_text("Saved snapshot abstract")
    page.evaluate("window.__releaseListShard()")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && window.readingList?.get('neurips-2026-fixture0')?.title.includes('Multi-Agent Debate') && compare.get('neurips-2026-fixture0')?.title.includes('Multi-Agent Debate') && document.querySelector('#paper-title')?.textContent.includes('Multi-Agent Debate')")
    expect(page.locator(".full-abstract")).to_contain_text("https://github.com/ielab/FeB4RAG")
    page.keyboard.press("Escape")
    expect(page.locator("#reading-list")).to_contain_text("Multi-Agent Debate for Researchers")
    assert page.locator("#reading-list .card").evaluate_all("rows=>rows.map(row=>row.dataset.id)") == ["neurips-2026-list-second", "neurips-2026-fixture0"]
    page.locator("#reading-list [data-detail]").last.click()
    expect(page.locator("#paper-title")).to_contain_text("Multi-Agent Debate for Researchers")
    expect(page.locator(".full-abstract")).to_contain_text("https://github.com/ielab/FeB4RAG")
    page.keyboard.press("Escape")
    assert page.evaluate("JSON.parse(localStorage.getItem('acp-reading-list-v1')).map(p=>p.id)") == ["neurips-2026-fixture0", "neurips-2026-list-second"]
    page.locator(".workspace-nav [data-view='search']").click()
    page.locator("#top-search").fill("multi")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch?.filters.q === 'multi' && lastPage.total === 3")
    # By id, not position: relevance tie-breaks order by title words, and
    # clicking fixture0's own button would toggle it out of the compare set.
    page.locator("#results [data-compare='neurips-2026-fixture1']").click()
    assert page.evaluate("compare.get('neurips-2026-fixture0')?.title === 'Multi-Agent Debate for Researchers scope-sentinel'")
    page.locator("#compare-open-btn").click()
    with page.expect_download() as compare_result:
        page.locator("#compare-export").click()
    compare_content = compare_result.value.path().read_text(encoding="utf-8")
    assert "Multi-Agent Debate for Researchers scope-sentinel" in compare_content
    assert "Saved snapshot abstract" not in compare_content
    assert "https://github.com/ielab/FeB4RAG" in compare_content
    page.keyboard.press("Escape")
    page.locator(".workspace-nav [data-view='list']").click()
    page.locator("#export-list-btn").click()
    page.locator("#export-kind").select_option("json")
    with page.expect_download() as result:
        page.locator("#export-download").click()
    exported = json.loads(result.value.path().read_text(encoding="utf-8"))
    assert [paper["id"] for paper in exported] == ["neurips-2026-list-second", "neurips-2026-fixture0"]
    assert exported[1]["title"] == "Multi-Agent Debate for Researchers scope-sentinel"
    assert "Saved snapshot abstract" not in exported[1]["abstract"]
    context.close()
    print("PASS saved paper snapshot refresh preserves list order")

def check_reading_list_order(browser, url):
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_fixture(context)
    page = context.new_page()
    page.goto(url)
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && successfulSearch?.keys.length === 1")
    page.locator("#top-search").fill("multi")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch?.filters.q === 'multi' && lastPage.total === 3")

    ids = ["neurips-2026-fixture0", "neurips-2026-fixture1", "neurips-2026-fixture5"]
    for identifier in ids:
        button = page.locator(f"#results [data-list='{identifier}']")
        button.click()
        expect(button).to_have_attribute("aria-pressed", "true")
    reordered = [ids[0], ids[2], ids[1]]
    for _ in range(2):
        button = page.locator(f"#results [data-list='{ids[1]}']")
        button.click()
        expect(button).to_have_attribute("aria-pressed", "false" if _ == 0 else "true")
    assert page.evaluate("JSON.parse(localStorage.getItem('acp-reading-list-v1')).map(p=>p.id)") == reordered

    page.locator(".workspace-nav [data-view='list']").click()
    visible_order = [ids[1], ids[2], ids[0]]
    assert page.locator("#reading-list .card").evaluate_all("rows=>rows.map(row=>row.dataset.id)") == visible_order
    page.locator("#reading-list [data-detail]").first.click()
    expect(page.locator("#reader-context")).to_have_text("第 1 / 3 篇")
    page.locator("#modal-next").click()
    expect(page.locator("#paper-title")).to_contain_text(TITLES[5])
    expect(page.locator("#reader-context")).to_have_text("第 2 / 3 篇")
    page.keyboard.press("Escape")

    for kind in ("json", "csv", "bib", "ris", "md"):
        page.locator("#export-list-btn").click()
        expect(page.locator("#export-description")).to_contain_text("清单顺序")
        page.locator("#export-kind").select_option(kind)
        with page.expect_download() as result:
            page.locator("#export-download").click()
        payload = result.value.path().read_text(encoding="utf-8")
        if kind == "json":
            order = [paper["id"] for paper in json.loads(payload)]
        elif kind == "csv":
            order = [paper["id"] for paper in csv.DictReader(io.StringIO(payload))]
        elif kind == "bib":
            order = [entry.fields_dict["title"].value for entry in bibtexparser.parse_string(payload).entries]
            titles = [next(row[3] for row in ROWS if row[0] == identifier) for identifier in visible_order]
            assert order == titles, order
            continue
        elif kind == "ris":
            order = [block.splitlines()[0].removeprefix("TI  - ") for block in payload.split("TY  - CONF\n")[1:]]
            # TI carries the cleaned title (cleanLatex): same text as the
            # reader shows, with layout whitespace collapsed and trimmed —
            # the fixture's long title ends in a trailing space the export
            # drops, so compare against the stripped source titles.
            titles = [next(row[3].strip() for row in ROWS if row[0] == identifier) for identifier in visible_order]
            assert order == titles, order
            continue
        else:
            order = [line.removeprefix("## ") for line in payload.splitlines() if line.startswith("## ")]
            titles = [next(row[3] for row in ROWS if row[0] == identifier) for identifier in visible_order]
            assert order == titles, order
            continue
        assert order == visible_order, (kind, order)
    page.reload()
    expect(page.locator("#reading-list .card")).to_have_count(3)
    assert page.locator("#reading-list .card").evaluate_all("rows=>rows.map(row=>row.dataset.id)") == visible_order
    context.close()
    print("PASS reading-list display, navigation and all export formats share one order")

def check_reading_list_chunk_order(browser, url):
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_fixture(context)
    page = context.new_page()
    page.goto(url + "?view=list")
    expect(page.locator("#reading-list-panel")).to_be_visible()

    def items(size):
        return [{"id": "neurips-2026-list-item-" + str(i).zfill(3), "venue": "NeurIPS", "year": 2026,
                 "title": "Saved paper " + str(i).zfill(3), "authors": ["Author " + str(i)],
                 "abstract": "Abstract " + str(i), "track": "Main", "topic": None, "presentation": None,
                 "url": "https://example.com/" + str(i), "pdf_url": None, "doi": None, "openreview_id": None}
                for i in range(size)]

    for size in (0, 1, 39, 40, 41, 80, 81, 200, 500):
        papers = items(size)
        # Leaving and re-entering the list resets the revealed page.
        page.locator(".workspace-nav [data-view='search']").click()
        page.evaluate("""papers => {
          window.readingList = new Map(papers.map(paper => [paper.id, paper]));
          localStorage.setItem('acp-reading-list-v1', JSON.stringify(papers));
          renderReadingList();
        }""", papers)
        page.locator(".workspace-nav [data-view='list']").click()
        # The list reveals one page (50) at a time; order is asserted over
        # the fully revealed list, and the first page is the newest 50.
        first_page = min(size, 50)
        page.wait_for_function("(size) => { const list = document.querySelector('#reading-list'); return list.querySelectorAll(':scope > .card').length === size && !list.hasAttribute('aria-busy'); }", arg=first_page)
        if size == 500:
            # Export covers the whole visible set, not the revealed page.
            page.locator("#export-list-btn").click()
            page.locator("#export-kind").select_option("json")
            with page.expect_download() as result:
                page.locator("#export-download").click()
            exported = json.loads(result.value.path().read_text(encoding="utf-8"))
            assert [paper["id"] for paper in exported] == [paper["id"] for paper in reversed(papers)]
        if size > 50:
            expect(page.locator("#list-more-btn")).to_contain_text(f"已显示 50 / {size} 篇")
            while page.locator("#list-more").is_visible():
                page.locator("#list-more-btn").click()
                page.wait_for_function("() => !document.querySelector('#reading-list').hasAttribute('aria-busy')")
        page.wait_for_function("(size) => document.querySelectorAll('#reading-list .card').length === size", arg=size)
        actual = page.locator("#reading-list .card").evaluate_all("rows => rows.map(row => row.dataset.id)")
        expected = [paper["id"] for paper in reversed(papers)]
        assert actual == expected, {"size": size, "first": actual[:3], "last": actual[-3:]}
        if size == 41:
            page.locator("#reading-list [data-detail]").first.click()
            expect(page.locator("#paper-title")).to_have_text("Saved paper 040")
            expect(page.locator("#reader-context")).to_have_text("第 1 / 41 篇")
            page.locator("#modal-next").click()
            expect(page.locator("#paper-title")).to_have_text("Saved paper 039")
            expect(page.locator("#reader-context")).to_have_text("第 2 / 41 篇")
            page.locator("#modal-prev").click()
            expect(page.locator("#paper-title")).to_have_text("Saved paper 040")
            page.keyboard.press("Escape")
    context.close()
    print("PASS reading-list reveals a page at a time, complete order and 500-item export intact")

def check_refresh_uses_current_membership(browser, url):
    target = {"id": ROWS[0][0], "venue": ROWS[0][1], "year": ROWS[0][2],
              "title": "Old saved title", "authors": ROWS[0][4], "abstract": "Old saved abstract",
              "track": ROWS[0][6], "topic": ROWS[0][7], "presentation": ROWS[0][8],
              "url": ROWS[0][9], "pdf_url": ROWS[0][10], "doi": ROWS[0][11], "openreview_id": ROWS[0][12]}
    unrelated = {"id": ROWS[1][0], "venue": ROWS[1][1], "year": ROWS[1][2],
                 "title": ROWS[1][3], "authors": ROWS[1][4], "abstract": ROWS[1][5],
                 "track": ROWS[1][6], "topic": ROWS[1][7], "presentation": ROWS[1][8],
                 "url": ROWS[1][9], "pdf_url": ROWS[1][10], "doi": ROWS[1][11], "openreview_id": ROWS[1][12]}
    current = dict(target, title=ROWS[0][3], abstract=ROWS[0][5])

    def run(mode):
        context = fixture_context(browser, viewport={"width": 1440, "height": 900})
        route_fixture(context)
        context.add_init_script("localStorage.setItem('acp-reading-list-v1', " + json.dumps(json.dumps([target])) + ");")
        first = context.new_page()
        first.add_init_script("""(() => {
          window.__holdRefreshCommit = false;
          window.__refreshQueued = false;
          const locks = {request(name, callback) {
            if (name === 'acp-reading-list-v1' && window.__holdRefreshCommit) {
              window.__holdRefreshCommit = false;
              window.__refreshQueued = true;
              return new Promise((resolve, reject) => {
                window.__releaseRefresh = () => Promise.resolve(callback({name})).then(resolve, reject);
              });
            }
            return Promise.resolve().then(() => callback({name}));
          }};
          Object.defineProperty(navigator, 'locks', {configurable:true, value:locks});
        })();""")
        first.goto(url + "?view=list")
        first.wait_for_function("() => typeof window.manifest !== \"undefined\" && !window.manifestLoading && window.readingList?.has('neurips-2026-fixture0')")
        first.locator("#reading-list [data-compare]").click()
        first.evaluate("window.__holdRefreshCommit = true; startBatch(['neurips/2026'], 'metadata refresh race')")
        first.wait_for_function("() => window.__refreshQueued")

        second = context.new_page()
        second.goto(url + "?view=list")
        second.wait_for_function("() => window.readingList?.has('neurips-2026-fixture0')")
        if mode == "clear":
            second.locator("#clear-list-btn").click()
            second.locator("#confirm-clear-list").click()
            second.wait_for_function("() => window.readingList?.size === 0")
        else:
            second.locator("#reading-list [data-list='neurips-2026-fixture0']").click()
            second.wait_for_function("() => !window.readingList?.has('neurips-2026-fixture0')")
        if mode == "unrelated":
            second.evaluate("(paper) => updateReadingList(() => window.readingList.set(paper.id, paper))", unrelated)
            second.wait_for_function("() => window.readingList?.has('neurips-2026-fixture1')")
        elif mode == "readd":
            second.evaluate("(paper) => updateReadingList(() => window.readingList.set(paper.id, paper))", current)
            second.wait_for_function("() => window.readingList?.has('neurips-2026-fixture0')")
        first.evaluate("compare.delete('neurips-2026-fixture0'); renderCompareTray();")
        first.evaluate("window.__releaseRefresh()")
        first.wait_for_function("() => !batch")
        if mode == "unrelated":
            actual = first.evaluate("JSON.parse(localStorage.getItem('acp-reading-list-v1')).map(p => p.id)")
            assert actual == ["neurips-2026-fixture1"], actual
        elif mode == "clear":
            actual = first.evaluate("JSON.parse(localStorage.getItem('acp-reading-list-v1') || '[]')")
            assert actual == [], actual
        else:
            first.wait_for_function("() => [...(window.readingList?.keys() ?? [])].join(',') === 'neurips-2026-fixture0'")
            saved = first.evaluate("JSON.parse(localStorage.getItem('acp-reading-list-v1'))")
            assert [paper["id"] for paper in saved] == ["neurips-2026-fixture0"]
            assert saved[0]["title"] == ROWS[0][3]
        assert not first.evaluate("compare.has('neurips-2026-fixture0')")
        context.close()

    run("unrelated")
    run("clear")
    run("readd")
    print("PASS delayed shard refresh respects removal, clear, unrelated add and same-paper re-add")

def check_reading_list_causality(browser, url):
    context = fixture_context(browser, viewport={"width":1440,"height":900})
    context.add_init_script("localStorage.setItem('acp-remember-range-v1','off');")
    route_fixture(context)
    first, second = context.new_page(), context.new_page()
    for page in (first, second):
        page.goto(url)
        page.locator("#start-load").click()
        page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
        page.locator("#top-search").fill("multi")
        page.locator("#top-search").press("Enter")
        page.wait_for_function("() => successfulSearch && lastPage.total === 3")
        page.evaluate("""() => {
          window.__listWrites = 0;
          const nativeSet = Storage.prototype.setItem;
          Storage.prototype.setItem = function (key, value) {
            if (key === 'acp-reading-list-v1') window.__listWrites++;
            return nativeSet.call(this, key, value);
          };
        }""")

    x, y = first.locator("#results .card").evaluate_all("rows=>rows.slice(0,2).map(row=>row.dataset.id)")
    same = first.locator("#results .card").nth(2).get_attribute("data-id")
    first.evaluate("""() => {
      navigator.locks.request('acp-reading-list-v1', () => new Promise(resolve => { window.releaseListLock = resolve; }));
    }""")
    first.wait_for_function("() => !!window.releaseListLock")
    first.locator("#results [data-list='" + same + "']").click()
    second.locator("#results [data-list='" + same + "']").click()
    first.evaluate("releaseListLock()")
    for page in (first, second):
        page.wait_for_function("id => JSON.parse(localStorage.getItem('acp-reading-list-v1') || '[]').filter(p=>p.id===id).length===1 && window.readingList?.has(id)", arg=same)
    first.locator("#results [data-list='" + same + "']").click()
    for page in (first, second):
        page.wait_for_function("id => !window.readingList?.has(id) && !JSON.parse(localStorage.getItem('acp-reading-list-v1') || '[]').some(p=>p.id===id)", arg=same)
    first.locator("#results [data-list='" + x + "']").click()
    second.wait_for_function("(id) => window.readingList?.has(id)", arg=x)
    second.locator("#results [data-list='" + x + "']").click()
    first.wait_for_function("() => window.readingList?.size === 0 && JSON.parse(localStorage.getItem('acp-reading-list-v1') || '[]').length === 0")
    second.wait_for_function("() => window.readingList?.size === 0 && JSON.parse(localStorage.getItem('acp-reading-list-v1') || '[]').length === 0")

    first.locator("#results [data-list='" + x + "']").click()
    second.wait_for_function("(id) => window.readingList?.has(id)", arg=x)
    first.locator(".workspace-nav [data-view='list']").click()
    first.locator("#clear-list-btn").click()
    first.locator("#confirm-clear-list").click()
    second.wait_for_function("() => window.readingList?.size === 0")
    second.locator("#results [data-list='" + y + "']").click()
    first.wait_for_function("(id) => [...(window.readingList?.keys() ?? [])].join(',') === id", arg=y)
    second.wait_for_function("(id) => [...(window.readingList?.keys() ?? [])].join(',') === id", arg=y)

    third = context.new_page()
    third.goto(url + "?view=list")
    third.wait_for_function("(id) => [...(window.readingList?.keys() ?? [])].join(',') === id", arg=y)
    first.wait_for_function("() => pendingReadingListClear === false && pendingReadingListChanges.size === 0")
    second.wait_for_function("() => pendingReadingListClear === false && pendingReadingListChanges.size === 0")
    for page in (first, second, third):
        if page.evaluate("view") != "list":
            page.locator(".workspace-nav [data-view='list']").click()
        assert page.locator("#reading-list .card").evaluate_all("rows=>rows.map(row=>row.dataset.id)") == [y]
    write_counts = [page.evaluate("__listWrites") for page in (first, second)]
    for page in (first, second):
        page.evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
    assert [page.evaluate("__listWrites") for page in (first, second)] == write_counts
    context.close()

    fallback = fixture_context(browser, viewport={"width":1440,"height":900})
    fallback.add_init_script("Object.defineProperty(navigator, 'locks', {configurable:true, value:undefined});")
    fallback.add_init_script("localStorage.setItem('acp-remember-range-v1','off');")
    route_fixture(fallback)
    first, second = fallback.new_page(), fallback.new_page()
    for page in (first, second):
        page.goto(url)
        page.locator("#start-load").click()
        page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
        page.locator("#top-search").fill("multi")
        page.locator("#top-search").press("Enter")
        page.wait_for_function("() => successfulSearch && lastPage.total === 3")
        page.evaluate("""() => {
          window.__listWrites = 0;
          const nativeSet = Storage.prototype.setItem;
          Storage.prototype.setItem = function (key, value) {
            if (key === 'acp-reading-list-v1') window.__listWrites++;
            return nativeSet.call(this, key, value);
          };
        }""")
    x, y = first.locator("#results .card").evaluate_all("rows=>rows.slice(0,2).map(row=>row.dataset.id)")
    first.locator("#results [data-list='" + x + "']").click()
    second.wait_for_function("(id) => window.readingList?.has(id)", arg=x)
    second.locator("#results [data-list='" + x + "']").click()
    first.wait_for_function("() => window.readingList?.size === 0 && JSON.parse(localStorage.getItem('acp-reading-list-v1') || '[]').length === 0")
    second.wait_for_function("() => window.readingList?.size === 0 && pendingReadingListChanges.size === 0 && pendingReadingListClear === false")
    first.locator("#results [data-list='" + x + "']").click()
    second.wait_for_function("(id) => window.readingList?.has(id)", arg=x)
    first.locator(".workspace-nav [data-view='list']").click()
    first.locator("#clear-list-btn").click()
    first.locator("#confirm-clear-list").click()
    second.wait_for_function("() => window.readingList?.size === 0")
    second.locator("#results [data-list='" + y + "']").click()
    first.wait_for_function("(id) => [...(window.readingList?.keys() ?? [])].join(',') === id", arg=y)
    second.wait_for_function("(id) => [...(window.readingList?.keys() ?? [])].join(',') === id && pendingReadingListChanges.size === 0 && pendingReadingListClear === false", arg=y)
    assert first.evaluate("JSON.parse(localStorage.getItem('acp-reading-list-v1')).map(p=>p.id)") == [y]
    for page in (first, second):
        if page.evaluate("view") != "list":
            page.locator(".workspace-nav [data-view='list']").click()
        assert page.locator("#reading-list .card").evaluate_all("rows=>rows.map(row=>row.dataset.id)") == [y]
    write_counts = [page.evaluate("__listWrites") for page in (first, second)]
    for page in (first, second):
        page.evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
    assert [page.evaluate("__listWrites") for page in (first, second)] == write_counts
    fallback.close()
    print("PASS cross-tab remove and clear-then-add operations converge")


def check_reading_list_limit(browser, url):
    # P1-16: the list stores full snapshots in localStorage, so it is capped
    # at 500. At the cap a new add is refused with a reason (never evicted);
    # removing a paper re-enables adding; a list already over the cap (saved
    # before the cap existed) stays readable and removable.
    def seed_items(size):
        return [{"id": "limit-seed-" + str(i).zfill(3), "venue": "NeurIPS", "year": 2026,
                 "title": "Seed paper " + str(i).zfill(3), "authors": ["Seed Author"],
                 "abstract": "Seed abstract", "track": "Main", "topic": None, "presentation": None,
                 "url": None, "pdf_url": None, "doi": None, "openreview_id": None}
                for i in range(size)]

    def seed_context(size):
        context = fixture_context(browser, viewport={"width": 1440, "height": 900})
        context.add_init_script(
            "localStorage.setItem('acp-reading-list-v1', " + json.dumps(json.dumps(seed_items(size))) + ");")
        route_fixture(context)
        return context

    context = seed_context(500)
    page = context.new_page()
    page.goto(url)
    page.wait_for_function("() => window.readingList?.size === 500")
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && successfulSearch?.keys.length === 1")
    page.locator("#top-search").fill("multi")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch?.filters.q === 'multi' && lastPage.total === 3")
    first_button = page.locator("#results [data-list='neurips-2026-fixture0']")
    first_button.click()
    page.wait_for_function("() => document.querySelector('#toast').textContent.includes('已满')", timeout=2000)
    assert "500" in page.locator("#toast").inner_text()
    assert page.evaluate("window.readingList?.size") == 500
    assert len(json.loads(page.evaluate("localStorage.getItem('acp-reading-list-v1')"))) == 500
    expect(first_button).to_have_attribute("aria-pressed", "false")

    page.locator(".workspace-nav [data-view='list']").click()
    page.wait_for_function("() => document.querySelectorAll('#reading-list .card').length === 50 && !document.querySelector('#reading-list').hasAttribute('aria-busy')", timeout=60_000)
    expect(page.locator("#list-more-btn")).to_contain_text("已显示 50 / 500 篇")
    expect(page.locator("#reading-summary")).to_contain_text("500 篇论文")
    expect(page.locator("#reading-summary")).to_contain_text("已满")
    page.locator("#reading-list [data-list='limit-seed-499']").click()
    page.wait_for_function("() => window.readingList?.size === 499")
    assert "已满" not in page.locator("#reading-summary").inner_text()

    page.locator(".workspace-nav [data-view='search']").click()
    page.wait_for_function("() => successfulSearch?.filters.q === 'multi' && lastPage.total === 3")
    first_button.click()
    page.wait_for_function("() => window.readingList?.size === 500")
    page.wait_for_function("() => document.querySelector('#toast').textContent.includes('已加入阅读清单')", timeout=2000)
    assert page.evaluate("window.readingList?.has('neurips-2026-fixture0')")
    assert len(json.loads(page.evaluate("localStorage.getItem('acp-reading-list-v1')"))) == 500
    context.close()

    # Over-cap legacy data: readable, removable, but not addable.
    context = seed_context(501)
    page = context.new_page()
    page.goto(url + "?view=list")
    page.wait_for_function("() => window.readingList?.size === 501")
    page.wait_for_function("() => document.querySelectorAll('#reading-list .card').length === 50 && !document.querySelector('#reading-list').hasAttribute('aria-busy')", timeout=60_000)
    expect(page.locator("#reading-summary")).to_contain_text("501 篇论文")
    expect(page.locator("#reading-summary")).to_contain_text("已满")
    page.locator(".workspace-nav [data-view='search']").click()
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && successfulSearch?.keys.length === 1")
    page.locator("#top-search").fill("multi")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch?.filters.q === 'multi' && lastPage.total === 3")
    page.locator("#results [data-list='neurips-2026-fixture0']").click()
    page.wait_for_function("() => document.querySelector('#toast').textContent.includes('已满')", timeout=2000)
    assert page.evaluate("window.readingList?.size") == 501
    page.locator(".workspace-nav [data-view='list']").click()
    page.wait_for_function("() => document.querySelectorAll('#reading-list .card').length === 50 && !document.querySelector('#reading-list').hasAttribute('aria-busy')", timeout=60_000)
    page.locator("#reading-list [data-list='limit-seed-500']").click()
    page.wait_for_function("() => window.readingList?.size === 500")
    page.locator(".workspace-nav [data-view='search']").click()
    page.wait_for_function("() => successfulSearch?.filters.q === 'multi' && lastPage.total === 3")
    # Still at the cap after one removal: the add is refused again.
    page.locator("#results [data-list='neurips-2026-fixture0']").click()
    page.wait_for_function("() => document.querySelector('#toast').textContent.includes('已满')", timeout=2000)
    assert page.evaluate("window.readingList?.size") == 500
    assert not page.evaluate("window.readingList?.has('neurips-2026-fixture0')")
    page.locator(".workspace-nav [data-view='list']").click()
    page.wait_for_function("() => document.querySelectorAll('#reading-list .card').length === 50 && !document.querySelector('#reading-list').hasAttribute('aria-busy')", timeout=60_000)
    page.locator("#reading-list [data-list='limit-seed-499']").click()
    page.wait_for_function("() => window.readingList?.size === 499")
    page.locator(".workspace-nav [data-view='search']").click()
    page.wait_for_function("() => successfulSearch?.filters.q === 'multi' && lastPage.total === 3")
    page.locator("#results [data-list='neurips-2026-fixture0']").click()
    page.wait_for_function("() => window.readingList?.size === 500 && window.readingList?.has('neurips-2026-fixture0')")
    context.close()
    print("PASS reading-list cap refuses adds at 500, re-enables after removal, and keeps over-cap legacy data readable")

def check_reading_list_cap_concurrency(browser, url):
    # The 500 cap is enforced inside the locked update, after re-reading
    # storage — not as a pre-lock check. Two adds racing at 499 must end at
    # exactly 500 with one refused ("已满"): dispatched synchronously in one
    # tab, and from two tabs sharing the same seed.
    def seed_items(size):
        return [{"id": "limit-seed-" + str(i).zfill(3), "venue": "NeurIPS", "year": 2026,
                 "title": "Seed paper " + str(i).zfill(3), "authors": ["Seed Author"],
                 "abstract": "Seed abstract", "track": "Main", "topic": None, "presentation": None,
                 "url": None, "pdf_url": None, "doi": None, "openreview_id": None}
                for i in range(size)]

    def seed_context(size):
        context = fixture_context(browser, viewport={"width": 1440, "height": 900})
        context.add_init_script(
            "localStorage.setItem('acp-reading-list-v1', " + json.dumps(json.dumps(seed_items(size))) + ");")
        route_fixture(context)
        return context

    def load_multi(page):
        # URL-driven: the explicit scope loads and the query runs without
        # racing the saved-range restore, which hides #start-load mid-flight
        # (Firefox hit that race: the button was visible at the wait, then
        # the restore hid it before the click landed).
        page.goto(url + "?q=multi&scope=neurips%2F2026")
        page.wait_for_function("() => window.readingList?.size === 499")
        page.wait_for_function("() => successfulSearch?.filters.q === 'multi' && lastPage.total === 3")

    # Leg 1: two adds dispatched synchronously in one tab.
    context = seed_context(499)
    page = context.new_page()
    load_multi(page)
    page.evaluate("""() => {
      document.querySelector("#results [data-list='neurips-2026-fixture0']").click();
      document.querySelector("#results [data-list='neurips-2026-fixture1']").click();
    }""")
    page.wait_for_function("() => window.readingList?.size === 500")
    page.wait_for_timeout(500)
    assert page.evaluate("window.readingList?.size") == 500
    assert len(json.loads(page.evaluate("localStorage.getItem('acp-reading-list-v1')"))) == 500
    assert page.evaluate("[window.readingList?.has('neurips-2026-fixture0'), window.readingList?.has('neurips-2026-fixture1')].filter(Boolean).length") == 1
    page.wait_for_function("() => document.querySelector('#toast').textContent.includes('已满')", timeout=2000)
    context.close()

    # Leg 2: two tabs racing from the same 499 seed.
    context = seed_context(499)
    first = context.new_page()
    load_multi(first)
    second = context.new_page()
    load_multi(second)
    first.evaluate("() => document.querySelector(\"#results [data-list='neurips-2026-fixture0']\").click()")
    second.evaluate("() => document.querySelector(\"#results [data-list='neurips-2026-fixture1']\").click()")
    first.wait_for_function("() => window.readingList?.size === 500", timeout=5000)
    second.wait_for_function("() => window.readingList?.size === 500", timeout=5000)
    first.wait_for_timeout(500)
    assert first.evaluate("window.readingList?.size") == 500
    assert second.evaluate("window.readingList?.size") == 500
    assert len(json.loads(first.evaluate("localStorage.getItem('acp-reading-list-v1')"))) == 500
    assert first.evaluate("[window.readingList?.has('neurips-2026-fixture0'), window.readingList?.has('neurips-2026-fixture1')].filter(Boolean).length") == 1
    # Which tab wins the lock is not deterministic: the clicks are issued
    # sequentially, but the first tab's locked update can still be queued
    # behind its own storage-event reconcile when the second click lands,
    # so either tab may be the refused one (Firefox CI timed out twice
    # waiting for 已满 on the second tab while the first held it). The
    # contract is exactly one refusal, announced on the losing tab — and
    # the toast clears after 3.8s, so poll both tabs promptly.
    refused = None
    for _ in range(50):
        for tab in (first, second):
            if "已满" in tab.evaluate("document.querySelector('#toast').textContent"):
                refused = tab
                break
        if refused is not None:
            break
        first.wait_for_timeout(100)
    assert refused is not None, "neither tab announced the cap refusal"
    context.close()
    print("PASS reading-list cap holds under concurrent adds (same tab and two tabs)")


def check_reading_list_cap_no_lock_pending(browser, url):
    # The 500 cap is also enforced when the no-Web-Locks fallback re-applies
    # a pending add: a storage event (mergePendingChanges) or a later bare
    # update (applyPendingReadingListChanges) must drop the add, not push a
    # full list to 501 and persist it. The drop is announced, because the
    # add was already announced as saved when it was recorded.
    def seed_items(size):
        return [{"id": "limit-seed-" + str(i).zfill(3), "venue": "NeurIPS", "year": 2026,
                 "title": "Seed paper " + str(i).zfill(3), "authors": ["Seed Author"],
                 "abstract": "Seed abstract", "track": "Main", "topic": None, "presentation": None,
                 "url": None, "pdf_url": None, "doi": None, "openreview_id": None}
                for i in range(size)]

    keys = ["id", "venue", "year", "title", "authors", "abstract", "track",
            "topic", "presentation", "url", "pdf_url", "doi", "openreview_id"]
    pending0 = dict(zip(keys, ROWS[0]))
    pending1 = dict(zip(keys, ROWS[1]))

    context = fixture_context(browser, viewport={"width": 1440, "height": 900})
    context.add_init_script("Object.defineProperty(navigator, 'locks', {configurable:true, value:undefined});")
    context.add_init_script(
        "localStorage.setItem('acp-reading-list-v1', " + json.dumps(json.dumps(seed_items(500))) + ");")
    route_fixture(context)
    page = context.new_page()
    page.goto(url + "?q=multi&scope=neurips%2F2026")
    page.wait_for_function("() => window.readingList?.size === 500 && !navigator.locks")
    page.wait_for_function("() => successfulSearch?.filters.q === 'multi' && lastPage.total === 3")

    # Leg 1: another tab's write fires a storage event; the reconcile must
    # drop the pending add instead of re-applying it over a full list.
    second = context.new_page()
    second.goto(url)
    second.wait_for_function("() => window.readingList?.size === 500")
    page.evaluate("(paper) => pendingReadingListChanges.set(paper.id, paper)", pending0)
    assert page.evaluate("pendingReadingListChanges.size") == 1
    second.evaluate("""() => {
      const list = JSON.parse(localStorage.getItem('acp-reading-list-v1'));
      list[0] = {...list[0], title: list[0].title + ' (edited in another tab)'};
      localStorage.setItem('acp-reading-list-v1', JSON.stringify(list));
    }""")
    page.wait_for_function("() => pendingReadingListChanges.size === 0", timeout=5000)
    page.wait_for_timeout(500)
    assert page.evaluate("window.readingList?.size") == 500
    assert len(json.loads(page.evaluate("localStorage.getItem('acp-reading-list-v1')"))) == 500
    assert not page.evaluate("window.readingList?.has('neurips-2026-fixture0')")
    toast = page.locator("#toast").inner_text()
    assert "未能保存" in toast and "500" in toast, toast

    # Leg 2: a stale pending add re-applied by a bare no-lock update.
    page.evaluate("(paper) => pendingReadingListChanges.set(paper.id, paper)", pending1)
    page.evaluate("async () => { await updateReadingList(() => {}); }")
    page.wait_for_timeout(500)
    assert page.evaluate("window.readingList?.size") == 500
    assert len(json.loads(page.evaluate("localStorage.getItem('acp-reading-list-v1')"))) == 500
    assert not page.evaluate("window.readingList?.has('neurips-2026-fixture1')")
    assert page.evaluate("pendingReadingListChanges.size") == 0
    toast = page.locator("#toast").inner_text()
    assert "未能保存" in toast and "500" in toast, toast
    context.close()
    print("PASS no-lock pending adds are dropped at the 500 cap, not re-applied over it")


def check_export_provenance(browser, url):
    # Exports carry provenance (section 3.5): the file itself says when it
    # was exported, from which query, against which index version, and how
    # many papers it holds — in each format's own comment syntax. CSV has
    # none, so the facts ride as trailing columns; JSON stays a bare array.
    from datetime import datetime
    manifest = json.loads(json.dumps(MANIFEST))
    manifest["revision"] = "a" * 40
    manifest["updated"] = "2026-12-06"
    keys = ["id", "venue", "year", "title", "authors", "abstract", "track",
            "topic", "presentation", "url", "pdf_url", "doi", "openreview_id"]
    papers = [dict(zip(keys, row)) for row in ROWS[:3]]
    context = fixture_context(browser, viewport={"width": 1440, "height": 900})
    route_fixture(context, manifest=manifest)
    page = context.new_page()
    page.goto(url + "?view=list")
    page.wait_for_function("() => typeof window.renderReadingList === 'function'")
    page.evaluate("""papers => {
      window.readingList = new Map(papers.map(paper => [paper.id, paper]));
      localStorage.setItem('acp-reading-list-v1', JSON.stringify(papers));
      window.renderReadingList();
    }""", papers)
    page.wait_for_function("() => document.querySelectorAll('#reading-list .card').length === 3")

    def list_download(kind):
        page.locator("#export-list-btn").click()
        page.locator("#export-kind").select_option(kind)
        with page.expect_download() as result:
            page.locator("#export-download").click()
        return result.value.path().read_text(encoding="utf-8")

    def assert_iso_stamp(line, prefix):
        stamp = line.removeprefix(prefix)
        datetime.fromisoformat(stamp.replace("Z", "+00:00"))

    bib = list_download("bib")
    assert bib.startswith("% Exported from AI Conference Papers\n"), bib[:80]
    assert_iso_stamp(next(line for line in bib.splitlines() if line.startswith("% Exported at: ")), "% Exported at: ")
    assert f"% Source: {url}?view=list" in bib, bib.splitlines()[:4]
    assert "% Index: " + "a" * 40 + " (updated 2026-12-06)" in bib
    assert "% Papers: 3" in bib
    assert len(bibtexparser.parse_string(bib).entries) == 3

    ris = list_download("ris")
    assert ris.startswith("# Exported from AI Conference Papers\n"), ris[:80]
    assert f"# Index: " + "a" * 40 + " (updated 2026-12-06)" in ris
    assert "Papers: 3" in ris
    assert ris.count("TY  - CONF") == 3

    md = list_download("md")
    assert md.startswith("<!--\nExported from AI Conference Papers\n"), md[:80]
    assert "Index: " + "a" * 40 + " (updated 2026-12-06)" in md
    assert md.count("## ") == 3

    csv_text = list_download("csv")
    assert csv_text.splitlines()[0] == "id,venue,year,title,authors,track,topic,presentation,url,pdf_url,doi,openreview_id,abstract,title_zh,abstract_zh,note,exported_at,index_revision,query_url"
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(rows) == 3
    assert len({row["exported_at"] for row in rows}) == 1
    assert_iso_stamp(rows[0]["exported_at"], "")
    assert {row["index_revision"] for row in rows} == {"a" * 40}
    assert {row["query_url"] for row in rows} == {url + "?view=list"}
    # Translation and note columns are always present, empty until a
    # paper is translated or noted.
    assert {row["title_zh"] for row in rows} == {""}
    assert {row["abstract_zh"] for row in rows} == {""}
    assert {row["note"] for row in rows} == {""}

    payload = list_download("json")
    parsed = json.loads(payload)
    assert isinstance(parsed, list) and len(parsed) == 3

    # Results export: the source is the live search URL, and the dialog
    # names the index version before the download starts.
    page.goto(url + "?q=scope-sentinel&scope=neurips%2F2026")
    page.wait_for_function("() => !batch && lastPage.total === 1")
    page.locator("#results-menu summary").click()
    page.locator("#export-results-btn").click()
    expect(page.locator("#export-description")).to_contain_text("数据版本：aaaaaaa（2026-12-06 更新）")
    page.locator("#export-kind").select_option("bib")
    with page.expect_download() as result:
        page.locator("#export-download").click()
    bib = result.value.path().read_text(encoding="utf-8")
    assert "% Source: " + url + "?q=scope-sentinel&scope=neurips%2F2026" in bib, bib.splitlines()[:4]
    assert "% Papers: 1" in bib
    assert bib.count("@inproceedings{") == 1
    context.close()
    print("PASS exports carry provenance headers (bib/ris/md), csv columns, and the dialog names the index version")


def check_export_refresh_race(browser, url):
    # Export provenance must describe the snapshot actually exported. Two
    # orderings guard it: the header is captured before export-start is
    # issued (so a refresh landing while it is in flight cannot stamp the
    # file with the new revision while its rows are the old build's), and an
    # export is refused while a directory revalidation is in flight (between
    # applyManifest and the last unload the catalog and the corpus disagree
    # about which index version the loaded papers belong to). The refusal is
    # the testable leg here; the capture order is by construction, and the
    # re-export leg proves the stamp follows the refresh once it settles.
    # The in-flight refresh is staged by holding the eviction unload in the
    # Worker (the saved-paper fixture's proven message-hold pattern): the
    # refresh applies the new manifest, then stalls waiting for the unload,
    # so the export click lands while the revalidation is genuinely pending.
    old_manifest = json.loads(json.dumps(MANIFEST))
    old_manifest["revision"] = "a" * 40
    old_manifest["updated"] = "2026-12-06"
    new_manifest = json.loads(json.dumps(MANIFEST))
    new_manifest["revision"] = "b" * 40
    new_manifest["updated"] = "2026-12-07"
    new_manifest["files"][0]["hash"] = "d" * 64

    context = fixture_context(browser, viewport={"width": 1440, "height": 900})
    route_fixture(context, manifest=old_manifest)
    context.add_init_script("""(() => {
      const NativeWorker = window.Worker;
      window.__releaseUnload = null;
      window.Worker = class extends NativeWorker {
        postMessage(request) {
          if (request.action === 'unload' && !window.__releaseUnload) {
            window.__releaseUnload = () => NativeWorker.prototype.postMessage.call(this, request);
            return;
          }
          NativeWorker.prototype.postMessage.call(this, request);
        }
      };
    })();""")
    page = context.new_page()
    page.goto(url + "?q=scope-sentinel&scope=neurips%2F2026")
    page.wait_for_function("() => !batch && lastPage.total === 1")
    assert page.evaluate("manifest.revision") == "a" * 40
    # The next manifest read serves the new revision; age the directory and
    # start a batch, so the refresh applies the new manifest and then stalls
    # on the held eviction unload.
    context.unroute("**/assets/manifest.json")
    context.route("**/assets/manifest.json", lambda route: route.fulfill(json=new_manifest))
    page.evaluate("manifestFetchedAt = Date.now() - 31*60*1000")
    page.evaluate("startBatch(['acl/2024'], 'fixture refresh race')")
    page.wait_for_function("() => window.__releaseUnload && manifest.revision === '" + "b" * 40 + "'")
    # Export while the refresh is in flight: refused honestly, no download,
    # the dialog stays open for a retry.
    page.locator("#results-menu summary").click()
    page.locator("#export-results-btn").click()
    page.locator("#export-kind").select_option("bib")
    page.locator("#export-download").click()
    page.wait_for_function("() => document.querySelector('#toast').textContent.includes('论文目录正在更新')", timeout=8000)
    assert page.evaluate("document.querySelector('#export-dialog').open")
    assert page.locator("#export-download").is_enabled()
    assert page.evaluate("activeExportTask === null")
    # Release the unload: the refresh settles, the changed edition is
    # evicted and reloaded from the new hash, and the manifest now names the
    # new revision.
    page.evaluate("window.__releaseUnload()")
    page.wait_for_function("() => !batch && loaded.has('acl/2024') && loaded.has('neurips/2026') && lastPage.total === 1", timeout=15000)
    assert page.evaluate("manifest.revision") == "b" * 40
    # Retry the same open dialog: the file now stamps the new revision.
    with page.expect_download() as result:
        page.locator("#export-download").click()
    bib = result.value.path().read_text(encoding="utf-8")
    assert "% Index: " + "b" * 40 + " (updated 2026-12-07)" in bib, bib.splitlines()[:5]
    assert "% Papers: 1" in bib
    assert bib.count("@inproceedings{") == 1
    context.close()
    print("PASS export refused while a directory refresh is in flight, then stamps the new revision after it settles")


def check_ris_import(browser, url):
    # RIS actual import capability: the exported file must be detected as
    # RIS by Zotero and parse into complete records. Zotero's detectImport
    # (RIS.js:83-113) only tolerates four non-empty lines before the first
    # TY; the five-line provenance header used to fail it outright. The
    # reader itself drops `#` lines, so detection is the gate that matters.
    import re
    manifest = json.loads(json.dumps(MANIFEST))
    manifest["revision"] = "a" * 40
    manifest["updated"] = "2026-12-06"
    keys = ["id", "venue", "year", "title", "authors", "abstract", "track",
            "topic", "presentation", "url", "pdf_url", "doi", "openreview_id"]
    papers = [dict(zip(keys, row)) for row in (ROWS[4], ROWS[0])]
    context = fixture_context(browser, viewport={"width": 1440, "height": 900})
    route_fixture(context, manifest=manifest)
    page = context.new_page()
    page.goto(url + "?view=list")
    page.wait_for_function("() => typeof window.renderReadingList === 'function'")
    page.evaluate("""papers => {
      window.readingList = new Map(papers.map(paper => [paper.id, paper]));
      localStorage.setItem('acp-reading-list-v1', JSON.stringify(papers));
      window.renderReadingList();
    }""", papers)
    page.wait_for_function("() => document.querySelectorAll('#reading-list .card').length === 2")
    page.locator("#export-list-btn").click()
    page.locator("#export-kind").select_option("ris")
    with page.expect_download() as result:
        page.locator("#export-download").click()
    ris = result.value.path().read_text(encoding="utf-8")

    # Port of Zotero RIS.js detectImport: a TY line must appear before the
    # 5th non-empty non-TY line.
    seen = 0
    detected = False
    for raw in ris.splitlines():
        line = raw.lstrip()
        if line == "":
            continue
        if re.match(r"^TY {1,2}- ", line):
            detected = True
            break
        seen += 1
        if seen > 4:
            break
    assert detected, ris.splitlines()[:8]
    header_lines = ris.splitlines()[:3]
    assert header_lines[0] == "# Exported from AI Conference Papers", header_lines
    assert "Index: " + "a" * 40 + " (updated 2026-12-06)" in ris
    assert "Papers: 2" in ris

    # Minimal RISReader grammar (RIS.js:1364): tag lines, ER-terminated
    # records, non-tag lines outside a pair dropped.
    tag_re = re.compile(r"^([A-Z][A-Z0-9]) {1,2}-(?: (.*))?$")
    entries, entry = [], []
    for raw in ris.splitlines():
        match = tag_re.match(raw)
        if not match:
            continue
        tag, value = match.group(1), match.group(2) or ""
        if tag == "TY" and entry:
            entries.append(entry)
            entry = []
        if tag == "ER":
            entries.append(entry)
            entry = []
            continue
        entry.append((tag, value))
    if entry:
        entries.append(entry)
    assert len(entries) == 2, len(entries)
    by_id = {}
    for entry in entries:
        tags = {}
        for tag, value in entry:
            tags.setdefault(tag, []).append(value)
        by_id[tags["ID"][0]] = tags
    latex = by_id["neurips-2026-fixture4"]
    assert "$" not in latex["TI"][0] and "\\" not in latex["TI"][0], latex["TI"]
    assert "α" in latex["TI"][0], latex["TI"]
    assert "AB" in latex and latex["AB"][0].startswith("An abstract with research context")
    assert "AB" in by_id["neurips-2026-fixture0"]
    assert by_id["neurips-2026-fixture0"]["UR"] == ["https://example.com/paper"]
    context.close()
    print("PASS RIS export is detected by Zotero, parses into complete records, and carries clean titles plus abstracts")

def check_reading_list_filter(browser, url):
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_fixture(context)
    context.add_init_script("""(() => {
      const paper = (id, venue, year, title, authors, topic) => ({id, venue, year, title, authors,
        abstract: 'Abstract of ' + title, track: 'Main', topic, presentation: 'Poster',
        url: null, pdf_url: null, doi: null, openreview_id: null});
      localStorage.setItem('acp-reading-list-v1', JSON.stringify([
        paper('neurips-2026-alpha', 'NeurIPS', 2026, 'Alpha Diffusion Models', ['Müller', 'Li'], 'Generative Models'),
        paper('icml-2025-beta', 'ICML', 2025, 'Beta Debate Agents', ['Smith'], 'Multi-Agent Systems'),
        paper('neurips-2026-gamma', 'NeurIPS', 2026, 'Gamma Diffusion Samplers', ['Smith', 'Li'], 'Generative Models'),
      ]));
    })();""")
    page = context.new_page()
    page.goto(url + "?view=list")
    cards = page.locator("#reading-list .card")
    expect(cards).to_have_count(3)
    expect(page.locator("#list-filter")).to_be_visible()
    expect(page.locator("#reading-summary")).to_contain_text("3 篇论文")
    # Author filter folds diacritics; summary names the visible count.
    page.locator("#list-filter-input").fill("muller")
    expect(cards).to_have_count(1)
    expect(page.locator("#reading-summary")).to_contain_text("筛选显示 1 篇")
    # Every term must match, across fields (venue + title word).
    page.locator("#list-filter-input").fill("neurips diffusion")
    expect(cards).to_have_count(2)
    assert cards.evaluate_all("rows => rows.map(row => row.dataset.id)") == [
        "neurips-2026-gamma", "neurips-2026-alpha"]
    # Reader steps through the visible set only.
    page.locator("#reading-list [data-detail]").first.click()
    expect(page.locator("#reader-context")).to_have_text("第 1 / 2 篇")
    page.locator("#modal-next").click()
    expect(page.locator("#reader-context")).to_have_text("第 2 / 2 篇")
    page.keyboard.press("Escape")
    # Export contains exactly the visible set and says so up front.
    page.locator("#export-list-btn").click()
    expect(page.locator("#export-description")).to_contain_text("导出 2 篇论文")
    expect(page.locator("#export-description")).to_contain_text("符合筛选「neurips diffusion」")
    page.locator("#export-kind").select_option("json")
    with page.expect_download() as result:
        page.locator("#export-download").click()
    exported = json.loads(result.value.path().read_text(encoding="utf-8"))
    assert [paper["id"] for paper in exported] == ["neurips-2026-gamma", "neurips-2026-alpha"]
    # Clear-all still means the whole list, and says so while filtering.
    page.locator("#clear-list-btn").click()
    expect(page.locator("#clear-list-description")).to_contain_text("全部 3 篇")
    expect(page.locator("#clear-list-description")).to_contain_text("包括当前筛选未显示的论文")
    page.locator("#clear-list-dialog [data-close]").first.click()
    # No match: empty state with a way back; export disabled.
    page.locator("#list-filter-input").fill("nonexistent-term")
    expect(cards).to_have_count(0)
    expect(page.locator("#reading-list")).to_contain_text("没有符合筛选的论文")
    expect(page.locator("#export-list-btn")).to_be_disabled()
    page.locator("#list-filter-reset").click()
    expect(cards).to_have_count(3)
    expect(page.locator("#list-filter-input")).to_have_value("")
    # Escape clears a filter without leaving the view.
    page.locator("#list-filter-input").fill("beta")
    expect(cards).to_have_count(1)
    page.locator("#list-filter-input").press("Escape")
    expect(cards).to_have_count(3)
    # Unread-only triage: summary counts unread, the toggle narrows to the
    # unread set, and the set is frozen while on — a paper read during the
    # session stays in place instead of leaving the list/reader/export.
    # Gamma and alpha were read above; beta is the only unread paper left.
    expect(page.locator("#reading-summary")).to_contain_text("未读 1 篇")
    page.locator("#list-unread").check()
    expect(cards).to_have_count(1)
    assert cards.evaluate_all("rows => rows.map(row => row.dataset.id)") == ["icml-2025-beta"]
    page.locator("#reading-list [data-detail]").first.click()
    expect(page.locator("#reader-context")).to_have_text("第 1 / 1 篇")
    page.keyboard.press("Escape")
    expect(cards).to_have_count(1)
    expect(page.locator("#reading-summary")).to_contain_text("未读 0 篇")
    expect(page.locator("#reading-summary")).to_contain_text("筛选显示 1 篇")
    page.locator("#export-list-btn").click()
    expect(page.locator("#export-description")).to_contain_text("导出 1 篇论文")
    expect(page.locator("#export-description")).to_contain_text("仅含阅读清单中未读的论文")
    page.keyboard.press("Escape")
    # Re-toggling recaptures the unread set: everything is read now.
    page.locator("#list-unread").uncheck()
    expect(cards).to_have_count(3)
    page.locator("#list-unread").check()
    expect(cards).to_have_count(0)
    expect(page.locator("#reading-list")).to_contain_text("清单中的论文都已读过")
    expect(page.locator("#export-list-btn")).to_be_disabled()
    page.locator("#list-filter-reset").click()
    expect(cards).to_have_count(3)
    expect(page.locator("#list-unread")).not_to_be_checked()
    # Filtering never rewrites the stored list.
    assert page.evaluate("JSON.parse(localStorage.getItem('acp-reading-list-v1')).map(p => p.id)") == [
        "neurips-2026-alpha", "icml-2025-beta", "neurips-2026-gamma"]
    context.close()
    print("PASS reading list filter and unread-only narrow display, reader and export to one visible set")

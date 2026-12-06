"""Deterministic browser checks for the research workflow."""
import argparse
import json
import bibtexparser
from urllib.parse import parse_qs, urlparse
from playwright.sync_api import sync_playwright, expect

URL = "http://127.0.0.1:8765/"
TITLES = [
    "Multi-Agent Debate for Researchers",
    "Multi methods for an agent in a debate",
    "Debate of an agent with multiple perspectives",
    "GPT-4 and Müller ﬁ",
    "多智能体 debate with $\\alpha$",
    "A Long Study of Multi-Agent Debate " + "for Research " * 14,
]
def row(index, title):
    return [f"neurips-2026-fixture{index}", "NeurIPS", 2026, title, ["Müller", "Li"],
            "An abstract " + "with research context " * 100 +
            ("Resource: https://github.com/ielab/FeB4RAG." if index == 0 else ""), "Main", None, None,
            "https://example.com/paper", None, None, None]
ROWS = [row(i, title) for i, title in enumerate(TITLES)]
OTHER = [["icml-2025-fixture", "ICML", 2025, "Multi-Agent Debate in Another Venue",
          ["Author"], "Abstract", "Main", None, None, "https://example.com", None, None, None]]
ACL_ROW = [["acl-2024-fixture", "ACL", 2024, "Retrieval Augmented Generation for Search",
           ["Ada Lovelace"], "A retrieval augmented generation study.", "Long", None, None,
           "https://example.com/acl", None, None, None]]
RECOVERY_ROWS = [[f"neurips-2026-recovery{i}", "NeurIPS", 2026, f"Recovery Search Target {i:02}",
                  ["Müller", "Li"], f"Recovery fixture abstract {i:02}", "Main", None, None,
                  "https://example.com/recovery", None, None, None] for i in range(25)]
MANIFEST = {
    "updated": "fixture", "venues": ["NeurIPS", "ICML", "ACL"],
    "totals": {"papers": len(ROWS) + len(OTHER) + len(ACL_ROW)},
    "files": [{"path": "papers/neurips/2026.jsonl", "year": 2026,
               "venue": "NeurIPS", "papers": len(ROWS), "hash": "a" * 64},
              {"path": "papers/icml/2025.jsonl", "year": 2025,
               "venue": "ICML", "papers": len(OTHER), "hash": "b" * 64},
              {"path": "papers/acl/2024.jsonl", "year": 2024,
               "venue": "ACL", "papers": len(ACL_ROW), "hash": "c" * 64}],
}
RECOVERY_MANIFEST = json.loads(json.dumps(MANIFEST))
RECOVERY_MANIFEST["files"][0]["papers"] += len(RECOVERY_ROWS)
RECOVERY_MANIFEST["totals"]["papers"] += len(RECOVERY_ROWS)

def shard(route):
    path = route.request.url
    route.fulfill(json=ROWS if "/neurips/" in path else ACL_ROW if "/acl/" in path else OTHER)


def route_fixture(context, manifest=MANIFEST, rows=ROWS):
    context.route("**/assets/manifest.json", lambda route: route.fulfill(json=manifest))
    context.route("**/assets/data/**", lambda route: route.fulfill(
        json=rows if "/neurips/" in route.request.url else ACL_ROW if "/acl/" in route.request.url else OTHER))


def check_initial_query(browser, url):
    snapshots = []
    for entry in ("load-button", "submit-query"):
        context = browser.new_context(viewport={"width": 390, "height": 844})
        route_fixture(context)
        page = context.new_page()
        page.goto(url)
        expect(page.locator("#start-load")).to_be_enabled()
        page.locator("#top-search").fill("multi-agent debate")
        if entry == "load-button":
            page.wait_for_function("() => state.q === 'multi-agent debate'")
            page.locator("#start-load").click()
        else:
            page.locator("#top-search").press("Enter")
            expect(page.locator("#scope-dialog")).to_be_visible()
            page.locator("#load-one-btn").click()
        page.wait_for_function("() => !batch && lastPage.q === 'multi-agent debate' && lastPage.total === 3")
        snapshots.append(page.evaluate("""() => ({
          q: state.q, filters: queryState(), scope: [...(sharedKeys || [])],
          url: location.search, ids: lastPage.papers.map(paper => paper.id),
          title: document.title
        })"""))
        context.close()
    assert snapshots[0] == snapshots[1], snapshots
    assert snapshots[0]["scope"] == ["neurips/2026"]
    assert snapshots[0]["filters"]["venue"] == "" and snapshots[0]["filters"]["year"] == ""
    assert "scope=neurips%2F2026" in snapshots[0]["url"]

    context = browser.new_context()
    route_fixture(context)
    page = context.new_page()
    page.goto(url)
    page.wait_for_function("() => !!manifest && !manifestLoading")
    result = page.evaluate("""() => {
      const input = document.querySelector('#top-search');
      input.value = '多智能体';
      input.dispatchEvent(new CompositionEvent('compositionstart', {bubbles:true}));
      input.dispatchEvent(new InputEvent('input', {bubbles:true, data:'多智能体', isComposing:true}));
      input.dispatchEvent(new KeyboardEvent('keydown', {bubbles:true, key:'Enter', keyCode:13, isComposing:true}));
      const submit = new Event('submit', {bubbles:true, cancelable:true});
      document.querySelector('#search-form').dispatchEvent(submit);
      return {prevented:submit.defaultPrevented, q:state.q, url:location.search, prompt:document.querySelector('#scope-dialog').open};
    }""")
    assert result == {"prevented": True, "q": "", "url": "", "prompt": False}, result
    context.close()


def check_navigation_state(browser, url):
    context = browser.new_context(viewport={"width": 390, "height": 844})
    route_fixture(context)
    if browser.browser_type.name == "chromium":
        context.grant_permissions(["clipboard-read", "clipboard-write"], origin=url)
    else:
        context.add_init_script("""window.__clipboardText='';
          Object.defineProperty(navigator,'clipboard',{configurable:true,value:{
            writeText:async value=>{window.__clipboardText=value},readText:async()=>window.__clipboardText
          }});""")
    page = context.new_page()
    page.goto(url + "?q=retrieval+augmented+generation&venue=ACL&year=2024&scope=acl%2F2024")
    page.wait_for_function("() => !batch && lastPage.q === 'retrieval augmented generation' && lastPage.total === 1")
    expected = page.evaluate("lastPage.papers.map(paper => paper.id)")
    assert expected == ["acl-2024-fixture"]
    browse_link = page.locator(".workspace-nav [data-view='browse']").get_attribute("href")
    browse_url = urlparse(browse_link)
    params = parse_qs(browse_url.query)
    assert params["q"] == ["retrieval augmented generation"]
    assert params["venue"] == ["ACL"] and params["year"] == ["2024"]
    assert params["scope"] == ["acl/2024"] and params["view"] == ["browse"]

    page.locator(".workspace-nav [data-view='browse']").click()
    expect(page.locator("#browse-view")).to_be_visible()
    assert page.title() == "会议浏览 · AI Conference Papers"
    assert page.evaluate("lastPage.papers.map(paper => paper.id)") == expected
    page.locator(".workspace-nav [data-view='list']").click()
    expect(page.locator("#reading-list-panel")).to_be_visible()
    assert page.title() == "阅读清单 · AI Conference Papers"
    with context.expect_page() as opened:
        page.locator(".workspace-nav [data-view='search']").click(modifiers=["Control"])
    control_tab = opened.value
    control_tab.wait_for_load_state("domcontentloaded")
    control_tab.wait_for_function("() => !batch && lastPage.q === 'retrieval augmented generation' && lastPage.total === 1")
    assert control_tab.evaluate("lastPage.papers.map(paper => paper.id)") == expected
    assert control_tab.evaluate("state.venue === 'ACL' && state.year === '2024' && sharedKeys.has('acl/2024')")

    page.go_back()
    expect(page.locator("#browse-view")).to_be_visible()
    assert page.title() == "会议浏览 · AI Conference Papers"
    page.go_forward()
    expect(page.locator("#reading-list-panel")).to_be_visible()
    assert page.title() == "阅读清单 · AI Conference Papers"
    page.locator(".workspace-nav [data-view='search']").click()
    page.wait_for_function("() => !batch && successfulSearch?.filters.q === 'retrieval augmented generation'")
    assert page.title() == "论文检索 · AI Conference Papers"

    page.locator("#results-menu summary").click()
    page.locator("#share-search-btn").click()
    if browser.browser_type.name != "chromium":
        page.wait_for_function("() => !!window.__clipboardText")
        copied = page.evaluate("window.__clipboardText")
    elif page.locator("#copy-dialog").is_visible():
        copied = page.locator("#copy-value").input_value()
        page.locator("#copy-dialog [data-close]").click()
    else:
        page.wait_for_function("navigator.clipboard.readText !== undefined")
        copied = page.evaluate("navigator.clipboard.readText()")
        expect(page.locator("#toast")).to_contain_text("已复制检索链接")
    target = context.new_page()
    target.goto(copied)
    target.wait_for_function("() => !batch && lastPage.q === 'retrieval augmented generation' && lastPage.total === 1")
    assert target.evaluate("lastPage.papers.map(paper => paper.id)") == expected
    assert target.evaluate("sharedKeys.size === 1 && sharedKeys.has('acl/2024')")
    context.close()


def check_mobile_filter_focus(browser, url):
    context = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True)
    route_fixture(context)
    page = context.new_page()
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(url)
    page.locator("#start-load").click()
    page.wait_for_function("() => lastPage.total === 6 && !batch")
    page.locator("#top-search").fill("multi agent debate")
    page.locator("#top-search").press("Enter")
    try:
        page.wait_for_function("() => lastPage.q === 'multi agent debate' && successfulSearch", timeout=5000)
    except Exception:
        print("Filter setup state", page.evaluate("() => JSON.stringify({state,lastPage,successfulSearch,searchVersion,batch,dialog:document.querySelector('#filter-dialog').open,focus:document.activeElement.id})"), page_errors, flush=True)
        raise
    page.evaluate("""() => {
      window.__filterTrace = [];
      for (const type of ['keydown','click','focusin','close']) document.addEventListener(type, event => {
        const target = event.target.closest?.('#filter-btn,#filter-dialog,#drawer-apply,#results [data-compare]');
        if (target) window.__filterTrace.push({type, target:target.id || target.getAttribute('data-compare'), key:event.key || '',
          open:document.querySelector('#filter-dialog').open, active:document.activeElement.id});
      }, true);
    }""")
    for cycle in range(4):
        page.locator("#filter-btn").click() if cycle == 0 else page.locator("#filter-btn").press("Enter")
        next_any = not page.evaluate("state.any")
        page.locator("#f-any").check() if next_any else page.locator("#f-any").uncheck()
        version = page.evaluate("searchVersion")
        page.locator("#drawer-apply").press("Enter")
        page.wait_for_function("(value) => !document.querySelector('#filter-dialog').open && successfulSearch?.filters.any === value", arg=next_any)
        assert page.evaluate("searchVersion") == version + 1
        if cycle == 0:
            # A real pointer action immediately after Apply used to be blocked by the sheet.
            page.locator("#results [data-compare]").first.click()
            assert page.evaluate("!document.querySelector('#filter-dialog').open")
            assert page.locator("#results [data-compare]").first.get_attribute("aria-pressed") == "true"
        else:
            page.wait_for_function("() => document.activeElement.id === 'filter-btn'")

        page.locator("#filter-btn").click() if cycle == 0 else page.locator("#filter-btn").press("Enter")
        cancel_any = not next_any
        page.locator("#f-any").check() if cancel_any else page.locator("#f-any").uncheck()
        page.keyboard.press("Escape")
        page.wait_for_function("() => !document.querySelector('#filter-dialog').open && !staged && state.any === document.querySelector('#f-any').checked")
        try:
            page.wait_for_function("() => document.activeElement.id === 'filter-btn'", timeout=5000)
        except Exception:
            print("Filter cancel focus", cycle, page.evaluate("() => JSON.stringify({active:document.activeElement.id,open:document.querySelector('#filter-dialog').open,any:state.any,checked:document.querySelector('#f-any').checked,origin:dialogOrigins.size})"), flush=True)
            raise
        assert page.evaluate("state.any === document.querySelector('#f-any').checked")

    # Simulate an intentional focus move during the native close event. The
    # pending restore frame must leave that newer focus alone.
    page.locator("#filter-btn").press("Enter")
    page.locator("#filter-dialog").evaluate("dialog => dialog.addEventListener('close', () => document.querySelector('#top-search').focus(), {once:true})")
    page.locator("#drawer-apply").press("Enter")
    page.wait_for_function("() => !document.querySelector('#filter-dialog').open && document.activeElement.id === 'top-search'")
    after_frame = page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => resolve(document.activeElement.id)))")
    assert after_frame == "top-search"
    trace = page.evaluate("__filterTrace")
    assert any(event["type"] == "keydown" and event["target"] == "drawer-apply" and event["key"] == "Enter" for event in trace), trace
    assert any(event["type"] == "close" and event["target"] == "filter-dialog" for event in trace), trace
    applied = next(i for i, event in enumerate(trace) if event["type"] == "keydown" and event["target"] == "drawer-apply" and event["key"] == "Enter")
    closed = next(i for i, event in enumerate(trace[applied + 1:], applied + 1) if event["type"] == "close" and event["target"] == "filter-dialog")
    reopened = next(i for i, event in enumerate(trace[closed + 1:], closed + 1) if event["type"] == "keydown" and event["target"] == "filter-btn" and event["key"] == "Enter")
    assert applied < closed < reopened, trace
    context.close()


def check_failed_worker_restart(browser, url):
    rows = ROWS + RECOVERY_ROWS
    context = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True)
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
    expect(page.locator("#retry-search")).to_be_visible()
    expect(page.locator("#retry-search")).to_have_text("重新加载并恢复检索")
    expect(page.locator("#results .card")).to_have_count(0)
    assert page.locator("#export-results-btn").is_disabled()
    assert page.evaluate("new URL(location.href).searchParams.get('scope')") == "neurips/2026"
    page.locator("#retry-search").click()
    page.wait_for_function("() => typeof successfulSearch !== 'undefined' && successfulSearch?.filters.q === 'recovery' && lastPage.total === 25 && !batch", timeout=20000)
    assert page.evaluate("loaded.size") == 1
    assert page.evaluate("localStorage.getItem('acp-remember-range-v1')") == "off"
    assert page.evaluate("(id) => readingList.has(id)", saved_id)
    expect(page.locator("#pager-bottom")).to_be_visible()
    page.locator("#pager-bottom button").last.click()
    page.wait_for_function("() => lastPage.page === 2 && lastPage.total === 25")
    assert page.locator("#results .card").count() == 5
    opened_id = page.locator("#results .card").first.get_attribute("data-id")
    page.locator("#results .card [data-detail]").first.click()
    page.wait_for_function("() => document.querySelector('#paper-title')?.textContent.includes('Recovery Search Target')")
    page.locator("#modal-next").click()
    page.wait_for_function("() => document.querySelector('#paper-title')?.textContent.includes('Recovery Search Target') && readerNeighbors.previous")
    page.locator("#modal-close").click()
    page.wait_for_function("() => !document.querySelector('#modal').open && !location.hash && state.page === 2")
    assert page.evaluate("document.activeElement.closest('#results .card')?.dataset.id") == opened_id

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
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=URL)
    parser.add_argument("--channel")
    parser.add_argument("--browser", choices=("chromium", "firefox", "webkit"), default="chromium")
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = getattr(playwright, args.browser).launch(channel=args.channel)
        check_initial_query(browser, args.url)
        check_navigation_state(browser, args.url)
        check_mobile_filter_focus(browser, args.url)
        context = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True)
        context.route("**/assets/manifest.json", lambda route: route.fulfill(json=MANIFEST))
        context.route("**/assets/data/**", shard)
        page = context.new_page()
        page.goto(args.url)
        expect(page.locator("#start-load")).to_be_enabled()
        page.locator('[data-q="multi-agent debate"]').click()
        page.locator("#load-one-btn").click()
        page.wait_for_function("() => lastPage.total === 3 && !batch")
        citations = page.evaluate("""() => ['neurips-2026-FEc497vZlM','neurips-2026-wkb5E1ietO'].map(id =>
          bibtex({id, venue:'NeurIPS', year:2026, title:'A $\\\\alpha$ Study', authors:['Müller','Li']}))""")
        library = bibtexparser.parse_string("\n\n".join(citations))
        assert len(library.entries) == 2
        assert len({entry.key.lower() for entry in library.entries}) == 2
        assert all(entry.fields_dict["title"].value == r"A $\alpha$ Study" for entry in library.entries)
        assert all(entry.fields_dict["author"].value == "Müller and Li" for entry in library.entries)
        special = page.evaluate("(title) => bibtex({id:'test-2026-A', venue:'Test', year:2026, title, authors:['A']})", r"99% and \% with #1")
        assert bibtexparser.parse_string(special).entries[0].fields_dict["title"].value == r"99\% and \% with \#1"
        special = page.evaluate("(title) => bibtex({id:'test-2026-A', venue:'Test', year:2026, title, authors:['A']})", r"A & B_model $x_1$ \(y_2\)")
        assert bibtexparser.parse_string(special).entries[0].fields_dict["title"].value == r"A \& B\_model $x_1$ \(y_2\)"
        special = page.evaluate("(title) => bibtex({id:'test-2026-A', venue:'Test', year:2026, title, authors:['A']})", r"\begin{aligned}x_1&y_2\end{aligned}")
        assert bibtexparser.parse_string(special).entries[0].fields_dict["title"].value == r"\begin{aligned}x_1&y_2\end{aligned}"
        def search(query, count):
            page.locator("#top-search").fill(query)
            page.locator("#top-search").press("Enter")
            try:
                page.wait_for_function("(arg) => lastPage.q === arg.q && lastPage.total === arg.n", arg={"q": query, "n": count}, timeout=10000)
            except Exception:
                print("Search state", page.evaluate("() => ({url: location.href, state, lastPage, pendingReaderClose})"), flush=True)
                raise
            return page.locator("#results .card").evaluate_all("(rows) => rows.map(row => row.dataset.id)")
        a = search("multi-agent debate", 3)
        paper_id = "neurips-2026-fixture0"
        first = page.locator(f"#results .card[data-id='{paper_id}']")
        first.locator(".abstract-toggle").click()
        expect(first.locator(".paper-abstract")).to_contain_text("https://github.com/ielab/FeB4RAG")
        first.locator("[data-detail]").click()
        expect(page.locator(".full-abstract")).to_contain_text("https://github.com/ielab/FeB4RAG")
        expect(page.locator("#paper-title")).to_contain_text("Multi-Agent Debate")
        assert "Multi-Agent Debate" in page.title()
        page.keyboard.press("Escape")
        expect(page.locator("#modal")).to_be_hidden()
        page.wait_for_function("() => !location.hash")
        assert page.title() == "论文检索 · AI Conference Papers"
        page.locator("#results-menu summary").click()
        page.locator("#export-results-btn").click()
        page.locator("#export-kind").select_option("json")
        with page.expect_download() as export_result:
            page.locator("#export-download").click()
        exported = json.loads(export_result.value.path().read_text(encoding="utf-8"))
        item = next(paper for paper in exported if paper["id"] == paper_id)
        assert "https://github.com/ielab/FeB4RAG" in item["abstract"]
        assert "<a " not in item["abstract"] and "urldefense" not in item["abstract"]
        assert search("multi agent debate", 3) == a
        assert search("  multi agent debate  ", 3) == a
        assert page.evaluate("new URL(location.href).searchParams.get('q')") == "  multi agent debate  "
        assert search("multi—agent debate", 3) == a
        assert len(search('"multi-agent debate"', 2)) == 2
        assert len(search('"debate agent multi"', 0)) == 0
        assert len(search("gpt-4", 1)) == 1
        assert len(search("fi", 1)) == 1
        assert page.locator("#results .paper-title mark").first.inner_text() == "ﬁ"
        assert len(search("mu\u0308ller", 6)) == 6
        assert page.locator("#results .paper-title mark").first.inner_text() == "Müller"
        assert len(search("muller", 0)) == 0
        assert len(search("多智能体 debate", 1)) == 1
        page.locator("#results [data-detail]").first.click()
        expect(page.locator("#paper-title .katex")).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.locator("#modal")).to_be_hidden()
        page.wait_for_function("() => !location.hash")
        assert len(search("multi* debate", 4)) == 4
        assert len(search('"multi-agent" debate', 2)) == 2
        page.locator("#filter-btn").click()
        page.locator("#f-any").check()
        page.locator("#drawer-apply").click()
        assert len(search("gpt nonexistent", 1)) == 1
        page.locator("#filter-btn").click()
        page.locator("#f-any").uncheck()
        page.locator("#drawer-apply").click()
        search("multi agent debate", 3)
        page.locator("#results [data-compare]").nth(0).click()
        page.locator("#results [data-compare]").nth(1).click()
        page.locator("#compare-open-btn").click()
        expect(page.locator(".compare-mobile")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        expect(page.locator(".compare-mobile-field").filter(has_text="摘要")).to_be_visible()
        page.set_viewport_size({"width": 320, "height": 800})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        expect(page.locator(".compare-mobile")).to_be_visible()
        page.set_viewport_size({"width": 390, "height": 844})
        page.keyboard.press("Escape")
        page.locator("#results-menu summary").click()
        page.locator("#save-search-btn").click()
        page.locator("#result-scope").click()
        page.locator("#load-all-btn").click()
        page.wait_for_function("() => !batch && loaded.size === 3")
        page.keyboard.press("Escape")
        expect(page.locator("#scope-dialog")).to_be_hidden()
        search("gpt-4", 1)
        page.locator("#search-history").click()
        page.locator("#search-dropdown .history-item").first.click()
        page.wait_for_function("() => lastPage.q === 'multi agent debate' && lastPage.total === 3")
        expect(page.locator("#result-scope")).to_contain_text("NeurIPS 2026")
        page.locator("#results-menu summary").click()
        page.locator("#search-all-loaded").click()
        page.wait_for_function("() => lastPage.q === 'multi agent debate' && lastPage.total === 4")
        for width in (320, 390, 768, 1440):
            page.set_viewport_size({"width": width, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        page.emulate_media(reduced_motion="reduce", color_scheme="dark")
        assert page.locator("#toast").evaluate("el => getComputedStyle(el).animationDuration") == "0s"
        page.emulate_media(reduced_motion="no-preference", color_scheme="light")
        snapshots = page.evaluate("""async () => {
          const filters = {...queryState(), q: 'multi', any: false};
          const first = await corpus('export-start', {filters, keys:['neurips/2026']});
          const second = await corpus('export-start', {filters, keys:['icml/2025']});
          const firstRows = await corpus('export-batch', {id:first.id, offset:0, size:20});
          const secondRows = await corpus('export-batch', {id:second.id, offset:0, size:20});
          await Promise.all([corpus('export-end',{id:first.id}),corpus('export-end',{id:second.id})]);
          return [firstRows.map(p=>p.id),secondRows.map(p=>p.id)];
        }""")
        assert snapshots[0] and snapshots[1] == ["icml-2025-fixture"]

        context2 = browser.new_context()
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
                setTimeout(() => this.dispatchEvent(new MessageEvent('message', {data: {id: data.id, error: 'fixture failure'}})), 20);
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
        failure.goto(args.url)
        expect(failure.locator("#start-load")).to_be_enabled()
        failure.locator("#start-load").click()
        failure.wait_for_function("() => lastPage.total === 6")
        failure.locator("#top-search").fill("gpt")
        failure.locator("#top-search").press("Enter")
        failure.wait_for_function("() => lastPage.q === 'gpt' && lastPage.total === 1")
        failure.locator("#top-search").fill("failure")
        failure.locator("#top-search").press("Enter")
        expect(failure.locator("#retry-search")).to_be_visible()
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
        check_failed_worker_restart(browser, args.url)
        browser.close()
    print("PASS fixture search and mobile comparison")

if __name__ == "__main__":
    main()

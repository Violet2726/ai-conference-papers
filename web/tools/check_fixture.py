"""Deterministic browser checks for the research workflow."""
import argparse
import json
import bibtexparser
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
            "An abstract " + "with research context " * 100, "Main", None, None,
            "https://example.com/paper", None, None, None]
ROWS = [row(i, title) for i, title in enumerate(TITLES)]
OTHER = [["icml-2025-fixture", "ICML", 2025, "Multi-Agent Debate in Another Venue",
          ["Author"], "Abstract", "Main", None, None, "https://example.com", None, None, None]]
MANIFEST = {
    "updated": "fixture", "venues": ["NeurIPS", "ICML"],
    "totals": {"papers": len(ROWS) + len(OTHER)},
    "files": [{"path": "papers/neurips/2026.jsonl", "year": 2026,
               "venue": "NeurIPS", "papers": len(ROWS), "hash": "a" * 64},
              {"path": "papers/icml/2025.jsonl", "year": 2025,
               "venue": "ICML", "papers": len(OTHER), "hash": "b" * 64}],
}
def shard(route):
    route.fulfill(json=ROWS if "/neurips/" in route.request.url else OTHER)
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=URL)
    parser.add_argument("--channel")
    parser.add_argument("--browser", choices=("chromium", "firefox", "webkit"), default="chromium")
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = getattr(playwright, args.browser).launch(channel=args.channel)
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
        page.keyboard.press("Escape")
        page.locator("#results-menu summary").click()
        page.locator("#save-search-btn").click()
        page.locator("#result-scope").click()
        page.locator("#load-all-btn").click()
        page.wait_for_function("() => !batch && loaded.size === 2")
        page.keyboard.press("Escape")
        expect(page.locator("#scope-dialog")).to_be_hidden()
        search("gpt-4", 1)
        page.locator("#search-history").click()
        page.locator("#search-dropdown .history-item").first.click()
        page.wait_for_function("() => lastPage.q === 'multi agent debate' && lastPage.total === 3")
        expect(page.locator("#result-scope")).to_contain_text("NeurIPS 2026")
        page.locator("#search-all-loaded").click()
        page.wait_for_function("() => lastPage.q === 'multi agent debate' && lastPage.total === 4")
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
        context2.route("**/assets/manifest.json", lambda route: route.fulfill(json=MANIFEST))
        context2.route("**/assets/data/**", shard)
        context2.add_init_script("""(() => {
          const NativeWorker = window.Worker;
          window.Worker = class extends NativeWorker {
            postMessage(data) {
              if (data.action === 'search' && data.payload.filters.q === 'failure' && !this.failedOnce) {
                this.failedOnce = true;
                setTimeout(() => this.dispatchEvent(new MessageEvent('message', {data: {id: data.id, error: 'fixture failure'}})), 20);
              } else if (data.action === 'search' && data.payload.filters.q === 'slow') {
                setTimeout(() => super.postMessage(data), 300);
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
        failure.locator("#top-search").fill("failure")
        failure.locator("#top-search").press("Enter")
        expect(failure.locator("#retry-search")).to_be_visible()
        expect(failure.locator("#results .card")).to_have_count(0)
        assert failure.locator("#export-results-btn").is_disabled()
        failure.locator("#retry-search").click()
        failure.wait_for_function("() => successfulSearch?.filters.q === 'failure'")
        expect(failure.locator("#retry-search")).to_be_hidden()
        failure.locator("#top-search").fill("slow")
        failure.locator("#top-search").press("Enter")
        failure.locator("#top-search").fill("gpt")
        failure.locator("#top-search").press("Enter")
        failure.wait_for_function("() => lastPage.q === 'gpt' && lastPage.total === 1")
        failure.wait_for_timeout(500)
        assert failure.evaluate("lastPage.q") == "gpt"
        failure.locator("#result-scope").click()
        failure.locator("#load-all-btn").click()
        failure.wait_for_function("() => !batch && loaded.size === 2")
        failure.keyboard.press("Escape")
        expect(failure.locator("#scope-dialog")).to_be_hidden()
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
        browser.close()
    print("PASS fixture search and mobile comparison")

if __name__ == "__main__":
    main()

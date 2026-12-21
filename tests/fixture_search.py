"""Search browser acceptance scenarios."""
from .fixture_support import *

def check_initial_query(browser, url):
    snapshots = []
    for entry in ("load-button", "submit-query"):
        context = fixture_context(browser, viewport={"width": 390, "height": 844})
        route_fixture(context)
        page = context.new_page()
        page.goto(url)
        page.wait_for_function("() => typeof window.manifest !== \"undefined\" && !window.manifestLoading")
        expect(page.locator("#start-load")).to_be_enabled()
        page.locator("#top-search").fill("multi-agent debate")
        if entry == "load-button":
            page.wait_for_function("() => state.q === 'multi-agent debate'")
            page.locator("#start-load").click()
        else:
            # Submitting is the intent to search now: with nothing loaded,
            # Enter loads the start panel's edition itself instead of
            # parking focus on the load button for a second confirmation.
            page.locator("#top-search").press("Enter")
            expect(page.locator("#scope-dialog")).to_be_hidden()
        page.wait_for_function("() => !batch && lastPage.q === 'multi-agent debate' && lastPage.total === 3")
        expect(page.locator("#result-count")).to_have_attribute("aria-label", "3 篇 · 1–3；当前页显示 1–3 篇")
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

    # The topic chips submit through the same path, and an exact paper id
    # infers its edition: both load and search in one action.
    for act, q, total in (
        (lambda page: page.locator("#topics [data-q='diffusion']").click(), "diffusion", None),
        (lambda page: (page.locator("#top-search").fill("neurips-2026-fixture0"),
                       page.locator("#top-search").press("Enter")), "neurips-2026-fixture0", 1),
    ):
        context = fixture_context(browser, viewport={"width": 390, "height": 844})
        route_fixture(context)
        page = context.new_page()
        page.goto(url)
        page.wait_for_function("() => typeof window.manifest !== \"undefined\" && !window.manifestLoading")
        expect(page.locator("#start-load")).to_be_enabled()
        act(page)
        page.wait_for_function(
            f"() => !batch && lastPage.q === {q!r}" + (f" && lastPage.total === {total}" if total is not None else ""))
        assert page.evaluate("[...(sharedKeys || [])]") == ["neurips/2026"]
        context.close()

    context = fixture_context(browser, )
    route_fixture(context)
    page = context.new_page()
    page.goto(url)
    page.wait_for_function("() => typeof window.manifest !== \"undefined\" && !window.manifestLoading")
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

    context = fixture_context(browser, )
    route_fixture(context)
    page = context.new_page()
    page.goto(url)
    page.wait_for_function("() => typeof window.manifest !== \"undefined\" && !window.manifestLoading")
    page = context.pages[0]
    page.locator("#top-search").fill("!!!")
    page.locator("#top-search").press("Enter")
    expect(page.locator("#start-description")).to_be_visible()
    expect(page.locator("#start-description")).to_have_text("请输入可检索的文字或数字。")
    assert page.evaluate("state.q === '!!!' && loaded.size === 0 && batch === null && failedLoads.size === 0")
    assert page.locator("#query-workspace").is_hidden()
    context.close()

    context = fixture_context(browser, viewport={"width": 1440, "height": 900})
    route_fixture(context)
    requests = []
    context.on("request", lambda request: requests.append(request.url) if ".json.gz" in request.url else None)
    page = context.new_page()
    page.goto(url)
    page.wait_for_function("() => typeof window.manifest !== \"undefined\" && !window.manifestLoading")
    for selector in ("#start-panel [data-open-scope]", ".rail-scope [data-open-scope]"):
        trigger = page.locator(selector)
        trigger.click()
        expect(page.locator("#scope-dialog")).to_be_visible()
        expect(page.locator("#start-load")).not_to_be_focused()
        page.keyboard.press("Escape")
        expect(page.locator("#scope-dialog")).to_be_hidden()
        expect(trigger).to_be_focused()
    page.locator(".workspace-nav [data-view='browse']").click()
    expect(page.locator("#browse-view")).to_be_visible()
    trigger = page.locator("#browse-view [data-open-scope]")
    trigger.click()
    expect(page.locator("#scope-dialog")).to_be_visible()
    page.keyboard.press("Escape")
    expect(trigger).to_be_focused()
    assert not requests, requests
    context.close()

def check_invalid_queries_and_history(browser, url):
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_fixture(context)
    page = context.new_page()
    page.goto(url)
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && successfulSearch?.keys.length === 1")

    for query in ("---", "?", "🧪", '""', "—–"):
        page.locator("#top-search").fill(query)
        page.locator("#top-search").press("Enter")
        expect(page.locator("#result-count")).to_have_text("请输入可检索的文字或数字。")
        assert page.locator("#top-search").input_value() == query
        assert page.evaluate("successfulSearch === null && lastPage.total === 0 && lastPage.q === state.q")
        assert page.locator("#results .card").count() == 0
        assert page.locator("#export-results-btn").is_disabled()
        assert parse_qs(urlparse(page.url).query).get("q") == [query]

    page.locator("#top-search").fill("   ")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.total === 6")
    assert page.evaluate("lastPage.q === '   '")
    page.locator("#top-search").fill("Müller")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch?.filters.q === 'Müller' && lastPage.total === 6")
    context.close()

    seed = [
        {"q": "diffusion", "scope": ["neurips/2026"], "sort": "relevance", "per": 20},
        {"q": "diffusion", "scope": ["icml/2025"], "sort": "title", "per": 50},
    ]
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_fixture(context)
    context.add_init_script("localStorage.setItem('acp-recent-v1', " + json.dumps(json.dumps(seed)) + ");")
    page = context.new_page()
    page.goto(url + "?scope=neurips%2F2026")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    page.locator("#search-history").click()
    labels = page.locator(".history-item").all_text_contents()
    assert len(labels) == 2 and "NeurIPS 2026" in labels[0] and "ICML 2025" in labels[1], labels
    assert "标题 A–Z" in labels[1] and "每页 50 篇" in labels[1]
    page.locator(".history-item").nth(1).click()
    page.wait_for_function("() => !batch && sharedKeys.has('icml/2025') && state.sort === 'title' && state.per === 50")
    assert page.evaluate("new URL(location.href).searchParams.get('scope') === 'icml/2025'")
    context.close()
    print("PASS invalid search input, blank browse and range-specific history labels")

def check_chinese_query_plain_zero(browser, url):
    # Paper search is English-metadata only: a Chinese query is an ordinary
    # zero result — no translation matching, no mapping, no retry button —
    # and the topic chips label the English query they run.
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_fixture(context)
    page = context.new_page()
    page.goto(url)
    chips = page.locator("#topics [data-q]")
    assert chips.all_text_contents() == [chips.nth(i).get_attribute("data-q") for i in range(chips.count())]
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && successfulSearch?.keys.length === 1")
    page.locator("#top-search").fill("多智能体辩论")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => lastPage.q === '多智能体辩论' && lastPage.total === 0")
    expect(page.locator(".empty-state")).to_contain_text("未找到匹配的论文")
    assert page.locator("[data-empty-english]").count() == 0
    assert "中文关键词" not in page.locator(".empty-state").inner_text()
    assert page.locator("#f-translated").count() == 0
    context.close()
    print("PASS Chinese query is a plain zero result; no translation search")


def check_identifier_cold_start(browser, url):
    paper_id = "iclr-2023-_i0-12XqVJZ"
    record = [paper_id, "ICLR", 2023, "Cold start identifier fixture", ["Ada Lovelace"],
              "A unique identity result.", "Main", None, None,
              "https://openreview.net/forum?id=_i0-12XqVJZ", None, None, "_i0-12XqVJZ"]
    manifest = {"updated": "fixture", "venues": ["ICLR"], "totals": {"papers": 1},
                "files": [{"path": "papers/iclr/2023.jsonl", "venue": "ICLR", "year": 2023,
                           "papers": 1, "hash": "e" * 64}]}
    snapshots = []
    for submit in (True, False):
        context = fixture_context(browser, viewport={"width": 390, "height": 844})
        context.route("**/assets/manifest.json", lambda route: route.fulfill(json=manifest))
        context.route("**/assets/data/**", lambda route: route.fulfill(json=[record]))
        page = context.new_page()
        page.goto(url)
        page.wait_for_function("() => typeof window.manifest !== \"undefined\" && !window.manifestLoading")
        expect(page.locator("#start-load")).to_be_enabled()
        page.locator("#top-search").fill(paper_id)
        if submit:
            # Enter loads the inferred edition itself; no second click.
            page.locator("#top-search").press("Enter")
        else:
            page.wait_for_function("() => state.q === 'iclr-2023-_i0-12XqVJZ'")
            page.locator("#start-load").click()
        page.wait_for_function("() => !batch && lastPage.q === 'iclr-2023-_i0-12XqVJZ' && lastPage.total === 1")
        expect(page.locator("#start-venue")).to_have_value("ICLR")
        expect(page.locator("#start-year")).to_have_value("2023")
        snapshots.append(page.evaluate("() => ({q: state.q, scope: [...sharedKeys], ids: lastPage.papers.map(p => p.id), url: location.search})"))
        context.close()
    assert snapshots[0] == snapshots[1], snapshots
    print("PASS typed ID infers the same edition through Enter and direct load")

def check_scope_snapshot_matches_share(browser, url):
    # P1-6: a saved search and a shared link are records of the search as
    # shown — the range actually searched — not the editions still loading.
    # Saving/sharing mid-expansion must not silently adopt the bigger range
    # (and its downloads) on restore: the reopened link reproduces exactly
    # the one searched edition, while the live page keeps showing its
    # in-flight expansion honestly ("已检索 1/2 届", export disabled).
    manifest = {"updated": "fixture", "venues": ["NeurIPS", "ICML"],
                "totals": {"papers": len(ROWS) + len(OTHER)}, "files": MANIFEST["files"][:2]}

    def route_dual(context):
        context.route("**/assets/manifest.json", lambda route: route.fulfill(json=manifest))
        context.route("**/assets/data/**", lambda route: route.fulfill(
            json=ROWS if "/neurips/" in route.request.url else OTHER))

    context = fixture_context(browser, viewport={"width": 1440, "height": 900})
    route_dual(context)
    context.add_init_script("""(() => {
      window.__clipboardText = '';
      Object.defineProperty(navigator, 'clipboard', {configurable:true, value:{
        writeText:async value => {window.__clipboardText=value},
        readText:async () => window.__clipboardText
      }});
      const NativeWorker = window.Worker;
      window.Worker = class extends NativeWorker {
        postMessage(request) {
          if (request.action === 'load' && request.payload.key === 'icml/2025') {
            window.__heldEdition = request;
            window.__releaseEdition = () => NativeWorker.prototype.postMessage.call(this, request);
            return;
          }
          NativeWorker.prototype.postMessage.call(this, request);
        }
      };
    })();""")
    page = context.new_page()
    page.goto(url + "?q=scope-sentinel&scope=neurips%2F2026")
    page.wait_for_function("() => !batch && successfulSearch?.keys.length === 1 && lastPage.total === 1")
    page.locator("#result-scope").click()
    page.locator("#load-all-btn").click()
    page.keyboard.press("Escape")
    page.wait_for_function("() => window.__heldEdition && searchScopeKeys().join(',') === 'neurips/2026,icml/2025'")
    page.locator("#results-menu summary").click()
    page.locator("#save-search-btn").click()
    page.wait_for_function("() => savedSearches().length === 1")
    saved_scope = page.evaluate("savedSearches()[0].state.scope")
    assert saved_scope == ["neurips/2026"], saved_scope
    page.locator("#search-history").click()
    page.locator("#search-dropdown section").first.locator(".history-item").click()
    # Restoring the saved search reproduces exactly the recorded range: the
    # held edition never enters the scope, so the search is complete.
    page.wait_for_function("() => sharedKeys?.size === 1 && successfulSearch?.scopeKeys.join(',') === 'neurips/2026' && successfulSearch.keys.length === 1 && staleSearch === null && !document.querySelector('#export-results-btn').disabled")
    expect(page.locator("#result-count")).to_contain_text("1 篇结果")
    assert "已检索" not in page.locator("#result-count").inner_text()
    assert page.locator("#export-results-btn").is_enabled()
    page.locator("#results-menu summary").click()
    page.locator("#share-search-btn").click()
    page.wait_for_function("() => !!window.__clipboardText")
    shared = page.evaluate("window.__clipboardText")
    shared_scope = parse_qs(urlparse(shared).query)["scope"][0].split(",")
    assert shared_scope == saved_scope, {"saved": saved_scope, "shared": shared_scope}

    reopened = fixture_context(browser, )
    route_dual(reopened)
    target = reopened.new_page()
    target.goto(shared)
    target.wait_for_function("() => !batch && successfulSearch?.keys.length === 1 && lastPage.total === 1 && !document.querySelector('#export-results-btn').disabled")
    assert target.locator("#results .card").evaluate_all("rows => rows.map(row => row.dataset.id)") == [
        "neurips-2026-fixture0"]
    assert "已检索" not in target.locator("#result-count").inner_text()
    assert target.locator("#export-results-btn").is_enabled()
    reopened.close()
    context.close()
    print("PASS saved search and shared link record the searched range, not the in-flight expansion")

def check_paper_id_case(browser, url):
    # P1-7: the venue slug of a paper ID is lowercase by construction, so an
    # uppercase slug ("ICLR-2023-...") must resolve to the same paper — in
    # cold-start edition inference, in exact search, and in a #paper= deep
    # link (whose URL is canonicalised to the lowercase-slug form). The
    # trailing segment stays case-sensitive: lowercasing it must not match.
    paper_id = "iclr-2023-_i0-12XqVJZ"
    record = [paper_id, "ICLR", 2023, "Cold start identifier fixture", ["Ada Lovelace"],
              "A unique identity result.", "Main", None, None,
              "https://openreview.net/forum?id=_i0-12XqVJZ", None, None, "_i0-12XqVJZ"]
    dummy = ["neurips-2026-dummy0", "NeurIPS", 2026, "Dummy paper", ["Bob"],
             "Abstract.", "Main", None, None, "https://example.com", None, None, None]
    manifest = {"updated": "fixture", "venues": ["NeurIPS", "ICLR"], "totals": {"papers": 2},
                "files": [{"path": "papers/neurips/2026.jsonl", "venue": "NeurIPS", "year": 2026,
                           "papers": 1, "hash": "e" * 64},
                          {"path": "papers/iclr/2023.jsonl", "venue": "ICLR", "year": 2023,
                           "papers": 1, "hash": "f" * 64}]}

    def route_dual(context):
        context.route("**/assets/manifest.json", lambda route: route.fulfill(json=manifest))
        context.route("**/assets/data/**", lambda route: route.fulfill(
            json=[dummy] if "/neurips/" in route.request.url else [record]))

    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_dual(context)
    page = context.new_page()
    page.goto(url)
    expect(page.locator("#start-load")).to_be_enabled()
    page.locator("#top-search").fill("ICLR-2023-_i0-12XqVJZ")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => !batch && lastPage.q === 'ICLR-2023-_i0-12XqVJZ' && lastPage.total === 1")
    expect(page.locator("#start-venue")).to_have_value("ICLR")
    expect(page.locator("#start-year")).to_have_value("2023")
    assert page.locator("#results .card").count() == 1
    assert page.locator("#results .card").first.get_attribute("data-id") == paper_id

    page.locator("#top-search").fill("iclr-2023-_i0-12xqvlz")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => lastPage.q === 'iclr-2023-_i0-12xqvlz' && lastPage.total === 0")
    context.close()

    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_dual(context)
    page = context.new_page()
    page.goto(url + "#paper=ICLR-2023-_i0-12XqVJZ")
    expect(page.locator("#modal")).to_be_visible()
    page.wait_for_function("() => typeof window.manifest !== \"undefined\" && !window.manifestLoading")
    load_button = page.locator("#reader-load-actions button")
    expect(load_button).to_be_visible()
    load_button.click()
    page.wait_for_function("() => !batch && loaded.has('iclr/2023')")
    expect(page.locator("#paper-title")).to_contain_text("Cold start identifier fixture")
    # The reader resolved the canonical ID even though the link carried an
    # uppercase slug; loading the page does not rewrite the user's URL.
    assert page.evaluate("readerId") == paper_id
    context.close()
    print("PASS paper ID slug is case-insensitive; suffix case still matters")

def check_search_field_weights(browser, url):
    # P1-14: one query term scores 6 in a title, 2 in a topic, 2 for an
    # author, 1 in an abstract. The term "quokka" sits in a different field
    # of each of four papers, so the result order must be title, then the
    # author/topic tie (same title, so the paper ID breaks it), then abstract.
    rows = [
        ["neurips-2026-weight-title", "NeurIPS", 2026, "Quokka Methods for Research",
         ["Ada Lovelace"], "A plain abstract about nothing in particular.",
         "Main", None, None, "https://example.com", None, None, None],
        ["neurips-2026-weight-author", "NeurIPS", 2026, "Plain Methods for Research",
         ["Quokka Researcher"], "A plain abstract about nothing in particular.",
         "Main", None, None, "https://example.com", None, None, None],
        ["neurips-2026-weight-topic", "NeurIPS", 2026, "Plain Methods for Research",
         ["Ada Lovelace"], "A plain abstract about nothing in particular.",
         "Main", "quokka", None, "https://example.com", None, None, None],
        ["neurips-2026-weight-abstract", "NeurIPS", 2026, "Plain Methods for Research",
         ["Ada Lovelace"], "A quokka study with measurements.",
         "Main", None, None, "https://example.com", None, None, None],
    ]
    manifest = {"updated": "fixture", "venues": ["NeurIPS"], "totals": {"papers": 4},
                "files": [{"path": "papers/neurips/2026.jsonl", "venue": "NeurIPS", "year": 2026,
                           "papers": 4, "hash": "d" * 64}]}
    context = fixture_context(browser)
    route_fixture(context, manifest=manifest, rows=rows)
    page = context.new_page()
    page.goto(url)
    page.locator("#top-search").fill("quokka")
    page.wait_for_function("() => state.q === 'quokka'")
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && lastPage.q === 'quokka' && lastPage.total === 4")
    ids = page.evaluate("() => lastPage.papers.map(paper => paper.id)")
    assert ids == ["neurips-2026-weight-title", "neurips-2026-weight-author",
                   "neurips-2026-weight-topic", "neurips-2026-weight-abstract"], ids
    context.close()
    print("PASS field weights order results: title 6, author/topic 2, abstract 1")

def check_fixture_search_and_paper_flow(browser, url):
    context = fixture_context(browser, viewport={"width": 390, "height": 844}, has_touch=True)
    context.route("**/assets/manifest.json", lambda route: route.fulfill(json=MANIFEST))
    context.route("**/assets/data/**", shard)
    page = context.new_page()
    page.goto(url)
    expect(page.locator("#start-load")).to_be_enabled()
    page.locator('[data-q="multi-agent debate"]').click()
    expect(page.locator("#scope-dialog")).to_be_hidden()
    page.wait_for_function("() => lastPage.total === 3 && !batch")
    citations = page.evaluate("""() => ['neurips-2026-FEc497vZlM','neurips-2026-wkb5E1ietO'].map(id =>
      bibtex({id, venue:'NeurIPS', year:2026, title:'A $\\\\alpha$ Study', authors:['Müller','Li'],
        url:'https://example.com/paper', doi:'10.5555/example', pdf_url:'https://example.com/paper.pdf'}))""")
    assert all(citation.rstrip().endswith("}") and not citation.rstrip().endswith(",}") for citation in citations)
    library = bibtexparser.parse_string("\n\n".join(citations))
    assert len(library.entries) == 2
    assert len({entry.key.lower() for entry in library.entries}) == 2
    assert all(entry.fields_dict["title"].value == r"A $\alpha$ Study" for entry in library.entries)
    assert all(entry.fields_dict["author"].value == "Müller and Li" for entry in library.entries)
    assert all(entry.fields_dict["booktitle"].value == "Advances in Neural Information Processing Systems (NeurIPS)" for entry in library.entries)
    assert all(entry.fields_dict["pdf"].value == "https://example.com/paper.pdf" for entry in library.entries)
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
    assert len(search("gpt OR nonexistent", 1)) == 1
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
    # The range action lives in the result navigation row at every
    # width, not in the overflow menu.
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
    context.close()

def check_facet_counts_follow_query(browser, url):
    # Facet counts describe the current query, not the loaded scope: beside
    # a narrowed result list a scope-wide total promises papers the click
    # cannot deliver. Within the selected group the counts are switch-to
    # yields (other groups' filters applied, its own ignored); a value that
    # would yield nothing under the current query is shown as 0 and disabled,
    # while the selected value always stays removable.
    rows = [
        ["neurips-2026-facet1", "NeurIPS", 2026, "Diffusion Models",
         ["Ada Lovelace"], "Abstract text.", "Main", "Generative", "Poster",
         "https://example.com", None, None, None],
        ["neurips-2026-facet2", "NeurIPS", 2026, "Diffusion Sampling",
         ["Bob Smith"], "Abstract text.", "Main", "Generative", "Oral",
         "https://example.com", None, None, None],
        ["neurips-2026-facet3", "NeurIPS", 2026, "Agent Debate",
         ["Ada Lovelace"], "Abstract text.", "Main", "Agents", "Poster",
         "https://example.com", None, None, None],
        ["neurips-2026-facet4", "NeurIPS", 2026, "Diffusion Agents",
         ["Cy Young"], "Abstract text.", "Workshop", "Agents", "Poster",
         "https://example.com", None, None, None],
    ]
    manifest = {"updated": "fixture", "venues": ["NeurIPS"], "totals": {"papers": 4},
                "files": [{"path": "papers/neurips/2026.jsonl", "venue": "NeurIPS", "year": 2026,
                           "papers": 4, "hash": "e" * 64}]}
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context, manifest=manifest, rows=rows)
    page = context.new_page()
    page.goto(url)
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && lastPage.total === 4")
    page.evaluate("() => document.querySelectorAll('.facet-group').forEach(g => { g.open = true; })")

    def count(group, value):
        return page.evaluate(
            """([group, value]) => {
              const button = document.querySelector(
                `#facet-${group} .facet-opt[data-facet-value="${value}"]`);
              return button ? {
                count: button.querySelector('.facet-count').textContent,
                disabled: button.disabled,
                pressed: button.getAttribute('aria-pressed'),
              } : null;
            }""", arg=[group, value])

    def expect_count(group, value, expected):
        page.wait_for_function(
            """([group, value, expected]) => {
              const button = document.querySelector(
                `#facet-${group} .facet-opt[data-facet-value="${value}"]`);
              return button && button.querySelector('.facet-count').textContent === expected;
            }""", arg=[group, value, expected], timeout=10000)
        return count(group, value)

    # Empty query: counts are the scope totals.
    assert expect_count("presentation", "Poster", "3")["disabled"] is False
    assert expect_count("presentation", "Oral", "1")["disabled"] is False
    assert expect_count("topic", "Generative", "2")
    assert expect_count("topic", "Agents", "2")

    # Query narrows every group.
    assert expect_count("year", "2026", "4")["disabled"] is False
    page.evaluate("window.yearBefore = document.querySelector('#facet-year .facet-opt')")
    page.locator("#top-search").fill("diffusion")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => lastPage.q === 'diffusion' && lastPage.total === 3 && !batch")
    expect_count("year", "2026", "3")
    assert page.evaluate("window.yearBefore === document.querySelector('#facet-year .facet-opt')")
    assert expect_count("presentation", "Poster", "2")
    assert expect_count("presentation", "Oral", "1")
    assert expect_count("topic", "Generative", "2")
    assert expect_count("topic", "Agents", "1")
    assert expect_count("track", "Main", "2")
    assert expect_count("track", "Workshop", "1")
    # Options order by the same query counts they display, so the visible
    # head of a group is what the query actually contains most of.
    topic_order = page.locator("#facet-topic .facet-opt").evaluate_all(
        "rows => rows.map(row => row.dataset.facetValue)")
    assert topic_order == ["Generative", "Agents"], topic_order

    # Selecting Poster: its own group keeps switch-to counts, others narrow.
    page.locator('#facet-presentation .facet-opt[data-facet-value="Poster"]').click()
    page.wait_for_function("() => lastPage.total === 2 && !batch")
    poster = expect_count("presentation", "Poster", "2")
    oral = expect_count("presentation", "Oral", "1")
    assert poster["pressed"] == "true" and poster["disabled"] is False, poster
    assert oral["disabled"] is False, oral
    assert expect_count("topic", "Generative", "1")
    assert expect_count("topic", "Agents", "1")

    # Adding Agents: Oral would now yield nothing — shown as 0, disabled —
    # while Generative keeps its switch-to count and Poster stays removable.
    page.locator('#facet-topic .facet-opt[data-facet-value="Agents"]').click()
    page.wait_for_function("() => lastPage.total === 1 && !batch")
    oral = expect_count("presentation", "Oral", "0")
    assert oral["disabled"] is True, oral
    assert expect_count("topic", "Generative", "1")["disabled"] is False
    poster = count("presentation", "Poster")
    assert poster["pressed"] == "true" and poster["disabled"] is False, poster

    # Clearing restores scope totals and re-enables everything.
    page.locator("#clear-filters-btn").click()
    page.locator("#top-search").fill("")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => lastPage.q === '' && lastPage.total === 4 && !batch")
    assert expect_count("presentation", "Poster", "3")["disabled"] is False
    assert expect_count("presentation", "Oral", "1")["disabled"] is False
    assert "计数为已加载范围内的篇数" not in page.locator("#filters").inner_text()
    # A staged mobile count update keeps an unchanged year target connected.
    page.set_viewport_size({"width": 390, "height": 844})
    page.locator("#filter-btn").click()
    expect(page.locator("#filter-dialog")).to_be_visible()
    expect_count("year", "2026", "4")
    page.evaluate("window.mobileYear = document.querySelector('#facet-year .facet-opt')")
    page.evaluate("window.mobileYear.focus()")
    page.locator('#facet-presentation .facet-opt[data-facet-value="Poster"]').dispatch_event("click")
    expect_count("year", "2026", "3")
    assert page.evaluate("window.mobileYear === document.querySelector('#facet-year .facet-opt')")
    assert page.evaluate("document.activeElement === window.mobileYear")
    page.keyboard.press("Space")
    page.locator("#drawer-apply").click()
    page.wait_for_function("() => lastPage.total === 3 && !batch")
    context.close()
    print("PASS facet counts follow the query, switch-to within group, zero disabled")

def check_recently_viewed_papers(browser, url):
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    page.goto(url + "?scope=neurips%2F2026")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    # Nothing viewed yet: the group exists but is empty, no clear button.
    page.locator("#search-history").click()
    viewed_group = page.locator("#search-dropdown section", has_text="最近查看的论文")
    expect(viewed_group).to_contain_text("暂无记录")
    assert page.get_by_role("button", name="清除最近查看").count() == 0
    page.keyboard.press("Escape")

    # Open two papers; the second viewed leads the list, no duplicates.
    ids = page.locator("#results .card").evaluate_all("(rows) => rows.map(row => row.dataset.id)")
    for paper_id in (ids[0], ids[1], ids[0]):
        page.locator(f"#results .card[data-id='{paper_id}'] [data-detail]").click()
        expect(page.locator("#modal")).to_be_visible()
        page.wait_for_function("() => document.querySelector('#paper-title')?.textContent !== '正在打开论文…'")
        page.keyboard.press("Escape")
        expect(page.locator("#modal")).to_be_hidden()
        page.wait_for_function("() => !location.hash")
    stored = page.evaluate("() => JSON.parse(localStorage.getItem('acp-viewed-v1'))")
    assert [item["id"] for item in stored] == [ids[0], ids[1]], stored
    assert all(item["title"] and item["venue"] and item["year"] for item in stored), stored

    # The dropdown lists them newest first; clicking reopens the reader.
    page.locator("#search-history").click()
    items = viewed_group.locator(".history-item")
    assert items.count() == 2
    assert stored[0]["title"].split(" ")[0] in items.first.inner_text()
    items.nth(1).click()
    expect(page.locator("#modal")).to_be_visible()
    page.wait_for_function("(id) => location.hash === '#paper=' + encodeURIComponent(id)", arg=ids[1])
    # The hash is set synchronously on open; the viewed record is written
    # when the paper actually renders. Wait for the render (as above), or
    # Escape on a slow machine closes the reader before it records.
    page.wait_for_function("() => document.querySelector('#paper-title')?.textContent !== '正在打开论文…'")
    page.keyboard.press("Escape")
    expect(page.locator("#modal")).to_be_hidden()
    page.wait_for_function("() => !location.hash")

    # Reopening moved it to the front; removing one entry keeps the other.
    page.locator("#search-history").click()
    stored = page.evaluate("() => JSON.parse(localStorage.getItem('acp-viewed-v1'))")
    assert [item["id"] for item in stored] == [ids[1], ids[0]], stored
    viewed_group.locator(".history-row").first.locator("button").nth(1).click()
    page.wait_for_function(
        "(id) => JSON.parse(localStorage.getItem('acp-viewed-v1') || '[]')"
        ".map((item) => item.id).join(',') === id",
        arg=ids[0])

    # Clear-all empties the group and the storage key.
    page.get_by_role("button", name="清除最近查看").click()
    expect(viewed_group).to_contain_text("暂无记录")
    assert page.evaluate("() => JSON.parse(localStorage.getItem('acp-viewed-v1'))") == []
    context.close()
    print("PASS recently viewed papers recorded, reopened, removed, cleared")

def check_continue_surface(browser, url):
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    page.goto(url + "?scope=neurips%2F2026")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    # First visit: no continuity yet, the section does not exist visually.
    expect(page.locator("#continue")).to_be_hidden()
    ids = page.locator("#results .card").evaluate_all("(rows) => rows.map(row => row.dataset.id)")
    # View one paper, save another unread, run and save a search.
    page.locator(f"#results .card[data-id='{ids[0]}'] [data-detail]").click()
    page.wait_for_function("() => document.querySelector('#paper-title')?.textContent !== '正在打开论文…'")
    page.keyboard.press("Escape")
    expect(page.locator("#modal")).to_be_hidden()
    page.locator(f"#results .card[data-id='{ids[1]}'] [data-list]").click()
    page.wait_for_function("() => document.querySelector('#list-count').textContent === '1'")
    page.locator("#top-search").fill("diffusion")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => !batch && lastPage.q === 'diffusion'")
    # A query hides the continue surface: results are the task.
    expect(page.locator("#continue")).to_be_hidden()
    page.locator("#results-menu summary").click()
    page.locator("#save-search-btn").click()
    page.wait_for_function("() => JSON.parse(localStorage.getItem('acp-saved-v1') || '[]').length === 1")
    # Bare return: continuity leads, loaded papers stay below.
    page.goto(url)
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    expect(page.locator("#continue")).to_be_visible()
    expect(page.locator("#continue-title")).to_have_text("继续研究")
    for heading in ("最近查看", "阅读清单未读", "已保存的搜索"):
        expect(page.locator(".continue-group h3", has_text=heading)).to_be_visible()
    expect(page.locator(".continue-group", has_text="阅读清单未读")).to_contain_text("未读 1 篇")
    continue_top = page.locator("#continue").evaluate("(el) => el.getBoundingClientRect().top")
    results_top = page.locator("#query-workspace").evaluate("(el) => el.getBoundingClientRect().top")
    assert continue_top < results_top, (continue_top, results_top)
    # Recently viewed opens the reader; saved search restores the query.
    page.locator(".continue-group", has_text="最近查看").locator(".continue-item").first.click()
    expect(page.locator("#modal")).to_be_visible()
    page.wait_for_function("(id) => location.hash === '#paper=' + encodeURIComponent(id)", arg=ids[0])
    page.keyboard.press("Escape")
    expect(page.locator("#modal")).to_be_hidden()
    page.locator(".continue-group", has_text="已保存的搜索").locator(".continue-item").first.click()
    page.wait_for_function("() => !batch && lastPage.q === 'diffusion'")
    expect(page.locator("#continue")).to_be_hidden()
    context.close()
    print("PASS continue surface leads bare return, hides on query, opens and restores")

def check_read_state_marks(browser, url):
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    page.goto(url + "?scope=neurips%2F2026")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    ids = page.locator("#results .card").evaluate_all("(rows) => rows.map(row => row.dataset.id)")
    assert page.locator("#results .card.read").count() == 0
    # Opening a paper marks its card read in place, no re-search needed.
    page.locator(f"#results .card[data-id='{ids[0]}'] [data-detail]").click()
    page.wait_for_function("() => document.querySelector('#paper-title')?.textContent !== '正在打开论文…'")
    page.keyboard.press("Escape")
    expect(page.locator("#modal")).to_be_hidden()
    card = page.locator(f"#results .card[data-id='{ids[0]}']")
    expect(card).to_have_class("card read")
    expect(card.locator(".read-mark")).to_have_text("已读")
    assert page.locator(f"#results .card[data-id='{ids[1]}'].read").count() == 0
    page.wait_for_function(
        "(id) => JSON.parse(localStorage.getItem('acp-read-v1') || '[]').join(',') === id",
        arg=ids[0])
    # The mark survives reload and a fresh search render. Wait for the
    # reader-close history traversal to settle first: reloading mid-
    # traversal aborts the navigation (ERR_ABORTED) on slow runners.
    page.wait_for_function("() => location.hash === ''")
    page.reload(wait_until="domcontentloaded")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    expect(page.locator(f"#results .card[data-id='{ids[0]}'] .read-mark")).to_have_text("已读")
    # Clearing recent records in settings also clears read marks.
    page.locator("#settings-btn").click()
    page.locator("#settings-clear-recent").click()
    page.wait_for_function("() => JSON.parse(localStorage.getItem('acp-read-v1') || '[]').length === 0")
    page.keyboard.press("Escape")
    page.reload(wait_until="domcontentloaded")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    assert page.locator("#results .card.read").count() == 0
    context.close()
    print("PASS read papers marked in place, persisted, cleared with recents")

def check_unread_only_filter(browser, url):
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    page.goto(url + "?scope=neurips%2F2026")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    total = page.evaluate("() => lastPage.total")
    ids = page.locator("#results .card").evaluate_all("(rows) => rows.map(row => row.dataset.id)")
    # Read the first paper, then turn the filter on: it leaves the list,
    # the count and facet numbers follow, and the state is in the URL
    # and removable as a chip.
    page.locator(f"#results .card[data-id='{ids[0]}'] [data-detail]").click()
    page.wait_for_function("() => document.querySelector('#paper-title')?.textContent !== '正在打开论文…'")
    page.keyboard.press("Escape")
    expect(page.locator("#modal")).to_be_hidden()
    page.locator("#f-unread").check()
    page.wait_for_function("(n) => lastPage.total === n", arg=total - 1)
    assert page.locator(f"#results .card[data-id='{ids[0]}']").count() == 0
    assert "unread=1" in page.url
    expect(page.locator("[data-remove-filter='unread']")).to_contain_text("只看未读")
    # Reading another paper from the filtered list keeps the shown search
    # frozen: the card stays (painted read), the count does not move, the
    # reader still knows its place, and export still states that count.
    first = page.locator("#results .card").first
    first_id = first.get_attribute("data-id")
    first.locator("[data-detail]").click()
    page.wait_for_function("() => document.querySelector('#paper-title')?.textContent !== '正在打开论文…'")
    expect(page.locator("#reader-context")).to_have_text(f"第 1 / {total - 1} 篇")
    page.keyboard.press("Escape")
    expect(page.locator("#modal")).to_be_hidden()
    expect(page.locator(f"#results .card[data-id='{first_id}']")).to_have_class("card read")
    assert page.evaluate("() => lastPage.total") == total - 1
    page.locator("#results-menu summary").click()
    page.locator("#export-results-btn").click()
    expect(page.locator("#export-description")).to_contain_text(f"导出 {total - 1} 篇论文")
    page.keyboard.press("Escape")
    # An exact ID lookup finds its paper even though it has been read.
    page.locator("#top-search").fill(ids[0])
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => lastPage.total === 1")
    expect(page.locator(f"#results .card[data-id='{ids[0]}']")).to_be_visible()
    # Clearing the query re-applies the filter with both read papers out;
    # removing the chip restores the full list.
    page.locator("#top-search").fill("")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("(n) => lastPage.total === n", arg=total - 2)
    page.locator("[data-remove-filter='unread']").click()
    page.wait_for_function("(n) => lastPage.total === n", arg=total)
    assert "unread=1" not in page.url
    # Everything read: the empty state names the filter and undoes it.
    page.evaluate("(all) => localStorage.setItem('acp-read-v1', JSON.stringify(all))", arg=ids)
    page.goto(url + "?scope=neurips%2F2026&unread=1")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total === 0")
    expect(page.locator(".empty-state")).to_contain_text("只看未读")
    page.locator("[data-empty-unread]").click()
    page.wait_for_function("(n) => lastPage.total === n", arg=total)
    context.close()
    print("PASS unread-only filter excludes read, freezes shown search, exact ID bypasses")

def check_related_papers_ranked(browser, url):
    # Related papers are one list ranked by title/author similarity, not
    # corpus-order groups sharing a venue or topic. Fixture papers share
    # authors and debate title stems, so the list is populated, flagged
    # same-author, and clicking an entry opens that paper.
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    page.goto(url + "?scope=neurips%2F2026")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    page.locator("#results .card").first.locator("[data-detail]").click()
    page.wait_for_function("() => document.querySelector('#paper-title')?.textContent !== '正在打开论文…'")
    items = page.locator(".related-list li")
    assert items.count() >= 3, items.count()
    assert page.locator("details.related").count() == 0
    expect(items.first).to_contain_text("同作者")
    current = page.locator("#paper-title").inner_text()
    target = items.first.locator("a").inner_text()
    assert target not in current
    items.first.locator("a").click()
    page.wait_for_function(
        "(t) => document.querySelector('#paper-title')?.textContent.includes(t.slice(0, 20))",
        arg=target)
    assert page.locator(".related-list li").count() >= 1
    context.close()
    print("PASS related papers ranked list, same-author flag, click opens paper")

def check_reader_history_chain(browser, url):
    # Every paper opened inside the reader is its own history entry:
    # Back retraces a related-paper chain instead of leaving the reader,
    # Forward re-enters, and an explicit close exits the whole chain to
    # the results with focus on the last-read paper's card (the return
    # target moves with in-reader navigation; see paper-view.js). The
    # browser's native close-time restore to the originating card is
    # suppressed, so the close lands focus once, on the last-read
    # card (asserted below via a focusin recorder). A chain rooted
    # at a deep link closes to the search URL without reopening it.
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    page.goto(url + "?scope=neurips%2F2026")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    origin = page.locator("#results .card").first.get_attribute("data-id")
    page.locator("#results .card").first.locator("[data-detail]").click()
    page.wait_for_selector("#modal[open] .related-list a")
    def title():
        return page.locator("#paper-title").text_content()
    def wait_change(old):
        page.wait_for_function(
            "(t) => { const el = document.querySelector('#paper-title');"
            " return el && el.textContent !== t && el.textContent !== '正在打开论文…'; }",
            arg=old)
    first = title()
    page.locator(".related-list a").first.click(); wait_change(first)
    second = title()
    second_id = page.evaluate("() => location.hash.slice(7)")
    # The small fixture corpus links back to the first paper; pick a
    # related entry that is neither paper so the chain has three stops.
    page.evaluate("""(seen) => {
      const link = [...document.querySelectorAll('.related-list a')]
        .find((a) => !seen.includes(a.dataset.detail));
      link.click();
    }""", [origin, page.evaluate("() => location.hash.slice(7)")])
    wait_change(second)
    third = title()
    assert len({first, second, third}) == 3, (first, second, third)
    page.go_back(); wait_change(third)
    assert title() == second and page.evaluate("() => document.querySelector('#modal').open")
    page.go_back(); wait_change(second)
    assert title() == first
    page.go_forward(); wait_change(first)
    assert title() == second
    # Closing lands focus exactly once, on the last-read card: the
    # browser's native close-time restore to the originating card is
    # suppressed, not merely corrected a few hundred ms later.
    page.evaluate("""() => {
      window.__focusLandings = [];
      document.addEventListener("focusin", (event) => {
        window.__focusLandings.push(event.target.dataset?.detail || event.target.id || event.target.tagName);
      }, true);
    }""")
    page.keyboard.press("Escape")
    page.wait_for_function(
        "() => !document.querySelector('#modal').open && !location.hash.includes('paper=')")
    page.wait_for_function(
        "(id) => document.activeElement?.dataset?.detail === id", arg=second_id)
    # Focus must settle on the last-read card, not bounce back to the
    # originating card after the traversal restore.
    page.wait_for_timeout(400)
    assert page.evaluate(
        "() => document.activeElement?.dataset?.detail") == second_id
    assert page.evaluate("() => window.__focusLandings") == [second_id]
    # Deep-link root: following a related paper then closing must land on
    # the search URL, not reopen the root paper.
    deep = context.new_page()
    deep.goto(url + "?scope=neurips%2F2026#paper=" + origin)
    deep.wait_for_selector("#modal[open] .related-list a")
    root = deep.locator("#paper-title").text_content()
    deep.locator(".related-list a").first.click()
    deep.wait_for_function(
        "(t) => document.querySelector('#paper-title')?.textContent !== t", arg=root)
    deep.keyboard.press("Escape")
    deep.wait_for_function(
        "() => !document.querySelector('#modal').open && !location.hash.includes('paper=')")
    deep.wait_for_timeout(400)
    assert not deep.evaluate("() => document.querySelector('#modal').open")
    # Clicking an author inside the reader is ordinary navigation: the
    # author search stacks on the chain, Back returns to the paper being
    # read (not the previous chain stop), Forward re-enters the search.
    page.locator("#results .card").first.locator("[data-detail]").click()
    page.wait_for_selector("#modal[open] .related-list a")
    page.locator(".related-list a").first.click(); wait_change(first)
    reading = title()
    reading_url = page.url
    page.locator("#modal-body .authors .author-link").first.click()
    page.wait_for_function(
        "() => !document.querySelector('#modal').open && location.search.includes('author=')"
        " && !location.hash.includes('paper=')")
    page.go_back()
    page.wait_for_function(
        "(t) => document.querySelector('#modal').open"
        " && document.querySelector('#paper-title')?.textContent === t",
        arg=reading)
    assert page.url == reading_url
    page.go_forward()
    page.wait_for_function(
        "() => !document.querySelector('#modal').open && location.search.includes('author=')"
        " && !location.hash.includes('paper=')")
    # A new search submitted beside the open reader stacks above the
    # chain: Back into the chain must restore that entry's search
    # behind the reader, not leave the newer results under the older
    # URL; Forward re-applies the newer search.
    # Docked-reader width: beside the pane the search box stays
    # reachable while reading (in modal mode it is inert behind the
    # dialog, so this stacking cannot happen there).
    stacked_context = fixture_context(browser, viewport={"width": 1440, "height": 900})
    route_fixture(stacked_context)
    stacked = stacked_context.new_page()
    stacked.goto(url + "?q=debate&scope=neurips%2F2026")
    stacked.wait_for_function(
        "() => !batch && lastPage.q === 'debate' && lastPage.total > 1")
    stacked.locator("#results .card").first.locator("[data-detail]").click()
    stacked.wait_for_selector("#modal[open] #paper-title")
    stacked_title = stacked.locator("#paper-title").text_content()
    stacked.locator("#top-search").fill("researchers")
    stacked.locator("#top-search").press("Enter")
    stacked.wait_for_function(
        "() => !batch && lastPage.q === 'researchers' && lastPage.total === 1"
        " && document.querySelector('#modal').open")
    stacked.go_back()
    stacked.wait_for_function(
        "() => !batch && lastPage.q === 'debate' && lastPage.total > 1"
        " && document.querySelector('#modal').open"
        " && location.search.includes('q=debate')")
    assert stacked.locator("#paper-title").text_content() == stacked_title
    stacked.go_forward()
    stacked.wait_for_function(
        "() => !batch && lastPage.q === 'researchers' && lastPage.total === 1"
        " && document.querySelector('#modal').open"
        " && location.search.includes('q=researchers')")
    assert stacked.locator("#paper-title").text_content() == stacked_title
    stacked_context.close()
    context.close()
    print("PASS reader history chain retraces, close exits whole chain")

def check_compact_results_view(browser, url):
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    page.goto(url + "?scope=neurips%2F2026")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    card = page.locator("#results .card").first
    expect(card.locator(".authors")).to_be_visible()
    expect(card.locator(".paper-abstract")).to_be_visible()
    card_height = card.evaluate("(row) => row.getBoundingClientRect().height")
    # Selected quiet actions retain a visible surface after the pointer leaves.
    page.add_style_tag(content="* { transition: none !important; }")
    for theme in ("light", "dark"):
        page.emulate_media(color_scheme=theme)
        for selector in ("[data-list]", "[data-compare]"):
            button = card.locator(selector)
            expect(button).to_have_attribute("aria-pressed", "false")
            page.mouse.move(0, 0)
            idle = button.evaluate("(el) => getComputedStyle(el).backgroundColor")
            button.click()
            expect(button).to_have_attribute("aria-pressed", "true")
            page.mouse.move(0, 0)
            assert button.evaluate("(el) => getComputedStyle(el).backgroundColor") != idle
            button.click()
            expect(button).to_have_attribute("aria-pressed", "false")
    page.emulate_media(color_scheme="light")
    # Loading rows must share the result surface in both density modes.
    box = '(el) => { const s = getComputedStyle(el); return [s.paddingTop, s.paddingRight, s.paddingBottom, s.paddingLeft, s.borderTopWidth, s.borderRightWidth, s.borderBottomWidth, s.borderLeftWidth, s.borderRadius, s.backgroundColor, s.marginBottom]; }'
    skeleton = page.locator('#search-skeleton .card').first
    assert card.evaluate(box) == skeleton.evaluate(box)
    assert card.evaluate(box)[8] != '0px'

    page.locator("#results-view-btn").click()
    expect(page.locator("#results-view-btn")).to_have_attribute("aria-pressed", "true")
    expect(card.locator(".authors")).to_be_hidden()
    expect(card.locator(".paper-abstract")).to_be_hidden()
    assert card.evaluate("(row) => row.getBoundingClientRect().height") < card_height
    assert card.evaluate(box) == skeleton.evaluate(box)
    assert card.evaluate(box)[8] == '0px'
    assert page.evaluate("() => localStorage.getItem('acp-results-view-v1')") == "compact"

    # E still previews the abstract in place; Left/Right skips the hidden
    # author links instead of taking invisible focus.
    card.locator(".paper-title a").focus()
    page.keyboard.press("e")
    expect(card.locator(".paper-abstract")).to_be_visible()
    page.keyboard.press("e")
    expect(card.locator(".paper-abstract")).to_be_hidden()
    page.keyboard.press("ArrowRight")
    assert page.evaluate("() => document.activeElement.classList.contains('abstract-toggle')")

    # The preference survives reload (applied before first paint), and
    # toggling back restores the full card.
    page.reload()
    page.wait_for_function("() => document.documentElement.dataset.resultsView === 'compact'")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    expect(page.locator("#results .card").first.locator(".authors")).to_be_hidden()
    page.locator("#results-view-btn").click()
    expect(page.locator("#results-view-btn")).to_have_attribute("aria-pressed", "false")
    expect(page.locator("#results .card").first.locator(".authors")).to_be_visible()
    context.close()
    print("PASS compact results view toggles, previews, persists")

def check_saved_searches_in_rail(browser, url):
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    page.goto(url + "?scope=neurips%2F2026")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    page.locator("#top-search").fill("debate")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => lastPage.q === 'debate' && lastPage.total > 0 && !batch")
    # Nothing saved: no rail section at all.
    expect(page.locator("#rail-saved")).to_be_hidden()

    # Saving puts the search in the rail, marked as the current one.
    page.locator("#results-menu summary").click()
    page.locator("#save-search-btn").click()
    expect(page.locator("#rail-saved")).to_be_visible()
    item = page.locator(".rail-saved-item").first
    expect(item).to_contain_text("debate")
    expect(item).to_have_attribute("aria-current", "true")

    # Moving to another query clears the current mark; one click in the
    # rail restores the saved search and its mark.
    page.locator("#top-search").fill("quokka")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => state.q === 'quokka' && lastPage.q === 'quokka'")
    assert item.get_attribute("aria-current") is None
    item.click()
    page.wait_for_function("() => state.q === 'debate' && lastPage.q === 'debate'")
    expect(page.locator(".rail-saved-item").first).to_have_attribute("aria-current", "true")

    # Reload keeps it; deleting from the rail removes the section.
    page.reload()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    expect(page.locator(".rail-saved-item")).to_have_count(1)
    page.locator(".rail-saved-row").first.hover()
    page.locator(".rail-saved-remove").first.click()
    expect(page.locator("#rail-saved")).to_be_hidden()
    assert page.evaluate("() => JSON.parse(localStorage.getItem('acp-saved-v1'))") == []

    # Deletion is undoable from the toast, restoring the entry; deleting
    # again without undo leaves it gone.
    page.locator("#toast .toast-action").click()
    expect(page.locator(".rail-saved-item")).to_have_count(1)
    assert len(page.evaluate("() => JSON.parse(localStorage.getItem('acp-saved-v1'))")) == 1
    page.locator(".rail-saved-row").first.hover()
    page.locator(".rail-saved-remove").first.click()
    expect(page.locator("#rail-saved")).to_be_hidden()

    # At scale the rail list scrolls in its own bounded region instead
    # of pushing scope and filters down the rail, and collections that
    # differ only by scope get distinguishable row labels.
    page.evaluate("""() => localStorage.setItem('acp-saved-v1', JSON.stringify([
      {name: '“debate” · NeurIPS 2026', state: {q: 'debate', scope: ['neurips/2026']}},
      {name: '“debate” · ICML 2025', state: {q: 'debate', scope: ['icml/2025']}},
      ...Array.from({length: 23}, (_, i) => ({name: `“topic ${i}”`, state: {q: `topic ${i}`, scope: ['neurips/2026']}})),
    ]))""")
    page.reload()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    expect(page.locator(".rail-saved-item")).to_have_count(25)
    labels = page.locator(".rail-saved-item").evaluate_all("rows => rows.slice(0, 2).map(row => row.textContent)")
    assert "NeurIPS 2026" in labels[0] and "ICML 2025" in labels[1], labels
    bounds = page.evaluate("""() => {
      const list = document.querySelector('#rail-saved-list');
      const scope = document.querySelector('.rail-scope');
      return {client: list.clientHeight, scroll: list.scrollHeight,
        scopeTop: scope.getBoundingClientRect().top, inner: innerHeight};
    }""")
    assert bounds["scroll"] > bounds["client"], bounds
    assert bounds["scopeTop"] < bounds["inner"], bounds

    # Narrow screens hide the rail section; the history dropdown is
    # their path to saved searches.
    page.evaluate("""() => localStorage.setItem('acp-saved-v1', JSON.stringify([
      {name: '“debate” · NeurIPS 2026', state: {q: 'debate', scope: ['neurips/2026']}}]))""")
    page.set_viewport_size({"width": 390, "height": 844})
    page.reload()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    expect(page.locator("#rail-saved")).to_be_hidden()
    context.close()
    print("PASS saved searches live in the rail, restore, delete, hide on narrow")

def check_paper_notes(browser, url):
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    page.goto(url + "?scope=neurips%2F2026")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    ids = page.locator("#results .card").evaluate_all("(rows) => rows.map(row => row.dataset.id)")
    # Write a note in the reader; closing flushes the autosave.
    page.locator(f"#results .card[data-id='{ids[0]}'] [data-detail]").click()
    page.wait_for_function("() => document.querySelector('#paper-title')?.textContent !== '正在打开论文…'")
    page.locator("#reader-note-text").fill("与错误一致性相关，weak eval")
    page.keyboard.press("Escape")
    expect(page.locator("#modal")).to_be_hidden()
    card = page.locator(f"#results .card[data-id='{ids[0]}']")
    expect(card.locator(".note-mark")).to_have_text("笔记")
    assert "错误一致性" in card.locator(".card-note").inner_text()
    # The card paints optimistically. Wait for the separate, locked
    # storage write before inspecting the committed record.
    page.wait_for_function(
        "(id) => JSON.parse(localStorage.getItem('acp-notes-v1') || '{}')[id]?.text",
        arg=ids[0])
    stored = page.evaluate("() => JSON.parse(localStorage.getItem('acp-notes-v1'))")
    assert stored[ids[0]]["text"] == "与错误一致性相关，weak eval", stored
    # A saved note keeps its paper: the editor promises the paper can be
    # found in the reading list by its note, so saving the note on an
    # unsaved paper adds it to the list.
    page.wait_for_function(
        "(id) => JSON.parse(localStorage.getItem('acp-reading-list-v1') || '[]')"
        ".some((paper) => paper.id === id)", arg=ids[0])
    # Note text is not ordinary-search input: a word that exists only
    # in the note finds nothing, in Chinese or English.
    page.locator("#top-search").fill("错误一致性")
    page.keyboard.press("Enter")
    page.wait_for_function("() => lastPage.total === 0")
    page.locator("#top-search").fill("weak")
    page.keyboard.press("Enter")
    page.wait_for_function("() => lastPage.q === 'weak' && lastPage.total === 0")
    # Noted-only narrows an empty query to the noted paper and rides the URL.
    page.locator("#top-search").fill("")
    page.keyboard.press("Enter")
    page.wait_for_function("() => lastPage.total > 1")
    page.locator("#f-noted").check()
    page.wait_for_function("() => lastPage.total === 1")
    assert "noted=1" in page.url
    page.locator("#f-noted").uncheck()
    page.wait_for_function("() => lastPage.total > 1")
    # Blanking the note deletes it and unmarks the card.
    page.locator(f"#results .card[data-id='{ids[0]}'] [data-detail]").click()
    page.wait_for_function("() => document.querySelector('#paper-title')?.textContent !== '正在打开论文…'")
    assert page.locator("#reader-note-text").input_value() == "与错误一致性相关，weak eval"
    page.locator("#reader-note-text").fill("")
    page.keyboard.press("Escape")
    expect(page.locator("#modal")).to_be_hidden()
    assert page.locator(f"#results .card[data-id='{ids[0]}'] .note-mark").count() == 0
    page.wait_for_function(
        "() => Object.keys(JSON.parse(localStorage.getItem('acp-notes-v1'))).length === 0")
    context.close()
    print("PASS paper notes write, mark, decoupled from search, filter, delete")

def check_cross_tab_notes_and_translations(browser, url):
    # Two tabs share one local store. A clean note editor adopts the
    # other tab's saved version (even while focused); a dirty draft
    # facing a different saved version holds autosave and offers the
    # choice instead of silently overwriting either side; summary
    # translations painted from the cache follow the other tab's
    # additions and clears without a reload.
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    first = context.new_page()
    second = context.new_page()
    for page in (first, second):
        page.goto(url + "?scope=neurips%2F2026")
        page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    ids = first.locator("#results .card").evaluate_all("(rows) => rows.map(row => row.dataset.id)")

    def open_note(page, paper_id):
        page.locator(f"#results .card[data-id='{paper_id}'] [data-detail]").click()
        page.wait_for_function("() => document.querySelector('#paper-title')?.textContent !== '正在打开论文…'")
        page.wait_for_selector("#reader-note-text")

    def stored_note(page, paper_id):
        return page.evaluate(
            "(id) => JSON.parse(localStorage.getItem('acp-notes-v1') || '{}')[id]?.text || ''",
            paper_id)

    open_note(first, ids[0])
    first.locator("#reader-note-text").fill("原始笔记")
    first.wait_for_function(
        "(id) => JSON.parse(localStorage.getItem('acp-notes-v1') || '{}')[id]?.text === '原始笔记'",
        arg=ids[0])
    open_note(second, ids[0])
    assert second.locator("#reader-note-text").input_value() == "原始笔记"
    # Focused but clean in the first tab: the second tab's save is
    # adopted, not left stale to be typed over.
    first.locator("#reader-note-text").click()
    second.locator("#reader-note-text").fill("第二标签的新判断")
    second.wait_for_function(
        "(id) => JSON.parse(localStorage.getItem('acp-notes-v1') || '{}')[id]?.text === '第二标签的新判断'",
        arg=ids[0])
    first.wait_for_function(
        "() => document.querySelector('#reader-note-text').value === '第二标签的新判断'")
    assert "已同步另一标签页" in first.locator("[data-note-status]").inner_text()
    # Dirty draft here, different version saved there (written through
    # the second tab's storage, as its editor would): autosave holds,
    # the stored version stands, and the choice is offered with the
    # other version visible.
    first.locator("#reader-note-text").fill("第一标签的草稿")
    second.evaluate(
        "(id) => localStorage.setItem('acp-notes-v1', JSON.stringify({[id]: {text: '远程版本', updated: Date.now()}}))",
        ids[0])
    expect(first.locator("[data-note-conflict]")).to_be_visible()
    assert "远程版本" in first.locator("[data-note-conflict-text]").inner_text()
    first.wait_for_timeout(900)
    assert stored_note(first, ids[0]) == "远程版本"
    first.locator("[data-note-keep-mine]").click()
    first.wait_for_function(
        "(id) => JSON.parse(localStorage.getItem('acp-notes-v1') || '{}')[id]?.text === '第一标签的草稿'",
        arg=ids[0])
    expect(first.locator("[data-note-conflict]")).to_be_hidden()
    # Same conflict, resolved the other way.
    first.locator("#reader-note-text").fill("又一份草稿")
    second.evaluate(
        "(id) => localStorage.setItem('acp-notes-v1', JSON.stringify({[id]: {text: '远程第二版', updated: Date.now()}}))",
        ids[0])
    expect(first.locator("[data-note-conflict]")).to_be_visible()
    first.locator("[data-note-use-remote]").click()
    assert first.locator("#reader-note-text").input_value() == "远程第二版"
    first.wait_for_timeout(900)
    assert stored_note(first, ids[0]) == "远程第二版"
    first.keyboard.press("Escape")
    second.keyboard.press("Escape")
    expect(first.locator("#modal")).to_be_hidden()
    expect(second.locator("#modal")).to_be_hidden()
    # Summary translations follow the other tab: an entry saved there
    # paints here, and a clear there unpaints here, without a reload.
    second.evaluate("""async () => {
      const paper = lastPage.papers[0];
      const digest = [...new Uint8Array(await crypto.subtle.digest(
        'SHA-256', new TextEncoder().encode(
          JSON.stringify([paper.id, paper.title || '', paper.abstract || '']))))]
        .map((byte) => byte.toString(16).padStart(2, '0')).join('');
      localStorage.setItem('acp-translation-summaries-v1', JSON.stringify({
        generation: 1,
        items: [{paper_id: paper.id, source_digest: digest,
                 source_title: paper.title, title: '译题',
                 abstract: '译文摘要', created_at: new Date().toISOString()}],
      }));
    }""")
    card = first.locator(f"#results .card[data-id='{ids[0]}']")
    expect(card.locator(".translated-mark")).to_have_text("已译")
    second.evaluate(
        "() => localStorage.setItem('acp-translation-summaries-v1', JSON.stringify({generation: 2, items: []}))")
    expect(card.locator(".translated-mark")).to_have_count(0)
    context.close()
    print("PASS cross-tab notes adopt or conflict by choice, translations sync")

def check_note_save_race_and_clear_confirm(browser, url):
    # Forced timing: another tab holds the notes lock while a save is
    # in flight and typing continues. Closing the page (and, separately,
    # the queued async flush) must land the latest text — the newer
    # draft is this editor's own, never a conflict against itself.
    # Clearing all notes takes an explicit confirmation.
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    first = context.new_page()
    second = context.new_page()
    for page in (first, second):
        page.goto(url + "?scope=neurips%2F2026")
        page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    ids = first.locator("#results .card").evaluate_all("(rows) => rows.map(row => row.dataset.id)")

    def hold_lock():
        second.evaluate("""() => {
          window.__releaseNoteLock = null;
          navigator.locks.request('acp-notes-v1', () =>
            new Promise((resolve) => { window.__releaseNoteLock = resolve; }));
        }""")
        second.wait_for_function("() => !!window.__releaseNoteLock")

    def stored(page):
        return page.evaluate(
            "(id) => JSON.parse(localStorage.getItem('acp-notes-v1') || '{}')[id]?.text || ''",
            ids[0])

    def open_note(page):
        page.locator(f"#results .card[data-id='{ids[0]}'] [data-detail]").click()
        page.wait_for_function("() => document.querySelector('#paper-title')?.textContent !== '正在打开论文…'")
        page.wait_for_selector("#reader-note-text")

    # Pagehide path: save waits on the lock, typing continues, page closes.
    hold_lock()
    open_note(first)
    first.locator("#reader-note-text").fill("第一版")
    first.wait_for_timeout(900)
    assert stored(first) == "", stored(first)
    first.locator("#reader-note-text").fill("第一版加最后补充")
    first.reload(wait_until="domcontentloaded")
    first.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    assert stored(first) == "第一版加最后补充", stored(first)
    second.evaluate("() => window.__releaseNoteLock()")
    # The reload restores the reader from the hash; reopening shows the
    # last typed text, not the version that was waiting on the lock.
    first.wait_for_selector("#reader-note-text")
    assert first.locator("#reader-note-text").input_value() == "第一版加最后补充"
    # Async path: both flushes queue behind the held lock, latest wins.
    hold_lock()
    first.locator("#reader-note-text").fill("第二轮第一版")
    first.wait_for_timeout(900)
    first.locator("#reader-note-text").fill("第二轮最终版")
    first.wait_for_timeout(900)
    second.evaluate("() => window.__releaseNoteLock()")
    first.wait_for_function(
        "(id) => JSON.parse(localStorage.getItem('acp-notes-v1') || '{}')[id]?.text === '第二轮最终版'",
        arg=ids[0])
    expect(first.locator("[data-note-conflict]")).to_be_hidden()
    first.keyboard.press("Escape")
    expect(first.locator("#modal")).to_be_hidden()
    # Clear-all asks first; cancelling keeps every note.
    first.locator("#settings-btn").click()
    first.locator("#settings-clear-notes").click()
    expect(first.locator("#clear-notes-dialog")).to_be_visible()
    assert "1 篇论文" in first.locator("#clear-notes-description").inner_text()
    first.locator("#clear-notes-dialog [data-close]").first.click()
    expect(first.locator("#clear-notes-dialog")).to_be_hidden()
    assert stored(first) == "第二轮最终版", stored(first)
    first.locator("#settings-clear-notes").click()
    first.locator("#confirm-clear-notes").click()
    first.wait_for_function(
        "() => Object.keys(JSON.parse(localStorage.getItem('acp-notes-v1') || '{}')).length === 0")
    context.close()
    print("PASS note save race lands latest draft, clear-all confirms")

def check_cross_tab_collections(browser, url):
    # The continuity collections (read marks, viewed, saved searches)
    # are whole-value arrays shared by every tab. Reading different
    # papers in two tabs keeps both marks (a stale in-memory read set
    # used to overwrite the other tab's mark), the other tab's mark
    # paints here without a reload, and deleting a saved search from
    # a history dropdown that rendered before another tab added one
    # removes the row shown — by identity, not by stale index — while
    # the dropdown itself stays open and current.
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    first = context.new_page()
    second = context.new_page()
    for page in (first, second):
        page.goto(url + "?scope=neurips%2F2026")
        page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    ids = first.locator("#results .card").evaluate_all("(rows) => rows.map(row => row.dataset.id)")

    def open_and_close(page, paper_id):
        page.locator(f"#results .card[data-id='{paper_id}'] [data-detail]").click()
        page.wait_for_function("() => document.querySelector('#paper-title')?.textContent !== '正在打开论文…'")
        page.keyboard.press("Escape")
        expect(page.locator("#modal")).to_be_hidden()

    open_and_close(second, ids[1])
    # The remote read mark paints in the first tab without a reload.
    expect(first.locator(f"#results .card[data-id='{ids[1]}'] .read-mark")).to_have_text("已读")
    open_and_close(first, ids[0])
    first.wait_for_function(
        "(ids) => { const read = JSON.parse(localStorage.getItem('acp-read-v1') || '[]');"
        " return ids.every((id) => read.includes(id)); }",
        arg=ids[:2])
    viewed = first.evaluate(
        "() => JSON.parse(localStorage.getItem('acp-viewed-v1') || '[]').map((item) => item.id)")
    assert set(ids[:2]) <= set(viewed), viewed

    def seed_saved(page, names):
        page.evaluate(
            """(names) => {
              const mk = (q) => ({name: q, state: {q, venue: '', track: '', topic: '', author: '',
                year: '', unread: false, noted: false, sort: 'relevance', per: 20, scope: []}});
              localStorage.setItem('acp-saved-v1', JSON.stringify(names.map(mk)));
            }""", names)

    seed_saved(second, ["alpha", "beta"])
    first.locator("#search-history").click()
    expect(first.locator("#search-dropdown")).to_be_visible()
    expect(first.locator(".history-row", has_text="alpha")).to_be_visible()
    # Another tab saves a new collection while the dropdown is open:
    # it re-renders in place instead of closing or going stale.
    seed_saved(second, ["gamma", "alpha", "beta"])
    expect(first.locator("#search-dropdown")).to_be_visible()
    expect(first.locator(".history-row", has_text="gamma")).to_be_visible()
    first.locator(".history-row", has_text="alpha").locator(".icon-btn").click()
    first.wait_for_function(
        "() => JSON.parse(localStorage.getItem('acp-saved-v1') || '[]')"
        ".map((item) => item.name).join(',') === 'gamma,beta'")
    # Undo restores the deleted entry without dropping the other tab's.
    first.locator(".toast-action").click()
    first.wait_for_function(
        "() => JSON.parse(localStorage.getItem('acp-saved-v1') || '[]')"
        ".map((item) => item.name).join(',') === 'gamma,alpha,beta'")
    context.close()
    print("PASS cross-tab collections merge, delete by identity, dropdown stays current")

def check_acronym_expansion(browser, url):
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    # The ACL fixture paper spells out "Retrieval Augmented Generation" and
    # never uses the acronym; an RAG query must still find it, disclosed.
    page.goto(url + "?scope=acl%2F2024&q=RAG")
    page.wait_for_function("() => !batch && lastPage.q === 'RAG' && lastPage.total === 1")
    expect(page.locator("#result-expansion")).to_be_visible()
    expect(page.locator("#result-expansion")).to_contain_text("RAG ↔ retrieval augmented generation")
    expect(page.locator("#results .card mark").first).to_have_text("Retrieval Augmented Generation")
    # A quoted acronym is exact-only: no expansion, no match, no disclosure.
    page.locator("#top-search").fill('"RAG"')
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => !batch && lastPage.q === '\"RAG\"' && lastPage.total === 0")
    # The note now discloses the quoted-phrase syntax instead; the
    # synonym pair must not be disclosed for an exact-only query.
    expect(page.locator("#result-expansion")).to_be_visible()
    expect(page.locator("#result-expansion")).to_contain_text("引号内按完整短语匹配")
    expect(page.locator("#result-expansion")).not_to_contain_text("RAG ↔")
    # The typed expansion discloses the same synonym pair.
    page.locator("#top-search").fill("retrieval augmented generation")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => !batch && lastPage.q === 'retrieval augmented generation' && lastPage.total === 1")
    expect(page.locator("#result-expansion")).to_contain_text("RAG ↔ retrieval augmented generation")
    # A query with no searchable terms clears the snapshot; the note
    # describes the search on screen, so it must not outlive it and
    # keep disclosing the previous query's expansion.
    page.locator("#top-search").fill("OR")
    page.locator("#top-search").press("Enter")
    expect(page.locator("#result-count")).to_contain_text("请输入可检索的文字或数字")
    expect(page.locator("#result-expansion")).to_be_hidden()
    context.close()
    print("PASS acronym expansion symmetric, disclosed, quoted exact")

def check_query_exclusion(browser, url):
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    # Five fixture titles contain "debate"; three also contain "multi".
    # "-multi" must veto those three, not require the term.
    page.goto(url + "?scope=neurips%2F2026&q=debate%20-multi")
    page.wait_for_function("() => !batch && lastPage.q === 'debate -multi' && lastPage.total === 2")
    expect(page.locator("#result-expansion")).to_be_visible()
    expect(page.locator("#result-expansion")).to_contain_text("已排除 multi")
    assert page.locator("#results .card mark", has_text="multi").count() == 0
    # A query of only an exclusion browses everything else.
    page.locator("#top-search").fill("-debate")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => !batch && lastPage.q === '-debate' && lastPage.total === 1")
    expect(page.locator("#result-expansion")).to_contain_text("已排除 debate")
    context.close()
    print("PASS query exclusion vetoes, disclosed, only-exclusion browses")


def check_query_syntax(browser, url):
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    # "gpt OR debate" is the union (1 + 5), not papers containing "or".
    page.goto(url + "?scope=neurips%2F2026&q=gpt%20OR%20debate")
    page.wait_for_function("() => !batch && lastPage.q === 'gpt OR debate' && lastPage.total === 6")
    def query(q, total):
        page.locator("#top-search").fill(q)
        page.locator("#top-search").press("Enter")
        page.wait_for_function(
            "([q, total]) => !batch && lastPage.q === q && lastPage.total === total",
            arg=[q, total])
    # AND binds tighter than OR: (multi AND agent) OR gpt = 3 + 1.
    query("multi agent OR gpt", 4)
    # Field qualifiers restrict to one field.
    query("title:debate", 5)
    assert page.locator("#results .card mark", has_text="Debate").count() >= 1
    query("abstract:debate", 0)
    query("author:debate", 0)
    # Every fixture paper is co-authored by Li; the qualifier matches
    # authors without highlighting the name inside titles/abstracts.
    query("author:li", 6)
    assert page.locator("#results .card mark").count() == 0
    context.close()
    print("PASS query syntax OR union, precedence, field qualifiers")


def check_zero_result_recovery(browser, url):
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_fixture(context)
    page = context.new_page()
    # A transposed typo names the correction and its verified count;
    # clicking it runs the corrected query.
    page.goto(url + "?scope=neurips%2F2026&q=debtae")
    page.wait_for_function("() => !batch && lastPage.q === 'debtae' && lastPage.total === 0 && lastPage.recovery")
    expect(page.locator(".empty-state")).to_contain_text("你是不是要找“debate”")
    expect(page.locator("[data-empty-recovery]").first).to_contain_text("搜索“debate”（5 篇）")
    page.locator("[data-empty-recovery]").first.click()
    page.wait_for_function("() => !batch && lastPage.q === 'debate' && lastPage.total === 5")
    # An uncorrectable dead term offers dropping it, naming the term.
    page.locator("#top-search").fill("debate quantumxyz")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => !batch && lastPage.total === 0 && lastPage.recovery")
    expect(page.locator("[data-empty-recovery]").first).to_contain_text("去掉“quantumxyz”后搜索（5 篇）")
    # An exclusion that vetoes everything offers removing it.
    page.locator("#top-search").fill("debate -debate")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => !batch && lastPage.total === 0 && lastPage.recovery")
    expect(page.locator("[data-empty-recovery]").first).to_contain_text("去掉排除词后搜索（5 篇）")
    context.close()
    print("PASS zero-result recovery: correction, drop dead term, remove exclusion")

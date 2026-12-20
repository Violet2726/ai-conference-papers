"""Corpus Semantics browser acceptance scenarios."""
from .fixture_support import *

def check_exact_identifier_boundaries(browser, url):
    paper_id = "iclr-2023--CoNloheTs"
    openreview_id = "-CoNloheTs"
    record = [paper_id, "ICLR", 2023, "Exact OpenReview identifier fixture", ["Ada Lovelace"],
              "A unique identity result.", "Main", None, None,
              "https://openreview.net/forum?id=" + openreview_id,
              "https://openreview.net/pdf?id=" + openreview_id, None, openreview_id]
    manifest = {"updated": "fixture", "venues": ["ICLR"], "totals": {"papers": 1},
                "files": [{"path": "papers/iclr/2023.jsonl", "venue": "ICLR", "year": 2023,
                           "papers": 1, "hash": "d" * 64}]}
    context = fixture_context(browser, )
    context.route("**/assets/manifest.json", lambda route: route.fulfill(json=manifest))
    context.route("**/assets/data/**", lambda route: route.fulfill(json=[record]))
    page = context.new_page()
    page.goto(url + "?q=iclr-2023--CoNloheTs&scope=iclr%2F2023")
    page.wait_for_function("() => successfulSearch?.filters.q === 'iclr-2023--CoNloheTs' && !batch")
    queries = [paper_id, record[9], record[10]]
    for query in queries:
        page.locator("#top-search").fill(query)
        page.locator("#top-search").press("Enter")
        page.wait_for_function("(q) => successfulSearch?.filters.q === q && !batch", arg=query)
        actual = page.locator("#results .card").evaluate_all("rows => rows.map(row => row.dataset.id)")
        assert actual == [paper_id], {"query": query, "ids": actual}
    context.close()
    print("PASS exact IDs, OpenReview forum URLs and official PDF URLs")

def check_scientific_tilde_text(browser, url):
    abstract = "5~10 demonstrations are enough; by ~10% on average; only ~50%. " \
               "The formula $x~y$ and inequality $a<b$ keep their mathematical meaning."
    record = ["iclr-2023-tilde-fixture", "ICLR", 2023, "Tilde 5~10 Rule with $a<b$", ["Ada Lovelace"],
              abstract, "Main", None, None, "https://example.com/paper", None, None, None]
    record[7] = "Deep Learning->Robustness"
    manifest = {"updated": "fixture", "venues": ["ICLR"], "totals": {"papers": 1},
                "files": [{"path": "papers/iclr/2023.jsonl", "venue": "ICLR", "year": 2023,
                           "papers": 1, "hash": "f" * 64}]}
    context = fixture_context(browser, viewport={"width": 1440, "height": 900})
    context.route("**/assets/manifest.json", lambda route: route.fulfill(json=manifest))
    context.route("**/assets/data/**", lambda route: route.fulfill(json=[record]))
    page = context.new_page()
    page.goto(url + "?q=tilde&scope=iclr%2F2023")
    page.wait_for_function("() => !batch && lastPage.total === 1")
    card = page.locator("#results .card")
    assert "5~10" in card.locator(".paper-abstract").inner_text()
    metadata = card.locator(".paper-meta").inner_text()
    assert "Deep Learning → Robustness" in metadata and "Deep Learning->Robustness" not in metadata, metadata
    topic_group = page.locator("#facet-topic").locator("xpath=..")
    if topic_group.get_attribute("open") is None:
        topic_group.locator("summary").click()
    topic_option = page.locator("#facet-topic .facet-opt").filter(has_text="Deep Learning → Robustness")
    assert topic_option.get_attribute("data-facet-value") == "Deep Learning->Robustness"
    topic_option.click()
    page.wait_for_function("() => state.topic.length === 1 && state.topic[0] === 'Deep Learning->Robustness' && lastPage.total === 1")
    card.locator("[data-detail]").click()
    expect(page.locator(".full-abstract")).to_contain_text("5~10 demonstrations")
    expect(page.locator(".full-abstract")).to_contain_text("by ~10% on average")
    expect(page.locator(".full-abstract")).to_contain_text("only ~50%")
    fallback = page.evaluate("""raw => {
      const original = window.katex;
      window.katex = undefined;
      const node = document.createElement('div');
      node.innerHTML = renderRichText(raw);
      window.katex = original;
      return node.textContent;
    }""", abstract)
    assert "5~10" in fallback and "~10%" in fallback and "~50%" in fallback, fallback
    assert "x\u00a0y" in fallback and "a<b" in fallback, fallback
    page.keyboard.press("Escape")
    page.locator("#results-menu summary").click()
    page.locator("#export-results-btn").click()
    page.locator("#export-kind").select_option("json")
    with page.expect_download() as result:
        page.locator("#export-download").click()
    exported = json.loads(result.value.path().read_text(encoding="utf-8"))
    assert exported[0]["abstract"] == abstract
    assert exported[0]["topic"] == "Deep Learning->Robustness"
    context.close()
    print("PASS scientific tildes, math fallback, detail and raw JSON")

def check_known_source_groups(browser, url):
    sources = [
        "https://raw.githubusercontent.com/acl-org/acl-anthology/master/data/xml/2024.acl.xml",
        "https://ojs.aaai.org/index.php/AAAI/issue/view/548",
        "https://sparql.dblp.org/sparql",
        "https://example.net/unclassified-source",
    ]
    manifest = {"updated": "fixture", "venues": ["ACL"], "totals": {"papers": 1}, "files": [
        {"path": "papers/acl/2024.jsonl", "venue": "ACL", "year": 2024, "papers": 1,
         "hash": "a" * 64, "sources": sources},
    ]}
    context = fixture_context(browser, viewport={"width": 1440, "height": 900})
    context.route("**/assets/manifest.json", lambda route: route.fulfill(json=manifest))
    page = context.new_page()
    page.goto(url)
    page.wait_for_function("() => typeof window.manifest !== \"undefined\" && !window.manifestLoading")
    page.locator("#start-panel [data-open-scope]").click()
    expect(page.locator("#scope-dialog")).to_be_visible()
    page.locator("#scope-dialog .scope-details > summary").click()
    page.locator("#loaded-entries .venue-group").first.locator("> summary").click()
    edition = page.locator("#loaded-entries .edition-detail")
    edition.locator("summary").first.click()
    labels = edition.locator(".source-group summary").all_inner_texts()
    note = edition.locator(".edition-provenance p").nth(1).inner_text()
    assert labels == ["论文开放档案 · 2 个来源"], labels
    assert "元数据补全" in note and "其他来源" in note, note
    context.close()
    print("PASS known ACL, AAAI and DBLP sources have accurate groups")

def check_author_and_prefix_boundaries(browser, url):
    context = fixture_context(browser, viewport={"width":1440,"height":900})
    route_fixture(context)
    page = context.new_page()
    page.goto(url + "?q=Kinetix&scope=acl%2F2024")
    page.wait_for_function("() => !batch && successfulSearch?.scopeKeys.join(',') === 'acl/2024' && lastPage.total === 1")
    # Name-token matching: surname-first order finds the same author, and a
    # partial token ("Matt") must not substring-match other people.
    page.locator("#f-author").fill("Matthews Michael")
    page.locator("#top-search").focus()
    page.wait_for_function("() => state.author === 'Matthews Michael' && lastPage.total === 1")
    page.locator("#f-author").fill("Matt")
    page.locator("#top-search").focus()
    page.wait_for_function("() => state.author === 'Matt' && lastPage.total === 0")
    page.locator("#f-author").fill("Michael Matthews")
    page.locator("#top-search").focus()
    page.wait_for_function("() => state.author === 'Michael Matthews' && lastPage.total === 1")
    page.locator("#f-author").fill("Beukman")
    page.locator("#top-search").focus()
    page.wait_for_function("() => state.author === 'Beukman' && lastPage.total === 1")
    page.locator("#f-author").fill("")
    page.locator("#top-search").focus()
    page.wait_for_function("() => state.author === '' && lastPage.total === 1")
    page.locator("#top-search").fill("cat*")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => lastPage.q === 'cat*' && lastPage.total === 1")
    assert page.locator("#results .paper-abstract mark").first.inner_text().lower() == "category"
    page.locator("#top-search").fill("cats*")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => lastPage.q === 'cats*' && lastPage.total === 0")
    context.close()
    print("PASS per-author matching and literal prefix boundaries")

def check_ranking_identifiers_and_duplicate_shards(browser, url):
    vision_rows = [
        ["neurips-2026-vision-only", "NeurIPS", 2026, "Vision", ["Author"], "", "Main", None, None, None, None, None, None],
        ["neurips-2026-vision-language", "NeurIPS", 2026, "Vision Language", ["Author"], "", "Main", None, None, None, None, None, None],
    ]
    vision_manifest = {"venues": ["NeurIPS"], "totals": {"papers": 2}, "files": [
        {"path": "papers/neurips/2026.jsonl", "year": 2026, "venue": "NeurIPS", "papers": 2, "hash": "a" * 64},
    ]}
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
    context.route("**/assets/manifest.json", lambda route: route.fulfill(json=vision_manifest))
    context.route("**/assets/data/**", lambda route: route.fulfill(json=vision_rows))
    page = context.new_page()
    page.goto(url + "?q=vision+OR+language&scope=neurips%2F2026")
    page.wait_for_function("() => !batch && successfulSearch?.filters.q === 'vision OR language' && lastPage.total === 2")
    assert page.locator("#results .card").evaluate_all("rows => rows.map(row => row.dataset.id)") == [
        "neurips-2026-vision-language", "neurips-2026-vision-only",
    ]
    context.close()

    tied = {
        "icml/2025": [["icml-2025-stable", "ICML", 2025, "Shared Stable Title", ["Author"], "", "Main", None, None, None, None, None, None]],
        "neurips/2026": [["neurips-2026-stable", "NeurIPS", 2026, "Shared Stable Title", ["Author"], "", "Main", None, None, None, None, None, None]],
    }
    tied_manifest = {"venues": ["ICML", "NeurIPS"], "totals": {"papers": 2}, "files": [
        {"path": "papers/icml/2025.jsonl", "year": 2025, "venue": "ICML", "papers": 1, "hash": "b" * 64},
        {"path": "papers/neurips/2026.jsonl", "year": 2026, "venue": "NeurIPS", "papers": 1, "hash": "c" * 64},
    ]}
    orders = []
    for scope in ("icml%2F2025%2Cneurips%2F2026", "neurips%2F2026%2Cicml%2F2025"):
        context = fixture_context(browser, )
        context.route("**/assets/manifest.json", lambda route: route.fulfill(json=tied_manifest))
        context.route("**/assets/data/**", lambda route: route.fulfill(json=
            tied["icml/2025"] if "/icml/" in route.request.url else tied["neurips/2026"]))
        page = context.new_page()
        page.goto(url + f"?q=Shared+Stable+Title&sort=title&scope={scope}")
        page.wait_for_function("() => !batch && successfulSearch?.keys.length === 2 && lastPage.total === 2")
        orders.append(page.locator("#results .card").evaluate_all("rows => rows.map(row => row.dataset.id)"))
        context.close()
    assert orders[0] == orders[1] == ["icml-2025-stable", "neurips-2026-stable"], orders

    identity = ["icml-2025-idfixture", "ICML", 2025, "A unique retrieval target", ["Ada R&D"],
                "A short abstract", "Main", None, None, "https://example.com/paper", "https://example.com/paper.pdf",
                "10.1145/3626772.3657853", "zCxGCdzreM"]
    identity_manifest = {"venues": ["ICML"], "totals": {"papers": 1}, "files": [
        {"path": "papers/icml/2025.jsonl", "year": 2025, "venue": "ICML", "papers": 1, "hash": "d" * 64},
    ]}
    context = fixture_context(browser, )
    context.route("**/assets/manifest.json", lambda route: route.fulfill(json=identity_manifest))
    context.route("**/assets/data/**", lambda route: route.fulfill(json=[identity]))
    page = context.new_page()
    page.goto(url)
    page.wait_for_function("() => typeof window.manifest !== \"undefined\" && !window.manifestLoading")
    page.locator("#top-search").fill(identity[0])
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => !batch && successfulSearch?.filters.q === 'icml-2025-idfixture' && lastPage.total === 1")
    expect(page.locator("#start-venue")).to_have_value("ICML")
    expect(page.locator("#start-year")).to_have_value("2025")
    queries = [
        identity[0], identity[11], "https://doi.org/" + identity[11], identity[12],
        "https://openreview.net/forum?id=" + identity[12],
    ]
    for query in queries:
        page.locator("#top-search").fill(query)
        page.locator("#top-search").press("Enter")
        page.wait_for_function("(q) => successfulSearch?.filters.q === q && lastPage.total === 1", arg=query)
        assert page.locator("#results .card").get_attribute("data-id") == identity[0]
    context.close()

    duplicate = [identity, [*identity[:3], "Duplicate ID row", *identity[4:]]]
    duplicate_manifest = {"venues": ["ICML"], "totals": {"papers": 2}, "files": [
        {"path": "papers/icml/2025.jsonl", "year": 2025, "venue": "ICML", "papers": 2, "hash": "e" * 64},
    ]}
    context = fixture_context(browser, )
    context.route("**/assets/manifest.json", lambda route: route.fulfill(json=duplicate_manifest))
    context.route("**/assets/data/**", lambda route: route.fulfill(json=duplicate))
    page = context.new_page()
    page.goto(url + "?q=target&scope=icml%2F2025")
    page.wait_for_function("() => !batch && failedLoads.has('icml/2025')")
    assert not page.evaluate("loaded.has('icml/2025')")
    assert page.evaluate("stats.counts['icml/2025'] === undefined")
    assert "论文 ID 重复" in page.evaluate("failedLoads.get('icml/2025').message")
    assert page.locator("#export-results-btn").is_disabled()
    context.close()
    print("PASS OR coverage ranking, stable ties, exact paper identifiers and atomic duplicate rejection")

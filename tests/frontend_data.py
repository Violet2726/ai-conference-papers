"""Frontend Data real-data browser scenarios."""
from .frontend_support import *

def real_scientific_tildes(browser, url):
    cases = [
        ("iclr-2023-dnjZSPGmY5O", "5~10 demonstrations are enough"),
        ("iclr-2023-xE-LtsE-xx", "by ~10% on average"),
        ("iclr-2023-T5nUQDrM4u", "only ~50%"),
    ]
    context = fixture_context(browser, )
    context.route("**/vendor/katex/katex.min.js", lambda route: route.abort())
    page = context.new_page()
    first_id, _ = cases[0]
    page.goto(url + "?q=" + first_id + "&scope=iclr%2F2023")
    for index, (paper_id, phrase) in enumerate(cases):
        if index:
            submit(page, paper_id)
        page.wait_for_function("(id) => !batch && successfulSearch?.filters.q === id && lastPage.total === 1", arg=paper_id, timeout=30_000)
        assert page.locator("#results .card").get_attribute("data-id") == paper_id
        page.locator("#results [data-detail]").click()
        abstract = page.locator(".full-abstract").inner_text()
        assert phrase in abstract, {"id": paper_id, "abstract": abstract[-240:]}
        page.keyboard.press("Escape")
        page.locator("#results-menu summary").click()
        page.locator("#export-results-btn").click()
        page.locator("#export-kind").select_option("json")
        _, payload = download(page, page.locator("#export-download"))
        exported = next(item for item in json.loads(payload) if item["id"] == paper_id)
        assert phrase in exported["abstract"], paper_id
    context.close()
    print("PASS three real ICLR approximation abstracts in plain-text reader and JSON")

def corrected_data_records(browser, url):
    paper_id = "sigir-2024-3626772.3657853"
    doi = "https://doi.org/10.1145/3626772.3657853"
    pdf = "https://dl.acm.org/doi/pdf/10.1145/3626772.3657853"
    context = fixture_context(browser, )
    page = context.new_page()
    page.goto(url + "?q=FeB4RAG&scope=sigir%2F2024")
    page.wait_for_function("() => !batch && successfulSearch?.filters.q === 'FeB4RAG' && lastPage.total === 1", timeout=20_000)
    assert page.locator("#results .card").get_attribute("data-id") == paper_id
    page.locator("#results [data-detail]").click()
    expect(page.locator("#paper-title")).to_contain_text("FeB4RAG")
    abstract = page.locator(".full-abstract").inner_text()
    assert abstract.rstrip().endswith("https://github.com/ielab/FeB4RAG.")
    assert "<a " not in abstract and "urldefense" not in abstract
    links = page.locator(".reader-actions a, .source-links a").evaluate_all("nodes=>nodes.map(a=>({label:a.innerText.trim(),href:a.href}))")
    assert {link["label"] for link in links} == {"DOI", "PDF"}, links
    assert next(link["href"] for link in links if link["label"] == "DOI") == doi
    assert next(link["href"] for link in links if link["label"] == "PDF") == pdf
    assert page.locator(".reader-actions a").first.get_attribute("href") == doi
    page.keyboard.press("Escape")
    page.locator("#results-menu summary").click()
    page.locator("#export-results-btn").click()
    page.locator("#export-kind").select_option("json")
    _, payload = download(page, page.locator("#export-download"))
    item = next(paper for paper in json.loads(payload) if paper["id"] == paper_id)
    assert item["abstract"].rstrip().endswith("https://github.com/ielab/FeB4RAG.")
    assert item["url"] == doi and item["pdf_url"] == pdf and item["doi"] == "10.1145/3626772.3657853"
    page.locator("#results-menu summary").click()
    page.locator("#export-results-btn").click()
    page.locator("#export-kind").select_option("csv")
    _, payload = download(page, page.locator("#export-download"))
    row = next(row for row in csv.DictReader(io.StringIO(payload)) if row["id"] == paper_id)
    assert row["abstract"].rstrip().endswith("https://github.com/ielab/FeB4RAG.")
    assert row["url"] == doi and row["pdf_url"] == pdf and row["doi"] == "10.1145/3626772.3657853"
    context.close()

    context = fixture_context(browser, )
    page = context.new_page()
    page.goto(url + "?q=Kinetix&scope=iclr%2F2025")
    page.wait_for_function("() => !batch && successfulSearch?.filters.q === 'Kinetix' && lastPage.total === 1", timeout=20_000)
    page.locator("#results [data-detail]").click()
    page.locator(".source-links a").first.wait_for(state="visible")
    sources = page.locator(".reader-actions a, .source-links a").evaluate_all("nodes=>nodes.map(a=>({label:a.innerText.trim(),href:a.href}))")
    assert {link["label"] for link in sources} == {"OpenReview", "PDF"}, sources
    assert next(link["href"] for link in sources if link["label"] == "OpenReview") == "https://openreview.net/forum?id=zCxGCdzreM"
    assert next(link["href"] for link in sources if link["label"] == "PDF") == "https://openreview.net/pdf?id=zCxGCdzreM"
    context.close()

    context = fixture_context(browser, )
    page = context.new_page()
    # Author filter matches name tokens in any order: surname-first finds
    # the same paper, while partial tokens match nobody.
    page.goto(url + "?q=Kinetix&scope=iclr%2F2025&author=Matthews+Michael")
    page.wait_for_function("() => !batch && successfulSearch?.filters.author === 'Matthews Michael' && lastPage.total === 1")
    page.locator("#f-author").fill("Michael Matthews")
    page.locator("#top-search").focus()
    page.wait_for_function("() => state.author === 'Michael Matthews' && lastPage.total === 1")
    page.locator("#f-author").fill("Beukman")
    page.locator("#top-search").focus()
    page.wait_for_function("() => state.author === 'Beukman' && lastPage.total === 1")
    context.close()

    context = fixture_context(browser, )
    page = context.new_page()
    sog_query = '"One LLM Token for Explicit Graph Structural Understanding"'
    page.goto(url + "?q=%22One+LLM+Token+for+Explicit+Graph+Structural+Understanding%22&scope=iclr%2F2026")
    page.wait_for_function("q => !batch && successfulSearch?.filters.q === q && lastPage.total === 1", arg=sog_query, timeout=20_000)
    assert page.locator("#results .card").get_attribute("data-id") == "iclr-2026-eXidGkRUFt"
    page.locator("#results-menu summary").click()
    page.locator("#export-results-btn").click()
    page.locator("#export-kind").select_option("json")
    _, payload = download(page, page.locator("#export-download"))
    title_record = json.loads(payload)[0]
    assert title_record["title"] == "$<SOG_k>$: One LLM Token for Explicit Graph Structural Understanding"
    context.close()

    context = fixture_context(browser, )
    page = context.new_page()
    page.goto(url + "?view=browse")
    expect(page.locator("#browse-coverage")).to_contain_text(
        f'{MANIFEST["totals"]["coverage"]["abstract"]:,} / {MANIFEST["totals"]["papers"]:,} 篇含摘要'
    )
    page.locator(".workspace-nav [data-view='search']").click()
    page.locator("#start-load").click()
    wait_rows(page)
    page.locator(".rail-scope [data-open-scope]").click()
    expect(page.locator("#scope-dialog")).to_be_visible()
    page.locator(".scope-details > summary").click()
    edition = page.locator(".edition-detail").filter(has_text="NeurIPS 2026")
    expect(edition).to_contain_text(
        f'摘要 {ENTRY["coverage"]["abstract"]:,}/{ENTRY["papers"]:,}'
    )
    expect(edition).to_contain_text(f'来源数据采集于 {ENTRY["retrieved"]}')
    expect(edition).to_contain_text("会议录用日程")
    expect(edition).not_to_contain_text("论文开放档案")
    expect(edition).to_contain_text("2 个来源")
    expect(edition.locator("a").first).to_have_attribute("href", "https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json")
    context.close()

    context = fixture_context(browser, )
    page = context.new_page()
    page.goto(url + "?scope=iclr%2F2023")
    page.wait_for_function("() => !batch && loaded.has('iclr/2023')", timeout=20_000)
    submit(page, '"high-dimensional spheres"')
    page.wait_for_function("() => successfulSearch?.filters.q.includes('high-dimensional') && lastPage.total > 0")
    assert page.locator("#results .card[data-id='iclr-2023-r90KYcuB7JS']").count() == 1
    page.locator("#results .card[data-id='iclr-2023-r90KYcuB7JS'] [data-detail]").click()
    expect(page.locator(".full-abstract .katex").first).to_be_visible()
    page.keyboard.press("Escape")
    page.locator("#results-menu summary").click()
    page.locator("#export-results-btn").click()
    page.locator("#export-kind").select_option("json")
    _, payload = download(page, page.locator("#export-download"))
    formula = next(paper for paper in json.loads(payload) if paper["id"] == "iclr-2023-r90KYcuB7JS")
    assert "r>0" in formula["abstract"] and "mathcal" in formula["abstract"]
    context.close()

def boundary_records(browser, url):
    sample_manifest = {
        "updated": "test",
        "venues": ["NeurIPS"],
        "totals": {"papers": 3},
        "files": [{"path": "papers/neurips/2026.jsonl", "year": 2026, "venue": "NeurIPS", "papers": 3, "hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}],
    }
    record = [
        "neurips-2026-test-1", "NeurIPS", 2026,
        "LongTitle" * 35 + " <script>diffusion</script>",
        ["Author " + str(index) + " " + "LongName" * 9 for index in range(24)],
        r"\href{javascript:alert(1)}{unsafe link} $ \alpha + " + "x" * 350 + " $",
        "Main", None, None, "javascript:alert(1)", None, None, None,
    ]
    missing = ["neurips-2026-test-2", "NeurIPS", 2026, "Missing optional fields", [], None, None, None, None, None, None, None, None]
    context = fixture_context(browser, viewport={"width": 320, "height": 680}, has_touch=True, is_mobile=browser.browser_type.name != "firefox")
    context.route("**/assets/manifest.json", lambda route: route.fulfill(json=sample_manifest))
    third = ["neurips-2026-test-3", "NeurIPS", 2026, "Second valid paper", ["Another Author"],
             "A separate fixture abstract", "Main", None, None, None, None, None, None]
    context.route("**/assets/data/**", lambda route: route.fulfill(json=[record, missing, third]))
    page = context.new_page()
    open_site(page, url)
    page.locator("#start-load").click()
    wait_rows(page, 3)
    assert page.locator("#results .card").nth(1).locator(".paper-abstract").count() == 0
    expect(page.locator("#results .card").first.locator(".paper-title")).to_contain_text("<script>diffusion</script>")
    page.locator("#results [data-detail]").first.click()
    expect(page.locator(".full-abstract")).to_contain_text("unsafe link")
    expect(page.locator(".full-abstract .katex")).to_be_visible()
    assert page.locator("[href^=javascript]").count() == 0
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # 24 authors collapse to 12 links plus the toggle; expanding reaches all.
    assert page.locator("#modal-body .authors .author-link").count() == 13
    page.locator("#modal-body [data-authors-toggle]").click()
    assert page.locator("#modal-body .authors .author-link").count() == 25
    expect(page.locator("#modal-body .citation pre").first).to_contain_text(record[3])
    context.close()

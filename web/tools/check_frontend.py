"""Browser regression checks for the static site. Start the local server first.

Install Playwright only in the test environment. The production site has no
dependency on this script or on Playwright.
"""

import argparse
import csv
import gzip
import hashlib
import io
import json
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((ROOT / "assets/manifest.json").read_text(encoding="utf-8"))
ENTRY = max((item for item in MANIFEST["files"] if item["venue"] == MANIFEST["venues"][0]), key=lambda item: item["year"])
KEY = ENTRY["path"][7:-6]
SHARD_COUNT = ENTRY["papers"]
EDITION_COUNT = len(MANIFEST["files"])
ROWS = json.loads(gzip.decompress((ROOT / "assets/data" / (KEY + "." + ENTRY["hash"] + ".json.gz")).read_bytes()))

def validate_corpus():
    ids, citekeys = set(), set()
    count = 0
    duplicate_ids = duplicate_keys = 0
    for item in MANIFEST["files"]:
        shard = ROOT / "assets/data" / (item["path"][7:-6] + "." + item["hash"] + ".json.gz")
        raw = shard.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == item["hash"]
        records = json.loads(gzip.decompress(raw))
        assert len(records) == item["papers"]
        for record in records:
            identifier = record[0]
            key = "p" + identifier.encode("utf-8").hex()
            duplicate_ids += identifier in ids
            duplicate_keys += key.lower() in citekeys
            ids.add(identifier)
            citekeys.add(key.lower())
            count += 1
    assert count == MANIFEST["totals"]["papers"]
    print(f"Corpus {count}: duplicate IDs {duplicate_ids}, duplicate citekeys {duplicate_keys}", flush=True)
    assert not duplicate_ids and not duplicate_keys


def open_site(page, url, suffix=""):
    page.goto(url + suffix)
    expect(page.locator("#start-load")).to_be_enabled(timeout=15_000)
    return page.locator("#results .card")


def submit(page, query):
    search = page.locator("#top-search")
    search.fill(query)
    search.press("Enter")


def wait_rows(page, count=20):
    expect(page.locator("#results .card")).to_have_count(count, timeout=15_000)
    expect(page.locator("#results")).not_to_have_attribute("aria-busy", "true")


def download(page, button):
    with page.expect_download() as event:
        button.click()
    result = event.value
    assert not result.failure()
    return result.suggested_filename, result.path().read_text(encoding="utf-8")


def workbench(browser, url, supports_clipboard):
    context = browser.new_context(viewport={"width": 1440, "height": 960}, reduced_motion="reduce")
    page = context.new_page()
    errors, shard_requests = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
    page.on("response", lambda response: errors.append(f"{response.status} {response.url}") if "/fonts/" in response.url and response.status >= 400 else None)
    context.on("request", lambda request: shard_requests.append(request.url) if ".json.gz" in request.url else None)
    rows = open_site(page, url)
    assert not shard_requests
    page.keyboard.press("/")
    expect(page.locator("#top-search")).to_be_focused()
    submit(page, "diffusion")
    expect(page.locator("#scope-dialog")).to_be_visible()
    assert not shard_requests
    page.locator("#load-one-btn").click()
    wait_rows(page)
    expect(page.locator("#scope-dialog")).to_be_hidden()
    assert len(shard_requests) == 1
    assert "/" + KEY + "." in shard_requests[0]
    expect(rows.first.locator("mark").first).to_contain_text("Diffusion", ignore_case=True)
    assert page.evaluate("lastPage.total") > 0
    page.locator("#rail-toggle").click()
    expect(page.locator("#filters-slot")).to_be_hidden()
    expect(page.locator("#rail-toggle")).to_have_attribute("aria-expanded", "false")
    page.locator("#rail-toggle").click()
    expect(page.locator("#filters-slot")).to_be_visible()
    page.locator("#f-per").select_option("50")
    wait_rows(page, 50)
    page.locator("#pager-top").get_by_role("button", name="下一页").click()
    expect(page.locator("#result-count")).to_contain_text("51–100")
    page.go_back()
    expect(page.locator("#result-count")).to_contain_text("1–50")
    page.go_forward()
    expect(page.locator("#result-count")).to_contain_text("51–100")
    page.locator("#f-per").select_option("20")
    wait_rows(page)

    for group, field in [("venue", "venue"), ("year", "year"), ("presentation", "presentation"), ("track", "track"), ("topic", "topic")]:
        options = page.locator("#facet-" + group)
        section = options.locator("..")
        if not section.evaluate("(node) => node.open"):
            section.locator("summary").click()
        options.locator(".facet-opt").first.click()
        assert field + "=" in page.url
        expect(page.locator("[data-remove-filter=" + field + "]")).to_be_visible()
        page.locator("[data-remove-filter=" + field + "]").click()
    author = page.locator("#f-author")
    author.fill("Zian Su")
    author.press("Tab")
    expect(page.locator("[data-remove-filter=author]")).to_be_visible()
    page.locator("[data-remove-filter=author]").click()

    for sort in ("year-asc", "year-desc", "title", "relevance"):
        page.locator("#f-sort").select_option(sort)
        wait_rows(page)
    query = page.locator("#top-search")
    query.evaluate("""el => {
        el.dispatchEvent(new CompositionEvent('compositionstart', {bubbles:true}));
        el.value='扩散';
        el.dispatchEvent(new InputEvent('input', {bubbles:true,isComposing:true,data:'扩散'}));
    }""")
    query.press("Enter")
    assert "q=diffusion" in page.url
    query.evaluate("el => el.dispatchEvent(new CompositionEvent('compositionend', {bubbles:true}))")
    submit(page, '"diffusion models"')
    expect(page.locator("#results .card mark").first).to_be_visible()
    submit(page, "diffusion nonexistentterm")
    expect(page.get_by_role("heading", name="未找到匹配的论文")).to_be_visible()
    page.locator("#f-any").check()
    wait_rows(page)
    expect(page.locator("[data-remove-filter=any]")).to_be_visible()
    page.locator("[data-remove-filter=any]").click()
    submit(page, "agent*")
    wait_rows(page)
    page.locator("#results-menu summary").click()
    page.locator("#save-search-btn").click()
    expect(page.locator("#toast")).to_have_text("已保存当前搜索")
    submit(page, "diffusion")
    wait_rows(page)
    page.locator("#search-history").click()
    expect(page.locator("#search-dropdown")).to_be_visible()
    page.keyboard.press("Enter")
    expect(query).to_have_value("agent*")
    wait_rows(page)
    page.locator("#results-menu summary").click()
    if supports_clipboard:
        context.grant_permissions(["clipboard-read", "clipboard-write"])
        page.locator("#share-search-btn").click()
        share = page.evaluate("navigator.clipboard.readText()")
        assert "scope=" in share
        fresh = browser.new_page()
        fresh.goto(share)
        wait_rows(fresh)
        fresh.close()
    else:
        page.locator("#results-menu summary").press("Escape")

    page.locator("#results-menu summary").click()
    page.locator("#export-results-btn").click()
    page.locator("#export-kind").select_option("csv")
    name, content = download(page, page.locator("#export-download"))
    assert name == "results.csv" and content.startswith("id,venue,year")

    page.locator("#results .paper-title a").first.focus()
    page.keyboard.press("j")
    title = rows.nth(1).locator("[data-detail]")
    expect(title).to_be_focused()
    page.keyboard.press("s")
    expect(page.locator("#list-count")).to_have_text("1")
    page.keyboard.press("Enter")
    expect(page.locator("#modal")).to_be_visible()
    expect(page.locator("#abstract-title")).to_be_visible()
    initial_title = page.locator("#paper-title").inner_text()
    page.keyboard.press("ArrowRight")
    expect(page.locator("#paper-title")).not_to_have_text(initial_title)
    page.keyboard.press("Escape")
    expect(title).to_be_focused()

    for index in range(5):
        rows.nth(index).locator("[data-compare]").click()
    rows.nth(5).locator("[data-compare]").click()
    expect(page.locator("#compare-count")).to_have_text("5")
    page.locator("#compare-open-btn").click()
    expect(page.locator(".compare-table thead th")).to_have_count(6)
    initial = page.locator(".compare-table tbody tr").count()
    page.locator("#show-identical").check()
    assert page.locator(".compare-table tbody tr").count() > initial
    filename, payload = download(page, page.locator("#compare-export"))
    data = list(csv.reader(io.StringIO(payload)))
    assert filename == "compare.csv" and len(data[0]) == 6
    assert {"完整摘要", "PDF", "OpenReview ID"}.issubset({row[0] for row in data})
    page.locator("[data-drop]").first.click()
    expect(page.locator(".compare-table thead th")).to_have_count(5)
    page.keyboard.press("Escape")
    page.locator("#compare-clear-btn").click()

    page.locator("nav [data-view=list]").click()
    expect(page.locator("#reading-list .card")).to_have_count(1)
    for kind, snippet in [("bib", "@inproceedings"), ("ris", "TY  - CONF"), ("md", "## "), ("csv", "id,venue"), ("json", '"authors"')]:
        page.locator("#export-list-btn").click()
        page.locator("#export-kind").select_option(kind)
        name, content = download(page, page.locator("#export-download"))
        assert name == "reading-list." + kind and snippet in content
    page.reload()
    expect(page.locator("#reading-list .card")).to_have_count(1)
    expect(page.locator("#scope")).to_have_text(f"已载入 1/{EDITION_COUNT} 届")
    page.locator("#clear-list-btn").click()
    page.locator("#clear-list-dialog [data-close]").last.click()
    expect(page.locator("#reading-list .card")).to_have_count(1)
    page.locator("#clear-list-btn").click()
    page.locator("#confirm-clear-list").click()
    expect(page.locator("#reading-list")).to_contain_text("阅读清单是空的")
    assert not errors, errors
    context.close()


def mobile(browser, url, is_firefox):
    context = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=not is_firefox, color_scheme="dark")
    page = context.new_page()
    open_site(page, url)
    page.locator("#start-load").click()
    wait_rows(page)
    page.locator("#filter-btn").click()
    expect(page.locator("#filter-dialog")).to_be_visible()
    page.locator("#drawer-slot #facet-venue .facet-opt").first.click()
    page.locator("#filter-dialog").get_by_role("button", name="取消", exact=True).click()
    assert "venue=" not in page.url
    expect(page.locator("#filter-btn")).to_be_focused()
    page.locator("#filter-btn").click()
    page.locator("#drawer-slot #facet-venue .facet-opt").first.click()
    page.locator("#drawer-apply").click()
    assert "venue=NeurIPS" in page.url
    page.locator("#results [data-detail]").first.click()
    expect(page.locator("#modal-body .full-abstract")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#modal")).to_be_hidden()
    page.locator("#settings-btn").click()
    page.locator("[name=theme][value=light]").check()
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    page.locator("[name=theme][value=dark]").check()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    page.locator("[name=theme][value=auto]").check()
    expect(page.locator("html")).not_to_have_attribute("data-theme", "dark")
    page.emulate_media(color_scheme="light")
    assert page.locator("html").evaluate("(el) => getComputedStyle(el).colorScheme") == "light dark"
    context.close()


def failure_cases(browser, url):
    context = browser.new_context()
    page = context.new_page()
    manifest_pattern = "**/assets/manifest.json"
    context.route(manifest_pattern, lambda route: route.fulfill(status=503, body="unavailable"))
    page.goto(url)
    page.locator("#start-panel [data-open-scope]").click()
    expect(page.locator("#manifest-retry")).to_be_visible()
    context.unroute(manifest_pattern)
    page.locator("#manifest-retry").click()
    expect(page.locator("#load-one-btn")).to_be_enabled()
    page.keyboard.press("Escape")
    for response, message in [(None, "下载失败"), (bytes([31, 139, 0, 2]), "解压失败"), (b"{bad json", "无法解析")]:
        def intercept(route):
            if response is None:
                route.abort("internetdisconnected")
            else:
                route.fulfill(status=200, content_type="application/gzip", body=response)
        pattern = "**/assets/data/**"
        context.route(pattern, intercept)
        page.locator("#start-load").click()
        page.locator("#start-panel [data-open-scope]").click()
        expect(page.locator("#load-error")).to_contain_text(message)
        expect(page.locator("#scope")).to_have_text("尚未加载论文")
        context.unroute(pattern, intercept)
        page.keyboard.press("Escape")
    page.locator("#start-panel [data-open-scope]").click()
    page.locator("#retry-load-btn").click()
    expect(page.locator("#scope")).to_have_text(f"已载入 1/{EDITION_COUNT} 届")
    context.close()

    context = browser.new_context()
    context.add_init_script("""Object.defineProperty(window, 'localStorage', {get(){throw Error('disabled')}});
        Object.defineProperty(navigator,'clipboard',{get(){return {writeText(){return Promise.reject(Error('denied'))}}}});""")
    page = context.new_page()
    open_site(page, url)
    page.locator("#start-load").click()
    wait_rows(page)
    page.locator("#results [data-list]").first.click()
    expect(page.locator("#list-count")).to_have_text("1")
    expect(page.locator("#toast")).to_contain_text("无法写入浏览器存储")
    page.locator("#results [data-detail]").first.click()
    page.locator("[data-copy-cite=bib]").click()
    expect(page.locator("#copy-value")).to_have_value(page.locator(".citation pre").first.inner_text())
    context.close()


def deep_link(browser, url):
    paper = ROWS[0]
    context = browser.new_context()
    page = context.new_page()
    requests = []
    context.on("request", lambda request: requests.append(request.url) if ".json.gz" in request.url else None)
    page.goto(url + "#paper=" + paper[0])
    expect(page.locator("#reader-load-actions button")).to_have_text(f"仅加载 {ENTRY['venue']} {ENTRY['year']}")
    assert not requests
    page.locator("#reader-load-actions button").click()
    expect(page.locator("#abstract-title")).to_be_visible(timeout=15_000)
    assert page.evaluate("""async () => {
      const names = ['KaTeX_Size1', 'KaTeX_Size2', 'KaTeX_Size3', 'KaTeX_Size4'];
      const fonts = await Promise.all(names.map(name => document.fonts.load('16px ' + name)));
      return fonts.every(font => font.length === 1);
    }""")
    assert len(requests) == 1
    assert paper[3] in page.locator(".citation pre").first.inner_text()
    page.goto(url + "#paper=neural-mystery")
    expect(page.locator("#modal-body")).to_contain_text("无法从论文 ID")
    expect(page.locator("#reader-load-actions button")).to_have_count(0)
    context.close()


def full_load(browser, url):
    context = browser.new_context()
    page = context.new_page()
    open_site(page, url)
    page.locator("#start-load").click()
    wait_rows(page)
    page.locator("#rail-scope-title").locator("..").locator("[data-open-scope]").click()
    page.locator("#load-all-btn").click()
    page.locator("#pause-btn").click()
    expect(page.locator("#load-status")).to_contain_text("已暂停")
    paused_count = page.evaluate("loaded.size")
    assert paused_count < len(MANIFEST["files"])
    page.locator("#pause-btn").click()
    page.keyboard.press("Escape")
    page.wait_for_function("() => batch === null && stats.total === manifest.totals.papers", timeout=90_000)
    assert page.evaluate("loaded.size") == len(MANIFEST["files"])
    expect(page.locator("#result-count")).to_contain_text(f'{MANIFEST["totals"]["papers"]:,}')
    page.locator("#settings-btn").click()
    page.locator("#restore-clear").click()
    expect(page.locator("#restore-note")).to_contain_text("尚未记住")
    page.reload()
    expect(page.locator("#start-load")).to_be_enabled()
    expect(page.locator("#scope")).to_have_text("尚未加载论文")
    context.close()


def export_and_tabs(browser, url):
    context = browser.new_context()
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
      navigator.locks.request('acp-reading-list-v1', () => new Promise(resolve => { window.releaseListLock = resolve; }));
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


def corrected_data_records(browser, url):
    paper_id = "sigir-2024-3626772.3657853"
    doi = "https://doi.org/10.1145/3626772.3657853"
    pdf = "https://dl.acm.org/doi/pdf/10.1145/3626772.3657853"
    context = browser.new_context()
    page = context.new_page()
    page.goto(url + "?q=FeB4RAG&scope=sigir%2F2024")
    page.wait_for_function("() => !batch && successfulSearch?.filters.q === 'FeB4RAG' && lastPage.total === 1", timeout=20_000)
    assert page.locator("#results .card").get_attribute("data-id") == paper_id
    page.locator("#results [data-detail]").click()
    expect(page.locator("#paper-title")).to_contain_text("FeB4RAG")
    abstract = page.locator(".full-abstract").inner_text()
    assert abstract.rstrip().endswith("https://github.com/ielab/FeB4RAG.")
    assert "<a " not in abstract and "urldefense" not in abstract
    links = page.locator(".source-links a").evaluate_all("nodes=>nodes.map(a=>({label:a.innerText.trim(),href:a.href}))")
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

    context = browser.new_context()
    page = context.new_page()
    page.goto(url + "?q=Kinetix&scope=iclr%2F2025")
    page.wait_for_function("() => !batch && successfulSearch?.filters.q === 'Kinetix' && lastPage.total === 1", timeout=20_000)
    page.locator("#results [data-detail]").click()
    sources = page.locator(".source-links a").evaluate_all("nodes=>nodes.map(a=>({label:a.innerText.trim(),href:a.href}))")
    assert {link["label"] for link in sources} == {"OpenReview", "PDF"}, sources
    assert next(link["href"] for link in sources if link["label"] == "OpenReview") == "https://openreview.net/forum?id=zCxGCdzreM"
    assert next(link["href"] for link in sources if link["label"] == "PDF") == "https://openreview.net/pdf?id=zCxGCdzreM"
    context.close()

    context = browser.new_context()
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

    context = browser.new_context()
    page = context.new_page()
    page.goto(url + "?view=browse")
    expect(page.locator("#browse-coverage")).to_contain_text("96,710 / 97,155 篇含摘要")
    page.locator(".workspace-nav [data-view='search']").click()
    page.locator(".rail-scope [data-open-scope]").click()
    page.locator(".scope-details > summary").click()
    edition = page.locator(".edition-detail").filter(has_text="NeurIPS 2026")
    expect(edition).to_contain_text("摘要 9,002/9,002")
    expect(edition).to_contain_text("来源数据采集于 2026-12-04")
    expect(edition).to_contain_text("当前来源为会议录用日程，目录未列正式论文集来源")
    expect(edition.locator("a").first).to_have_attribute("href", "https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json")
    context.close()

    context = browser.new_context()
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
    context = browser.new_context(viewport={"width": 320, "height": 680}, has_touch=True, is_mobile=browser.browser_type.name != "firefox")
    context.route("**/assets/manifest.json", lambda route: route.fulfill(json=sample_manifest))
    context.route("**/assets/data/**", lambda route: route.fulfill(json=[record, record, missing]))
    page = context.new_page()
    open_site(page, url)
    page.locator("#start-load").click()
    wait_rows(page, 2)
    assert page.locator("#results .card").nth(1).locator(".paper-abstract").count() == 0
    expect(page.locator("#results .card").first.locator(".paper-title")).to_contain_text("<script>diffusion</script>")
    page.locator("#results [data-detail]").first.click()
    expect(page.locator(".full-abstract")).to_contain_text("unsafe link")
    expect(page.locator(".full-abstract .katex")).to_be_visible()
    assert page.locator("[href^=javascript]").count() == 0
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.locator("#modal-body .authors button").count() == 24
    expect(page.locator("#modal-body .citation pre").first).to_contain_text(record[3])
    context.close()


def storage_and_math_fallback(browser, url):
    row = ROWS[0]
    fields = "id venue year title authors abstract track topic presentation url pdf_url doi openreview_id".split()
    saved = dict(zip(fields, row, strict=True))
    saved["title"] = r"Fixture $\alpha$"
    snapshot = {"q": "agent*", "venue": "", "year": "", "track": "", "topic": "",
                "presentation": "", "author": "", "any": False, "sort": "relevance", "per": 20, "scope": [KEY]}
    entries = {
        "acp-theme-v1": "dark",
        "acp-reading-list-v1": json.dumps([saved, None]),
        "acp-loaded-shards-v1": json.dumps([KEY]),
        "acp-recent-v1": json.dumps([snapshot]),
        "acp-saved-v1": json.dumps([{"name": "diffusion", "state": {**snapshot, "q": "diffusion", "venue": ENTRY["venue"], "year": str(ENTRY["year"])}}]),
    }
    context = browser.new_context()
    context.add_init_script(f"""for (const [key,value] of Object.entries({json.dumps(entries)})) {{
      if (localStorage.getItem(key) === null) localStorage.setItem(key,value);
    }}""")
    context.route("**/vendor/katex/katex.min.js", lambda route: route.abort())
    page = context.new_page()
    page.goto(url + "?view=list#paper=" + saved["id"])
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    expect(page.locator("#list-count")).to_have_text("1")
    expect(page.locator("#paper-title")).to_contain_text("α")
    expect(page.locator("#paper-title .katex")).to_have_count(0)
    expect(page.locator("#modal-body .citation pre").first).to_contain_text(saved["title"])
    page.keyboard.press("Escape")
    expect(page.locator("#reading-summary")).to_contain_text("部分本机数据格式异常")
    expect(page.locator("#scope")).to_have_text(f"已载入 1/{EDITION_COUNT} 届")
    page.locator("#search-history").click()
    expect(page.locator("#search-dropdown")).to_contain_text("diffusion")
    expect(page.locator("#search-dropdown")).to_contain_text("agent*")
    context.close()

    # An unreadable record must survive ordinary edits to the valid list.
    context = browser.new_context()
    context.add_init_script(f"""localStorage.setItem('acp-reading-list-v1', {json.dumps(entries["acp-reading-list-v1"])});""")
    page = context.new_page()
    open_site(page, url)
    page.locator("#start-load").click()
    wait_rows(page)
    page.locator("#results [data-list]").first.click()
    page.locator("#results [data-list]").nth(1).click()
    assert page.evaluate("JSON.parse(localStorage.getItem('acp-reading-list-v1')).includes(null)")
    context.close()

    # A malformed JSON value must remain intact across repeated in-session edits.
    context = browser.new_context()
    context.add_init_script("localStorage.setItem('acp-reading-list-v1', '{broken');")
    page = context.new_page()
    open_site(page, url)
    page.locator("#start-load").click()
    wait_rows(page)
    page.locator("#results [data-list]").first.click()
    page.locator("#results [data-list]").nth(1).click()
    assert page.evaluate("localStorage.getItem('acp-reading-list-v1')") == "{broken"
    expect(page.locator("#list-count")).to_have_text("2")
    context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8765/")
    parser.add_argument("--browser", default="chrome", choices=("chrome", "firefox", "webkit"))
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()
    if args.full:
        validate_corpus()
    with sync_playwright() as playwright:
        if args.browser == "chrome":
            browser = playwright.chromium.launch(channel="chrome")
        else:
            browser = getattr(playwright, args.browser).launch()
        url = args.url.rstrip("/") + "/"
        workbench(browser, url, args.browser == "chrome")
        print("PASS workbench, keyboard, search, filters, URL, list, comparison and exports", flush=True)
        mobile(browser, url, args.browser == "firefox")
        print("PASS mobile staging, reader and appearance", flush=True)
        deep_link(browser, url)
        print("PASS deep link and local math rendering", flush=True)
        if args.full:
            failure_cases(browser, url)
            print("PASS recovery from manifest, network, gzip, parse, storage and clipboard failure", flush=True)
            full_load(browser, url)
            print("PASS pause, resume, complete corpus, deduplication and range reset", flush=True)
            export_and_tabs(browser, url)
            print(f"PASS complete {SHARD_COUNT:,}-paper exports and concurrent reading-list updates", flush=True)
            corrected_data_records(browser, url)
            print("PASS corrected SIGIR source record, exports and mathematical abstract", flush=True)
            boundary_records(browser, url)
            print("PASS long fields, missing data, duplicate records and unsafe-link handling", flush=True)
            storage_and_math_fallback(browser, url)
            print("PASS local data, recovery from damaged entries and text fallback", flush=True)
        print(args.browser, browser.version)
        browser.close()


if __name__ == "__main__":
    main()

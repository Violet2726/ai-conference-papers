"""Frontend Workbench real-data browser scenarios."""
import tempfile
from pathlib import Path

from .frontend_support import *

def workbench(browser, url, supports_clipboard):
    context = fixture_context(browser, viewport={"width": 1440, "height": 960}, reduced_motion="reduce")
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
    expect(page.locator("#scope-dialog")).to_be_hidden()
    expect(page.locator("#start-load")).to_be_focused()
    expect(page.locator("#start-description")).to_contain_text("diffusion")
    assert not shard_requests
    page.locator("#start-load").click()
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
    page.locator("#results-menu summary").click()
    page.locator("#f-per").select_option("50")
    page.locator("#results-menu summary").click()
    wait_rows(page, 50)
    page.locator("#pager-top").get_by_role("button", name="下一页").click()
    expect(page.locator("#result-count")).to_contain_text("51–100")
    page.go_back()
    expect(page.locator("#result-count")).to_contain_text("1–50")
    page.go_forward()
    expect(page.locator("#result-count")).to_contain_text("51–100")
    page.locator("#results-menu summary").click()
    page.locator("#f-per").select_option("20")
    page.locator("#results-menu summary").click()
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
    first_compared_title = page.locator(".compare-paper-title").first
    first_compared_title_text = first_compared_title.inner_text()
    first_compared_title.click()
    expect(page.locator("#modal")).to_be_visible()
    expect(page.locator("#compare-modal")).to_be_visible()
    expect(page.locator("#reader-context")).to_contain_text("/ 5 篇")
    page.locator("#modal-next").click()
    expect(page.locator("#paper-title")).not_to_have_text(first_compared_title_text)
    page.keyboard.press("Escape")
    expect(page.locator("#modal")).not_to_be_visible()
    expect(page.locator("#compare-modal")).to_be_visible()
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
    context = fixture_context(browser, viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=not is_firefox, color_scheme="dark")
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

def deep_link(browser, url):
    paper = ROWS[0]
    context = fixture_context(browser, )
    page = context.new_page()
    requests = []
    context.on("request", lambda request: requests.append(request.url) if ".json.gz" in request.url else None)
    page.goto(url + "#paper=" + paper[0])
    expect(page.locator("#reader-load-actions button")).to_have_text(f"仅加载 {ENTRY['venue']} {ENTRY['year']}")
    assert not requests
    page.locator("#reader-load-actions button").click()
    expect(page.locator("#abstract-title")).to_be_visible(timeout=15_000)
    expect(page.locator(".paper-id")).to_have_count(0)
    assert page.evaluate("""async () => {
      const names = ['KaTeX_Size1', 'KaTeX_Size2', 'KaTeX_Size3', 'KaTeX_Size4'];
      const fonts = await Promise.all(names.map(name => document.fonts.load('16px ' + name)));
      return fonts.every(font => font.length === 1);
    }""")
    assert len(requests) == 1
    assert paper[3] in page.locator(".citation pre").first.text_content()
    page.goto(url + "#paper=neural-mystery")
    expect(page.locator("#modal-body")).to_contain_text("无法定位这篇论文")
    expect(page.locator("#reader-load-actions button")).to_have_count(0)
    context.close()

def edition_provenance(browser, url):
    context = fixture_context(browser, viewport={"width": 1440, "height": 960})
    page = context.new_page()
    page.goto(url)
    page.wait_for_function("() => typeof window.manifest !== \"undefined\" && !window.manifestLoading")
    source_counts = page.evaluate("""() => {
      const counts = {}, unknown = [];
      let total = 0;
      for (const entry of manifest.files) for (const source of entry.sources || []) {
        const kind = classifyEditionSource(new URL(source));
        counts[kind] = (counts[kind] || 0) + 1;
        total++;
        if (kind === "其他来源") unknown.push(source);
      }
      return {counts, unknown, total};
    }""")
    assert source_counts["total"] == sum(len(entry.get("sources", [])) for entry in MANIFEST["files"])
    assert not source_counts["unknown"], source_counts["unknown"]
    page.locator(".rail-scope [data-open-scope]").click()
    expect(page.locator("#scope-dialog")).to_be_visible()
    page.locator("#scope-dialog .scope-details > summary").click()
    page.locator("#loaded-entries .venue-group").filter(has_text="CVPR").first.locator("> summary").click()
    cvpr = page.locator("#loaded-entries .edition-detail").filter(has_text="CVPR 2024").first
    cvpr.locator("> summary").click()
    cvpr_text = cvpr.locator(".edition-provenance").inner_text()
    assert "论文开放档案" in cvpr_text and "元数据补全" in cvpr_text and "会议录用日程" in cvpr_text, cvpr_text.encode("unicode_escape")
    page.locator("#loaded-entries .venue-group").filter(has_text="NeurIPS").first.locator("> summary").click()
    neurips = page.locator("#loaded-entries .edition-detail").filter(has_text="NeurIPS 2026").first
    neurips.locator("> summary").click()
    neurips_text = neurips.locator(".edition-provenance").inner_text()
    assert "会议录用日程" in neurips_text and "论文开放档案" not in neurips_text, neurips_text.encode("unicode_escape")
    page.locator("#loaded-entries .venue-group").filter(has_text="ACM MM").first.locator("> summary").click()
    acmmm = page.locator("#loaded-entries .edition-detail").filter(has_text="ACM MM 2026").first
    acmmm.locator("> summary").click()
    source_group = acmmm.locator(".source-group").filter(has_text="元数据补全").first
    source_group.locator("summary").click()
    labels = source_group.locator("a").all_text_contents()
    openalex = [label for label in labels if label.startswith("OpenAlex 元数据批次")]
    assert len(openalex) > 1 and len(set(openalex)) == len(openalex), labels
    assert all("批次" in label for label in openalex)
    source_group.scroll_into_view_if_needed()
    # The screenshot is a human review record, not a regression input: nothing
    # reads it back, so it goes to the system temp dir instead of the repo
    # tree, where every run used to leave an untracked PNG behind.
    screenshot_path = Path(tempfile.gettempdir()) / "acp-edition-provenance.png"
    page.screenshot(path=str(screenshot_path))
    context.close()
    print("PASS edition provenance categories (%d sources; no unknown groups) and metadata batches; screenshot at %s" % (source_counts["total"], screenshot_path))

def capture_review_screenshots(browser, url):
    directory = Path(tempfile.gettempdir()) / "acp-review-screenshots"
    directory.mkdir(parents=True, exist_ok=True)
    mobile = fixture_context(browser, viewport={"width":390,"height":844}, has_touch=True, is_mobile=True, color_scheme="light")
    page = mobile.new_page()
    page.goto(url + "?scope=iclr%2F2025")
    page.wait_for_function("() => manifest && !batch && loaded.has('iclr/2025')", timeout=30_000)
    submit(page, "diffusion")
    page.wait_for_function("() => successfulSearch?.filters.q === 'diffusion' && lastPage.total > 0", timeout=30_000)
    expect(page.locator("#results .card").first).to_be_visible()
    page.screenshot(path=str(directory / "mobile-search.png"))
    search_metrics = page.evaluate("""() => ({
      count:lastPage.total,
      firstTitleY:Math.round(document.querySelector('#results .paper-title').getBoundingClientRect().top),
      toolbarHeight:Math.round(document.querySelector('#result-toolbar').getBoundingClientRect().height),
      chipsHidden:document.querySelector('#active-chips').hidden,
      width:document.documentElement.scrollWidth
    })""")

    candidates = page.locator("#results .card").evaluate_all("""rows => rows.map(row => ({
      id:row.dataset.id, title:row.querySelector('.paper-title').innerText
    })).sort((a,b) => b.title.length-a.title.length).slice(0,2)""")
    for paper in candidates:
        page.locator("#results .card[data-id='" + paper["id"] + "'] [data-compare]").click()
    page.locator("#compare-open-btn").click()
    expect(page.locator("#compare-modal")).to_be_visible()
    abstract = page.locator(".compare-mobile-abstract").first
    abstract_id = abstract.get_attribute("data-paper-id")
    abstract.locator(".compare-mobile-abstract-toggle").click()
    page.locator("#show-identical").check()
    abstract = page.locator(".compare-mobile-abstract[data-paper-id='" + abstract_id + "'] .compare-mobile-abstract-toggle[aria-expanded='true']")
    expect(abstract).to_have_count(1)
    abstract.scroll_into_view_if_needed()
    page.screenshot(path=str(directory / "mobile-compare.png"))
    author_field = page.locator(".compare-mobile-field").filter(has_text="作者")
    if not author_field.count():
        page.locator("#show-identical").check()
        author_field = page.locator(".compare-mobile-field").filter(has_text="作者")
    author_field.scroll_into_view_if_needed()
    page.screenshot(path=str(directory / "mobile-compare-authors.png"))
    page.keyboard.press("Escape")
    page.locator("#results .card[data-id='" + candidates[0]["id"] + "'] [data-detail]").click()
    expect(page.locator(".full-abstract")).to_be_visible()
    page.screenshot(path=str(directory / "mobile-reader.png"))
    mobile.close()

    desktop = fixture_context(browser, viewport={"width":1440,"height":1000}, color_scheme="light")
    page = desktop.new_page()
    page.goto(url + "?view=browse")
    expect(page.locator("#matrix .matrix-table")).to_be_visible(timeout=20_000)
    page.screenshot(path=str(directory / "desktop-matrix.png"), full_page=True)
    page.goto(url + "?q=%22high-dimensional+spheres%22&scope=iclr%2F2023")
    page.wait_for_function("() => !batch && successfulSearch?.scopeKeys.includes('iclr/2023') && lastPage.total > 0", timeout=30_000)
    page.locator("#results .card[data-id='iclr-2023-r90KYcuB7JS'] [data-detail]").click()
    expect(page.locator(".full-abstract")).to_be_visible()
    page.screenshot(path=str(directory / "desktop-reader.png"))
    desktop.close()
    print(f"Review screenshots saved under {directory}", flush=True)
    print("Mobile ICLR 2025 diffusion viewport metrics:", search_metrics, flush=True)

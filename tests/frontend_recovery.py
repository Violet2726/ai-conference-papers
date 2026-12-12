"""Frontend Recovery real-data browser scenarios."""
from .frontend_support import *

def failure_cases(browser, url):
    context = fixture_context(browser, )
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

    context = fixture_context(browser, )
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
    page.locator(".citation summary").first.click()
    page.locator("[data-copy-cite=bib]").click()
    expect(page.locator("#copy-value")).to_have_value(page.locator(".citation pre").first.text_content())
    context.close()

def full_load(browser, url):
    context = fixture_context(browser, )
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
    context = fixture_context(browser, )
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
    context = fixture_context(browser, )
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
    context = fixture_context(browser, )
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

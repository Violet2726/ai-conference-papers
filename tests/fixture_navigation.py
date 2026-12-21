"""Fixture Navigation browser acceptance scenarios."""
from .fixture_support import *

def check_navigation_state(browser, url):
    context = fixture_context(browser, viewport={"width": 390, "height": 844})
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
    # A popup can reach DOMContentLoaded before app.js installs the fixture
    # bridge. Guard the bridge before reading its module-scoped state.
    control_tab.wait_for_function("() => window.__ACP_FIXTURE__ === true && typeof window.batch !== 'undefined' && !window.batch && window.lastPage?.q === 'retrieval augmented generation' && window.lastPage.total === 1")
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
    target.wait_for_function("""() => window.__ACP_FIXTURE__ === true &&
      typeof window.batch !== 'undefined' && !window.batch &&
      window.lastPage?.q === 'retrieval augmented generation' &&
      window.lastPage.total === 1""", timeout=60_000)
    assert target.evaluate("lastPage.papers.map(paper => paper.id)") == expected
    assert target.evaluate("sharedKeys.size === 1 && sharedKeys.has('acl/2024')")
    context.close()

def check_matrix_scope_and_mobile_pagination(browser, url):
    rows = ROWS + RECOVERY_ROWS
    context = fixture_context(browser, viewport={"width": 390, "height": 844}, has_touch=True)
    route_fixture(context, RECOVERY_MANIFEST, rows)
    page = context.new_page()
    page.goto(url + "?q=Recovery&author=M%C3%BCller&track=Main&sort=title&per=20&scope=neurips%2F2026")
    page.wait_for_function("() => typeof window.batch !== 'undefined' && !window.batch && window.successfulSearch?.filters.q === 'Recovery' && window.lastPage.total === 25")
    page.locator("#pager-bottom").get_by_role("button", name="下一页").click()
    page.wait_for_function("() => successfulSearch?.page === 2 && lastPage.page === 2")
    page.wait_for_function("() => document.activeElement.matches('#results .paper-title a')")
    first_id = page.locator("#results .paper-title a").first.get_attribute("data-detail")
    assert page.evaluate("document.activeElement.dataset.detail") == first_id
    page.wait_for_function("""() => {
      const rect = document.querySelector("#results .paper-title a")?.getBoundingClientRect();
      return rect && rect.bottom > 0 && rect.top < innerHeight;
    }""")
    assert page.locator("#results .paper-title a").first.evaluate("el => el.getBoundingClientRect().bottom > 0 && el.getBoundingClientRect().top < innerHeight")
    page.keyboard.press("Tab")
    tab_focus = page.evaluate("({tag:document.activeElement.tagName, text:document.activeElement.textContent, id:document.activeElement.id, paper:document.activeElement.closest('#results .card')?.dataset.id})")
    # One Tab stop per card: Tab leaves the first card's title for the
    # second card's title instead of the first card's action buttons.
    page_ids = page.locator("#results .card").evaluate_all("rows=>rows.map(row=>row.dataset.id)")
    assert tab_focus["paper"] == page_ids[1], tab_focus
    page.keyboard.press("Shift+Tab")
    shift_focus = page.evaluate("({tag:document.activeElement.tagName, text:document.activeElement.textContent, id:document.activeElement.id, paper:document.activeElement.closest('#results .card')?.dataset.id})")
    assert shift_focus["paper"] == page_ids[0] and shift_focus["tag"] not in {"BODY", "HTML"}, shift_focus

    page.locator(".workspace-nav [data-view='browse']").click()
    expect(page.locator("#browse-view")).to_be_visible()
    # Every edition fits the 390px screen: no horizontal scrolling to
    # reach the latest year, and the total column is the one that yields.
    matrix_fit = page.evaluate("""() => {
      const box = document.querySelector('#matrix');
      const years = [...box.querySelectorAll('thead th:not(.matrix-total)')];
      const total = box.querySelector('thead .matrix-total');
      return {
        scrolls: box.scrollWidth > box.clientWidth,
        lastYearVisible: years.at(-1).getBoundingClientRect().right <= box.getBoundingClientRect().right + 1,
        totalHidden: getComputedStyle(total).display === 'none',
      };
    }""")
    assert matrix_fit == {"scrolls": False, "lastYearVisible": True, "totalHidden": True}, matrix_fit
    # The loaded edition carries the visible check mark its aria-label
    # promises (the class the CSS keys on, not a look-alike token).
    loaded_cell = page.locator("#matrix [data-key='neurips/2026']")
    assert loaded_cell.evaluate("el => el.classList.contains('is-loaded')")
    assert loaded_cell.locator(".icon").evaluate("el => getComputedStyle(el).visibility") == "visible"
    page.locator("#matrix [data-key='icml/2025']").click()
    page.wait_for_function("() => !batch && sharedKeys?.size === 1 && sharedKeys.has('icml/2025') && lastPage.total === 1")
    matrix_state = page.evaluate("[state.q, state.author, state.venue, state.year, state.track, state.topic, state.presentation, state.unread, state.page, state.sort]")
    assert matrix_state == ["", "", "", "", [], [], [], False, 1, "relevance"], matrix_state
    assert page.evaluate("new URL(location.href).searchParams.get('scope')") == "icml/2025"
    page.go_back()
    page.wait_for_function("() => view === 'browse' && state.q === 'Recovery' && state.author === 'Müller' && state.track.length === 1 && state.track[0] === 'Main' && state.page === 2 && lastPage.total === 25")
    params = parse_qs(urlparse(page.url).query)
    assert params["q"] == ["Recovery"] and params["author"] == ["Müller"] and params["track"] == ["Main"]
    assert params["page"] == ["2"] and params["scope"] == ["neurips/2026"]
    context.close()
    print("PASS mobile next-page focus and matrix scope/history semantics")


def check_type_scale(browser, url):
    # The type ramp resolves to the shipped sizes: every font-size goes
    # through a :root token, and the fluid clamps land on their expected
    # computed values at desktop and small widths.
    context = fixture_context(browser, viewport={"width": 1320, "height": 800})
    route_fixture(context)
    page = context.new_page()
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(url)
    expect(page.locator(".welcome h1")).to_be_visible()

    def px(selector, prop="fontSize"):
        return page.evaluate(
            "([sel, prop]) => getComputedStyle(document.querySelector(sel))[prop]",
            [selector, prop])

    def root_token(name):
        return page.evaluate(
            "(name) => getComputedStyle(document.documentElement)"
            ".getPropertyValue(name).trim()", name)

    # Welcome view, before any load: the compact display scale caps at
    # 2.75rem (44px), section headings remain --md.
    assert px(".welcome h1") == "44px", px(".welcome h1")
    assert px(".discover h2") == "16px", px(".discover h2")
    assert px(".brand") == "16px", px(".brand")
    assert px("#top-search") == "16px", px("#top-search")
    def root_rem(name):
        # Computed custom properties resolve var(--text-scale) to 1 at the
        # default size, so the value reads calc(<shipped> * 1); compare the
        # shipped rem number, not the exact serialization (Firefox may
        # write 0.7rem where Chromium writes .7rem).
        return page.evaluate(
            "(name) => { const v = getComputedStyle(document.documentElement)"
            ".getPropertyValue(name).trim(); const m = /([\\d.]+)rem/.exec(v);"
            " return m ? parseFloat(m[1]) : null; }", name)

    def root_clamp_rems(name):
        return page.evaluate(
            "(name) => { const v = getComputedStyle(document.documentElement)"
            ".getPropertyValue(name).trim();"
            " return [...v.matchAll(/([\\d.]+)rem/g)].map((m) => parseFloat(m[1])); }", name)

    for token, value in {
        "--xxs": .7, "--xs": .8125, "--sm": .875,
        "--base": .9375, "--md": 1, "--reader-size": 1.0625,
        "--title": 1.1875,
    }.items():
        assert root_rem(token) == value, (token, root_rem(token))
    for token, (lo, hi) in {
        "--card-title": (1.08, 1.29), "--page-h1": (1.65, 2.45),
        "--reader-h1": (1.65, 2.65), "--display": (1.9, 2.75),
    }.items():
        rems = root_clamp_rems(token)
        assert rems[0] == lo and rems[-1] == hi, (token, rems)
    assert root_token("--code-size") == ".88em", root_token("--code-size")
    assert root_token("--text-scale") == "1", root_token("--text-scale")

    page.locator("#start-load").click()
    page.wait_for_function("() => lastPage.total === 6 && !batch")
    # Paper titles sit at the card-title clamp cap (1.65vw of 1320px =
    # 21.78px > the 1.29rem cap of 20.64px); meta text is --sm.
    # Numeric comparison, not string equality: Firefox serializes the
    # 1.29rem cap as 20.6333px (its app-unit rounding: 20.64px is 1238.4
    # app units), a 0.0067px difference no eye or layout can see. A bare
    # div with the same clamp computes to 20.6333px in Firefox with no
    # page CSS involved, so this is a browser quirk, not a product value.
    assert abs(float(px("#results .paper-title").removesuffix("px")) - 20.64) < 0.01, \
        px("#results .paper-title")
    assert px(".facet-head h2") == "16px", px(".facet-head h2")
    assert px("#results .paper-meta") == "14px", px("#results .paper-meta")
    # Inline code is .88em of the 15px body: 13.2px.
    assert page.evaluate("""() => {
          const probe = document.createElement("code");
          probe.textContent = "x";
          document.body.append(probe);
          const size = getComputedStyle(probe).fontSize;
          probe.remove();
          return size;
        }""") == "13.2px"
    # Reader: abstract is --reader-size (17px). At 1320px (80rem plus scrollbar room) the reader
    # docks in the workbench inspector, whose heading is --title
    # (19px) by design; the --reader-h1 clamp itself is asserted via
    # the root tokens above and governs the modal reader.
    page.locator("#results .card").first.locator("[data-detail]").click()
    expect(page.locator(".full-abstract")).to_be_visible()
    assert px(".full-abstract") == "17px", px(".full-abstract")
    assert px(".reader-heading h2") == "19px", px(".reader-heading h2")
    page.keyboard.press("Escape")
    assert not page_errors, page_errors
    context.close()

    # 360px (inside the 24rem breakpoint): the display token stays at its
    # 1.75rem floor (6.5vw of 360px is below 28px) and the nav count
    # drops to --xxs (11.2px).
    small = fixture_context(browser, viewport={"width": 360, "height": 800})
    route_fixture(small)
    small_page = small.new_page()
    small_page.on("pageerror", lambda error: page_errors.append(str(error)))
    small_page.goto(url)
    expect(small_page.locator(".welcome h1")).to_be_visible()
    assert small_page.evaluate(
        "() => getComputedStyle(document.querySelector('.welcome h1')).fontSize"
    ) == "28px"
    small_page.locator("#start-load").click()
    small_page.wait_for_function("() => lastPage.total === 6 && !batch")
    assert small_page.evaluate(
        "() => getComputedStyle(document.querySelector('#list-count')).fontSize"
    ) == "11.2px"
    assert not page_errors, page_errors
    small.close()

def check_text_size_preference(browser, url):
    # Global text size (Small/Default/Large/Extra-large): the body computes
    # to 13/15/16/18px and the card titles scale with it, while layout does
    # not (main gap stays 40px, --control-height stays 2.5rem). The choice
    # persists across reload; abstracts scale with it too (extra-large
    # text = 20.4px abstracts), with no separate abstract-size control.
    context = fixture_context(browser, viewport={"width": 1280, "height": 800})
    route_fixture(context)
    page = context.new_page()
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(url)
    page.locator("#start-load").click()
    page.wait_for_function("() => lastPage.total === 6 && !batch")

    def measure():
        return page.evaluate("""() => {
          const title = document.querySelector('#results .paper-title');
          const cs = getComputedStyle(document.documentElement);
          return {
            body: parseFloat(getComputedStyle(document.body).fontSize),
            title: title ? parseFloat(getComputedStyle(title).fontSize) : null,
            mainGap: getComputedStyle(document.querySelector('main')).gap,
            controlHeight: cs.getPropertyValue('--control-height').trim(),
            size: document.documentElement.dataset.textSize || 'default',
          };
        }""")

    def pick(value):
        page.locator("#settings-btn").click()
        expect(page.locator("#settings-dialog")).to_be_visible()
        page.locator(f'input[name="text-size"][value="{value}"]').check()
        if value == "default":
            page.wait_for_function("() => !document.documentElement.dataset.textSize")
        else:
            page.wait_for_function(f"() => document.documentElement.dataset.textSize === '{value}'")
        page.keyboard.press("Escape")
        page.wait_for_function("() => !document.querySelector('#settings-dialog').open")

    # Card titles sit at the card-title clamp cap (1.29rem): 20.64px at the
    # default size, scaled by 13/15, 16/15 and 18/15. Numeric comparison:
    # Firefox serializes the cap 0.0067px low (app-unit rounding).
    default = measure()
    assert default["body"] == 15 and abs(default["title"] - 20.64) < 0.05 \
        and default["mainGap"] == "40px" \
        and default["controlHeight"] == "2.5rem" \
        and default["size"] == "default", default
    for value, body, title in [
        ("small", 13, 20.64 * 13 / 15),
        ("large", 16, 20.64 * 16 / 15),
        ("xlarge", 18, 20.64 * 18 / 15),
    ]:
        pick(value)
        got = measure()
        assert got["body"] == body, (value, got)
        assert abs(got["title"] - title) < 0.05, (value, got)
        assert got["mainGap"] == "40px" and got["controlHeight"] == "2.5rem", got
        assert got["size"] == value, got
        assert page.evaluate("() => localStorage.getItem('acp-text-size-v1')") == value

    # Abstracts follow the one size preference: 1.0625rem x 1.2 = 20.4px
    # at extra-large, and settings offers no separate abstract-size control.
    page.locator("#settings-btn").click()
    expect(page.locator("#settings-dialog")).to_be_visible()
    assert page.locator('input[name="reader-size"]').count() == 0
    page.keyboard.press("Escape")
    page.wait_for_function("() => !document.querySelector('#settings-dialog').open")
    page.locator("#results .card").first.locator("[data-detail]").click()
    expect(page.locator(".full-abstract")).to_be_visible()
    assert page.evaluate(
        "() => getComputedStyle(document.querySelector('.full-abstract')).fontSize"
    ) == "20.4px"
    page.keyboard.press("Escape")
    # The reader close goes through history.back(): wait until the dialog
    # is closed and the #paper= hash is gone before reloading, or the
    # fresh page re-opens the reader from the deep link and the settings
    # button sits behind the modal.
    page.wait_for_function(
        "() => !document.querySelector('#modal').open && !location.hash.includes('paper=')")

    page.reload()
    page.wait_for_function("() => document.documentElement.dataset.textSize === 'xlarge'")
    assert measure()["body"] == 18
    assert page.evaluate("() => localStorage.getItem('acp-text-size-v1')") == "xlarge"

    pick("default")
    assert measure()["body"] == 15
    assert page.evaluate("() => localStorage.getItem('acp-text-size-v1')") == "default"
    assert not page_errors, page_errors
    context.close()

    # 390px at extra-large: no horizontal overflow with real results.
    small = fixture_context(browser, viewport={"width": 390, "height": 844})
    route_fixture(small)
    small_page = small.new_page()
    small_page.on("pageerror", lambda error: page_errors.append(str(error)))
    small_page.goto(url)
    small_page.locator("#start-load").click()
    small_page.wait_for_function("() => lastPage.total === 6 && !batch")
    small_page.locator("#settings-btn").click()
    expect(small_page.locator("#settings-dialog")).to_be_visible()
    small_page.locator('input[name="text-size"][value="xlarge"]').check()
    small_page.wait_for_function("() => document.documentElement.dataset.textSize === 'xlarge'")
    small_page.keyboard.press("Escape")
    small_page.wait_for_function("() => !document.querySelector('#settings-dialog').open")
    overflow = small_page.evaluate(
        "() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow <= 0, overflow
    assert not page_errors, page_errors
    small.close()

def check_cjk_typography(browser, url):
    # CJK typography: the font stack names the CJK sans per platform (so
    # Chinese never falls back to a serif or a Japanese variant), the
    # Chinese headings carry no negative tracking, and the display heading
    # keeps --leading-display (1.3) so wrapped lines at 320px stay
    # readable. Pixel-level face selection (page renders Noto Sans CJK SC,
    # not JP) is verified by the local real-data walkthrough, not here:
    # CI runners may not have the same CJK fonts installed.
    context = fixture_context(browser, viewport={"width": 1280, "height": 800})
    route_fixture(context)
    page = context.new_page()
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(url)
    expect(page.locator(".welcome h1")).to_be_visible()

    def style(selector, prop):
        return page.evaluate(
            "([sel, prop]) => getComputedStyle(document.querySelector(sel))[prop]",
            [selector, prop])

    assert "Noto Sans CJK SC" in style("body", "fontFamily"), style("body", "fontFamily")
    # Welcome heading: 44px display cap x 1.3 leading, no tracking.
    assert abs(float(style(".welcome h1", "fontSize").removesuffix("px")) - 44.0) < 0.01, \
        style(".welcome h1", "fontSize")
    assert abs(float(style(".welcome h1", "lineHeight").removesuffix("px")) - 57.2) < 0.01, \
        style(".welcome h1", "lineHeight")
    assert style(".welcome h1", "letterSpacing") == "normal", style(".welcome h1", "letterSpacing")
    # Page headings are Chinese ("会议浏览", "阅读清单"): no tracking.
    assert style("#browse-title", "letterSpacing") == "normal", style("#browse-title", "letterSpacing")
    assert style("#list-title", "letterSpacing") == "normal", style("#list-title", "letterSpacing")
    root = page.evaluate(
        "() => { const cs = getComputedStyle(document.documentElement);"
        " return { display: cs.getPropertyValue('--leading-display').trim(),"
        " body: cs.getPropertyValue('--leading-body').trim() }; }")
    assert root == {"display": "1.3", "body": "1.55"}, root
    # After loading, the welcome header leaves the visual flow entirely
    # (no compact intermediate state any more): the h1 is still in the DOM
    # with no tracking, but its box is the 1px clip, not a heading.
    page.locator("#start-load").click()
    page.wait_for_function("() => lastPage.total === 6 && !batch")
    assert style(".welcome h1", "letterSpacing") == "normal", style(".welcome h1", "letterSpacing")
    box_after = page.evaluate(
        "() => { const w = document.querySelector('#welcome');"
        " const r = w.getBoundingClientRect();"
        " return { h: r.height, pos: getComputedStyle(w).position }; }")
    assert box_after == {"h": 1, "pos": "absolute"}, box_after
    assert not page_errors, page_errors
    context.close()

    # 320px: the heading still fits on one line (it only wraps below
    # ~270px); the 28px mobile floor yields a 36.4px line box at 1.3 leading.
    small = fixture_context(browser, viewport={"width": 320, "height": 800})
    route_fixture(small)
    small_page = small.new_page()
    small_page.on("pageerror", lambda error: page_errors.append(str(error)))
    small_page.goto(url)
    expect(small_page.locator(".welcome h1")).to_be_visible()
    box = small_page.evaluate(
        "() => { const el = document.querySelector('.welcome h1');"
        " const cs = getComputedStyle(el);"
        " const r = document.createRange(); r.selectNodeContents(el);"
        " return { lines: r.getClientRects().length,"
        " height: el.getBoundingClientRect().height,"
        " lh: cs.lineHeight, ls: cs.letterSpacing }; }")
    assert box["lines"] == 1, box
    assert abs(box["height"] - 36.4) < 1, box
    assert abs(float(box["lh"].removesuffix("px")) - 36.4) < 0.01, box
    assert box["ls"] == "normal", box
    assert not page_errors, page_errors
    small.close()


def check_results_heading_hidden(browser, url):
    # Results lead with content: once a scope is loaded the welcome header
    # leaves the visual flow (first card moves up by the header's height),
    # while the h1 stays in the DOM for aria-labelledby and the focus
    # fallbacks. A fresh visit still shows the full first-visit heading.
    # Fixture rows carry a 2-line abstract, so card height is stable.
    for viewport, label, card_ceiling in [({"width": 1280, "height": 900}, "desktop", 260),
                                          ({"width": 390, "height": 844}, "mobile", 360)]:
        context = fixture_context(browser, viewport=viewport)
        route_fixture(context)
        page = context.new_page()
        page_errors = []
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.goto(url)
        expect(page.locator(".welcome h1")).to_be_visible()
        before = page.evaluate(
            "() => { const r = document.querySelector('#welcome').getBoundingClientRect();"
            " return r.height; }")
        assert before > 40, before
        page.locator("#start-load").click()
        page.wait_for_function("() => lastPage.total === 6 && !batch")
        after = page.evaluate(
            "() => { const w = document.querySelector('#welcome');"
            " const card = document.querySelector('#results .card');"
            " const h1 = document.querySelector('#search-title');"
            " return { welcomeH: w.getBoundingClientRect().height,"
            " pos: getComputedStyle(w).position,"
            " cardTop: card.getBoundingClientRect().top,"
            " h1Text: h1.textContent,"
            " labelledby: document.querySelector('#search-view').getAttribute('aria-labelledby'),"
            " workspaceHidden: document.querySelector('#query-workspace').hidden }; }")
        assert after["welcomeH"] == 1, after
        assert after["pos"] == "absolute", after
        assert after["h1Text"] == "检索 AI 顶会论文", after
        assert after["labelledby"] == "search-title", after
        assert after["workspaceHidden"] is False, after
        # First card starts near the top of main: with the header gone it
        # sits a full header-height higher than before (desktop ~247px,
        # mobile ~342px; ceilings leave ~15px slack either side).
        assert after["cardTop"] < card_ceiling, after
        # The #search-title focus fallback still lands (no visible jump:
        # the h1 is clipped, so focus must not throw or scroll the page).
        page.evaluate("() => document.querySelector('#search-title').focus({ preventScroll: true })")
        assert page.evaluate("document.activeElement.id") == "search-title"
        assert not page_errors, page_errors
        context.close()

def check_wide_content_alignment(browser, url):
    # On wide screens the content column fills the shell beside the rail:
    # its left edge aligns with the top-bar search box, instead of floating
    # centered at a narrower cap with dead gaps on both sides.
    context = fixture_context(browser, viewport={"width": 1920, "height": 1000})
    route_fixture(context)
    page = context.new_page()
    page.goto(url + "?scope=neurips%2F2026")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    geo = page.evaluate("""() => {
      const r = (s) => { const b = document.querySelector(s).getBoundingClientRect();
        return { x: b.x, width: b.width, right: b.right }; };
      return { search: r('.top-search-wrap'), section: r('#search-view'),
               card: r('#results .card'), footer: r('.footer'),
               rail: r('.rail'), inner: innerWidth };
    }""")
    assert abs(geo["section"]["x"] - geo["search"]["x"]) <= 2, geo
    assert geo["section"]["width"] > 1200, geo
    assert abs(geo["card"]["x"] - geo["section"]["x"]) <= 2, geo
    assert abs(geo["footer"]["x"] - geo["section"]["x"]) <= 2, geo
    assert geo["section"]["right"] <= geo["inner"], geo
    # Collapsing the rail moves the content column left; the search box
    # must move with it (brand drops to mark-only) instead of staying at
    # the brand name's width, and expanding restores both.
    page.click("#rail-toggle")
    page.wait_for_function("() => document.documentElement.classList.contains('rail-collapsed')")
    collapsed = page.evaluate("""() => {
      const r = (s) => { const b = document.querySelector(s).getBoundingClientRect();
        return { x: b.x, width: b.width, right: b.right }; };
      return { search: r('.top-search-wrap'), section: r('#search-view'),
               brandName: getComputedStyle(document.querySelector('.brand-name')).display,
               brandLabel: document.querySelector('.brand').getAttribute('aria-label') };
    }""")
    assert abs(collapsed["section"]["x"] - collapsed["search"]["x"]) <= 2, collapsed
    assert collapsed["section"]["x"] < geo["section"]["x"], collapsed
    assert collapsed["brandName"] == "none", collapsed
    assert collapsed["brandLabel"], collapsed
    page.click("#rail-toggle")
    page.wait_for_function("() => !document.documentElement.classList.contains('rail-collapsed')")
    restored = page.evaluate("""() => {
      const x = (s) => document.querySelector(s).getBoundingClientRect().x;
      return { search: x('.top-search-wrap'), section: x('#search-view'),
               brandName: getComputedStyle(document.querySelector('.brand-name')).display };
    }""")
    assert abs(restored["section"] - restored["search"]) <= 2, restored
    assert restored["brandName"] != "none", restored
    context.close()
    print("PASS wide content column aligns with search box and fills shell")


def check_start_paths_side_by_side(browser, url):
    # First visit on a wide screen: the scope panel and the topic entry are
    # two starting paths side by side, topic rows are labelled with the
    # English query they run, and loading a scope still spans the full content column.
    context = fixture_context(browser, viewport={"width": 1920, "height": 1000})
    route_fixture(context)
    page = context.new_page()
    page.goto(url)
    page.wait_for_function("() => document.querySelector('#start-load').disabled === false")
    geo = page.evaluate("""() => {
      const r = (s) => { const b = document.querySelector(s).getBoundingClientRect();
        return { x: b.x, y: b.y, width: b.width, right: b.right }; };
      const chip = document.querySelector("#topics [data-q='diffusion']");
      return { panel: r('#start-panel'), topics: r('#topics'), section: r('#search-view'),
               chip: r("#topics [data-q='diffusion']"),
               label: chip.textContent.trim(),
               overflow: document.documentElement.scrollWidth > innerWidth };
    }""")
    assert geo["topics"]["x"] > geo["panel"]["right"], geo
    assert abs(geo["topics"]["right"] - geo["section"]["right"]) <= 2, geo
    assert abs(geo["chip"]["width"] - geo["topics"]["width"]) <= 2, geo
    assert geo["label"] == "diffusion", geo
    assert not geo["overflow"], geo
    note = page.locator("#topic-scope-note")
    expect(note).to_be_visible()
    expect(note).to_contain_text("当前加载或选中的会议与年份")
    page.locator("#topics [data-q='diffusion']").click()
    page.wait_for_function("() => !batch && lastPage.q === 'diffusion'")
    loaded = page.evaluate("""() => {
      const r = (s) => { const b = document.querySelector(s).getBoundingClientRect();
        return { x: b.x, width: b.width }; };
      return { section: r('#search-view'), card: r('#query-workspace'),
               panelHidden: document.querySelector('#start-panel').hidden,
               topicsHidden: document.querySelector('#topics').hidden,
               query: lastPage.q, scope: [...sharedKeys] };
    }""")
    assert loaded["panelHidden"] and loaded["topicsHidden"], loaded
    assert abs(loaded["card"]["x"] - loaded["section"]["x"]) <= 2, loaded
    assert loaded["card"]["width"] > 1200, loaded
    assert loaded["query"] == "diffusion" and loaded["scope"] == ["neurips/2026"], loaded
    page.locator(".rail-scope [data-open-scope]").click()
    expect(page.locator("#scope-dialog")).to_be_visible()
    page.locator("#load-venue").select_option("ICML")
    page.locator("#load-year").select_option("2025")
    page.locator("#load-one-btn").click()
    page.wait_for_function(
        "() => !batch && loaded.has('icml/2025') && lastPage.q === 'diffusion'",
        timeout=60000,
    )
    expanded = page.evaluate("() => ({ query: lastPage.q, scope: [...sharedKeys] })")
    assert expanded["query"] == "diffusion", expanded
    assert set(expanded["scope"]) == {"neurips/2026", "icml/2025"}, expanded
    context.close()
    # Below the breakpoint the stacked order returns: topics under the panel.
    context = fixture_context(browser, viewport={"width": 1024, "height": 900})
    route_fixture(context)
    page = context.new_page()
    page.goto(url)
    page.wait_for_function("() => document.querySelector('#start-load').disabled === false")
    stacked = page.evaluate("""() => {
      const p = document.querySelector('#start-panel').getBoundingClientRect();
      const t = document.querySelector('#topics').getBoundingClientRect();
      return { panelBottom: p.bottom, topicsY: t.y, panelX: p.x, topicsX: t.x };
    }""")
    assert stacked["topicsY"] >= stacked["panelBottom"], stacked
    assert abs(stacked["topicsX"] - stacked["panelX"]) <= 2, stacked
    context.close()
    print("PASS first-visit start paths side by side on wide screens")

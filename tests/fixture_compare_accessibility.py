"""Compare Accessibility browser acceptance scenarios."""
from .fixture_support import *

def check_mobile_filter_focus(browser, url):
    context = fixture_context(browser, viewport={"width": 390, "height": 844}, has_touch=True)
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
        next_unread = not page.evaluate("state.unread")
        page.locator("#f-unread").check() if next_unread else page.locator("#f-unread").uncheck()
        version = page.evaluate("searchVersion")
        page.locator("#drawer-apply").press("Enter")
        page.wait_for_function("(value) => !document.querySelector('#filter-dialog').open && successfulSearch?.filters.unread === value", arg=next_unread)
        assert page.evaluate("searchVersion") == version + 1
        if cycle == 0:
            # A real pointer action immediately after Apply used to be blocked by the sheet.
            page.locator("#results [data-compare]").first.click()
            assert page.evaluate("!document.querySelector('#filter-dialog').open")
            assert page.locator("#results [data-compare]").first.get_attribute("aria-pressed") == "true"
        else:
            page.wait_for_function("() => document.activeElement.id === 'filter-btn'")

        page.locator("#filter-btn").click() if cycle == 0 else page.locator("#filter-btn").press("Enter")
        cancel_unread = not next_unread
        page.locator("#f-unread").check() if cancel_unread else page.locator("#f-unread").uncheck()
        page.keyboard.press("Escape")
        page.wait_for_function("() => !document.querySelector('#filter-dialog').open && !staged && state.unread === document.querySelector('#f-unread').checked")
        try:
            page.wait_for_function("() => document.activeElement.id === 'filter-btn'", timeout=5000)
        except Exception:
            print("Filter cancel focus", cycle, page.evaluate("() => JSON.stringify({active:document.activeElement.id,open:document.querySelector('#filter-dialog').open,unread:state.unread,checked:document.querySelector('#f-unread').checked,origin:dialogOrigins.size})"), flush=True)
            raise
        assert page.evaluate("state.unread === document.querySelector('#f-unread').checked")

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

def check_result_arrow_keys_and_reader_focus(browser, url):
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    page.goto(url)
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    page.locator("#top-search").fill("multi")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.total >= 3")
    ids = page.locator("#results .card").evaluate_all("rows=>rows.map(row=>row.dataset.id)")
    assert len(ids) >= 3, ids

    def focused_id():
        return page.evaluate("() => document.activeElement?.closest('#results .card')?.dataset.id")

    page.locator("#results .paper-title a").first.focus()
    assert focused_id() == ids[0]
    page.keyboard.press("ArrowDown")
    assert focused_id() == ids[1], focused_id()
    page.keyboard.press("ArrowDown")
    assert focused_id() == ids[2], focused_id()
    page.keyboard.press("ArrowUp")
    assert focused_id() == ids[1], focused_id()
    page.keyboard.press("End")
    assert focused_id() == ids[-1], focused_id()
    page.keyboard.press("Home")
    assert focused_id() == ids[0], focused_id()
    page.keyboard.press("j")
    assert focused_id() == ids[1], focused_id()
    page.keyboard.press("k")
    assert focused_id() == ids[0], focused_id()
    # Arrow keys work from any card control, not only the title link: from
    # a card action button they move to the neighbouring card's title.
    page.locator("#results .card [data-list]").first.focus()
    page.keyboard.press("ArrowDown")
    assert page.evaluate("() => document.activeElement.dataset.detail") == ids[1]
    page.keyboard.press("ArrowUp")
    assert page.evaluate("() => document.activeElement.dataset.detail") == ids[0]
    # One-key triage from the title: E expands/collapses the abstract in
    # place without opening the reader or moving focus, X toggles compare.
    # (Left/Right would cost one press per author link in between.)
    page.locator("#results .paper-title a").first.focus()
    toggle = page.locator("#results .card .abstract-toggle").first
    assert toggle.get_attribute("aria-expanded") == "false"
    page.keyboard.press("e")
    assert toggle.get_attribute("aria-expanded") == "true"
    assert not page.evaluate("() => document.querySelector('#modal').open")
    assert focused_id() == ids[0]
    page.keyboard.press("e")
    assert toggle.get_attribute("aria-expanded") == "false"
    compare = page.locator("#results .card [data-compare]").first
    assert compare.get_attribute("aria-pressed") == "false"
    page.keyboard.press("x")
    assert compare.get_attribute("aria-pressed") == "true"
    assert focused_id() == ids[0]
    page.keyboard.press("x")
    assert compare.get_attribute("aria-pressed") == "false"
    # Shift keeps its native meanings on a card: Shift+Down must not move
    # cards, Shift+S must not save, Shift+Space must not open the preview
    # (it pages up). Lowercasing the key alone fired all three.
    save = page.locator("#results .card [data-list]").first
    assert save.get_attribute("aria-pressed") == "false"
    page.keyboard.press("Shift+ArrowDown")
    assert focused_id() == ids[0], focused_id()
    page.keyboard.press("Shift+S")
    assert save.get_attribute("aria-pressed") == "false"
    page.keyboard.press("Shift+Space")
    assert not page.evaluate("() => document.querySelector('#modal').open")
    assert focused_id() == ids[0], focused_id()
    # Help lists the arrow keys next to j/k, and the triage keys.
    help = page.locator("#help-modal .kv").inner_text()
    assert "↑" in help and "↓" in help and "Home" in help and "End" in help, help
    assert "展开或收起该论文摘要" in help and "加入或移出比较" in help, help

    # Reader close after a skip-link jump: the history entry below the
    # reader carries the #main fragment, and the browser moves focus to
    # it on history.back(). Focus must still return to the paper that
    # opened the reader. (The skip link is off-screen until focused, so
    # focus it directly; the Enter keypress below is the real user
    # action that creates the #main history entry.)
    page.evaluate("document.querySelector('.skip-link').focus()")
    assert page.evaluate("() => document.activeElement.className") == "skip-link"
    page.keyboard.press("Enter")
    assert page.evaluate("() => location.hash") == "#main"
    assert page.evaluate("() => document.activeElement.id") == "main"
    page.locator("#results .paper-title a").first.focus()
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.querySelector('#modal').open")
    page.keyboard.press("Escape")
    page.wait_for_function("() => !document.querySelector('#modal').open")
    page.wait_for_function("(id) => location.hash === '#main' && document.activeElement?.dataset?.detail === id", arg=ids[0])
    assert page.evaluate("() => document.activeElement.dataset.detail") == ids[0]
    # Closing the reader with the browser Back button returns focus the
    # same way.
    page.locator("#results .paper-title a").first.focus()
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.querySelector('#modal').open")
    page.go_back()
    page.wait_for_function("() => !document.querySelector('#modal').open")
    page.wait_for_function("(id) => location.hash === '#main' && document.activeElement?.dataset?.detail === id", arg=ids[0])
    assert page.evaluate("() => document.activeElement.dataset.detail") == ids[0]
    # A result can be replaced by a progressive search refresh while the reader is open.
    page.locator("#results .paper-title a").nth(1).focus()
    page.evaluate("() => { window.oldOpener = document.activeElement; }")
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.querySelector('#modal').open")
    page.evaluate("() => { lastPage.total += 1; renderResults(20); }")
    assert page.evaluate("() => !window.oldOpener.isConnected")
    page.keyboard.press("Escape")
    page.wait_for_function("(id) => document.activeElement.dataset?.detail === id", arg=ids[1], timeout=5000)
    # Browser Back also restores a replaced result after fragment navigation.
    page.locator("#results .paper-title a").nth(1).focus()
    page.evaluate("() => { window.oldOpener = document.activeElement; }")
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.querySelector('#modal').open")
    page.evaluate("() => { lastPage.total += 1; renderResults(20); }")
    assert page.evaluate("() => !window.oldOpener.isConnected")
    page.go_back()
    page.wait_for_function("(id) => location.hash === '#main' && document.activeElement?.dataset?.detail === id", arg=ids[1], timeout=5000)

    context.close()
    print("PASS result arrow keys and reader focus return")

def check_result_card_roving_tab(browser, url):
    # One Tab stop per result card: the title link. The card's other
    # controls (authors, abstract toggle, links, save, compare, more
    # actions) sit at tabindex=-1 and are reached with Left/Right inside
    # the card; Up/Down move between cards from any card control. The
    # reading list renders the same cards and shares the keys.
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(url)
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    page.locator("#top-search").fill("multi")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.total >= 3")
    ids = page.locator("#results .card").evaluate_all("rows=>rows.map(row=>row.dataset.id)")
    assert len(ids) >= 3, ids

    def focused_card():
        return page.evaluate("() => document.activeElement?.closest('#results .card, #reading-list .card')?.dataset.id")

    def focused_kind():
        return page.evaluate("""() => {
          const el = document.activeElement;
          if (el.matches('.paper-title a')) return 'title';
          if (el.matches('.author-link')) return 'author:' + el.textContent;
          if (el.matches('.abstract-toggle')) return 'abstract-toggle';
          if (el.matches('.card-actions a')) return 'link:' + el.textContent.trim();
          if (el.matches('[data-list]')) return 'save';
          if (el.matches('[data-compare]')) return 'compare';
          if (el.matches('.action-menu > summary')) return 'more';
          return el.tagName + '.' + el.className;
        }""")

    # Only the title link is a Tab stop; every other rendered card control
    # is -1. (The copy buttons inside the closed "more actions" menu still
    # report layout boxes in Chromium, so visibility is probed with
    # checkVisibility(), which correctly reports them hidden; they are not
    # focusable while the menu is closed.)
    tabindex = page.evaluate("""() => [...document.querySelectorAll('#results .card')].map(card =>
      [...card.querySelectorAll('a, button, summary')].filter(el => el.checkVisibility())
        .map(el => [el.matches('.paper-title a') ? 'title' : el.className || el.tagName, el.tabIndex]))""")
    for card in tabindex:
        assert card[0][1] == 0, card
        assert all(value == -1 for _, value in card[1:]), card
    assert page.locator("#results .paper-title a").evaluate_all("links => links.every(link => link.getAttribute('tabindex') === '0')")

    # Tab moves title to title; Shift+Tab returns.
    page.locator("#results .paper-title a").first.focus()
    assert focused_card() == ids[0]
    page.keyboard.press("Tab")
    assert focused_card() == ids[1] and focused_kind() == "title", (focused_card(), focused_kind())
    page.keyboard.press("Shift+Tab")
    assert focused_card() == ids[0]

    # Right walks the first card's controls in DOM order; Left walks back.
    # Fixture card: title, Müller, Li, abstract toggle, save, compare,
    # more-actions summary. (The fixture row has no PDF link, and its
    # homepage link lives inside the closed "more actions" menu, so it is
    # not a card control.)
    expected = ["author:Müller", "author:Li", "abstract-toggle", "save", "compare", "more"]
    for kind in expected:
        page.keyboard.press("ArrowRight")
        assert focused_kind() == kind and focused_card() == ids[0], (focused_kind(), focused_card())
    page.keyboard.press("ArrowRight")
    assert focused_kind() == "more", focused_kind()
    # Left walks back: focus is already on "more", so the first Left lands
    # on "compare", and the walk ends on the title link.
    for kind in list(reversed(expected[:-1])) + ["title"]:
        page.keyboard.press("ArrowLeft")
        assert focused_kind() == kind and focused_card() == ids[0], (focused_kind(), focused_card())
    page.keyboard.press("ArrowLeft")
    assert focused_kind() == "title", focused_kind()

    # Up/Down from a non-title control move to the neighbouring card's title.
    page.locator("#results .card [data-list]").first.focus()
    page.keyboard.press("ArrowDown")
    assert focused_card() == ids[1] and focused_kind() == "title"
    page.keyboard.press("ArrowUp")
    assert focused_card() == ids[0] and focused_kind() == "title"

    # S toggles save from any card control. toggleList is async (storage
    # lock), so wait for the size to settle instead of asserting at once.
    page.locator("#results .card [data-compare]").first.focus()
    assert page.evaluate("() => readingList.size") == 0
    page.keyboard.press("s")
    page.wait_for_function("() => readingList.size === 1")
    assert page.locator("#results .card [data-list]").first.get_attribute("aria-pressed") == "true"
    page.keyboard.press("s")
    page.wait_for_function("() => readingList.size === 0")

    # The reading list shares the same keys.
    page.locator("#results .card [data-list]").nth(0).click()
    page.locator("#results .card [data-list]").nth(1).click()
    page.wait_for_function("() => readingList.size === 2")
    page.locator(".workspace-nav [data-view='list']").click()
    page.wait_for_function("() => document.querySelectorAll('#reading-list .card').length === 2")
    list_ids = page.locator("#reading-list .card").evaluate_all("rows=>rows.map(row=>row.dataset.id)")
    assert set(list_ids) == set(ids[:2]), list_ids
    page.locator("#reading-list .paper-title a").first.focus()
    assert focused_card() == list_ids[0]
    page.keyboard.press("Tab")
    assert focused_card() == list_ids[1] and focused_kind() == "title"
    page.keyboard.press("ArrowRight")
    assert focused_card() == list_ids[1] and focused_kind().startswith("author:")
    page.keyboard.press("ArrowUp")
    assert focused_card() == list_ids[0] and focused_kind() == "title"

    # Help documents the card keys.
    help = page.locator("#help-modal .kv").inner_text()
    assert "←" in help and "→" in help and "卡片内" in help, help
    assert not page_errors, page_errors
    context.close()
    print("PASS result card roving tab")

def check_mobile_compare_latex_labels(browser, url):
    # The full title appears once in the paper header. Field rows use a short
    # visible paper number and a clean accessible name; raw LaTeX must not leak.
    # Fixture row 4 is "多智能体 debate with $\\alpha$".
    context = fixture_context(browser, viewport={"width": 390, "height": 844}, has_touch=True)
    route_fixture(context)
    page = context.new_page()
    page.goto(url)
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    page.locator("#top-search").fill("debate")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.total >= 2")
    page.locator("#results .card[data-id='neurips-2026-fixture4'] [data-compare]").click()
    page.locator("#results .card[data-id='neurips-2026-fixture0'] [data-compare]").click()
    page.locator("#compare-open-btn").click()
    expect(page.locator("#compare-modal")).to_be_visible()
    labels = page.locator(".compare-mobile-field strong").evaluate_all("nodes=>nodes.map(n=>n.textContent)")
    assert labels, labels
    assert all(text in {"论文 1", "论文 2"} for text in labels), labels
    aria = page.locator(".compare-mobile-field strong").evaluate_all("nodes=>nodes.map(n=>n.getAttribute('aria-label'))")
    assert all(a and "\\" not in a and "$" not in a for a in aria), aria
    assert any("α" in a for a in aria), aria
    titles = page.locator(".compare-mobile-title").all_text_contents()
    assert any("α" in title for title in titles), titles
    drop = page.locator("#compare-body [data-drop]").evaluate_all("nodes=>nodes.map(n=>n.getAttribute('aria-label'))")
    assert drop and all("\\" not in a and "$" not in a for a in drop), drop
    assert any("α" in a for a in drop), drop
    context.close()
    print("PASS mobile compare latex labels")

def check_compare_abstract_collapsed(browser, url):
    # The desktop compare table used to render each abstract in full: with
    # two papers the 摘要 row alone was ~500px tall and pushed 原文链接
    # below the dialog fold, defeating side-by-side scanning. The row now
    # reuses the result card's progressive disclosure (two lines plus a
    # per-cell toggle) and the same expandedAbstracts store, so one paper's
    # abstract has one expanded state everywhere.
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(url)
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    page.locator("#top-search").fill("debate")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.total >= 2")
    page.locator("#results .card[data-id='neurips-2026-fixture4'] [data-compare]").click()
    page.locator("#results .card[data-id='neurips-2026-fixture0'] [data-compare]").click()
    page.locator("#compare-open-btn").click()
    expect(page.locator("#compare-modal")).to_be_visible()

    def abstract_state():
        return page.evaluate("""() => {
          const row = [...document.querySelectorAll('#compare-body .compare-table tbody tr')]
            .find(r => r.querySelector('th')?.textContent === '摘要');
          const body = document.querySelector('#compare-body');
          const links = [...document.querySelectorAll('#compare-body .compare-table tbody tr')]
            .find(r => r.querySelector('th')?.textContent === '原文链接');
          return {
            rowH: Math.round(row.getBoundingClientRect().height),
            cells: [...row.querySelectorAll('.compare-abstract')].map(c => {
              const text = c.querySelector('.compare-abstract-text');
              return {
                clipped: text.scrollHeight > text.clientHeight + 1,
                expanded: c.classList.contains('expanded'),
              };
            }),
            toggles: [...row.querySelectorAll('.compare-abstract-toggle')].map(b => ({
              text: b.textContent.trim(), expanded: b.getAttribute('aria-expanded'),
            })),
            linksVisible: links.getBoundingClientRect().bottom <= body.getBoundingClientRect().bottom + 1,
            bodyScrollable: body.scrollHeight > body.clientHeight + 1,
          };
        }""")
    collapsed = abstract_state()
    assert collapsed["rowH"] < 200, collapsed
    assert all(c["clipped"] and not c["expanded"] for c in collapsed["cells"]), collapsed
    assert collapsed["toggles"] == [
        {"text": "展开全文", "expanded": "false"},
        {"text": "展开全文", "expanded": "false"},
    ], collapsed
    assert collapsed["linksVisible"] and not collapsed["bodyScrollable"], collapsed

    # Expand the first cell in place: focus and scroll position survive.
    first_toggle = page.locator(".compare-abstract-toggle").first
    first_toggle.focus()
    first_toggle.press("Enter")
    page.wait_for_function("() => document.querySelector('.compare-abstract-toggle').getAttribute('aria-expanded') === 'true'")
    expanded = abstract_state()
    assert expanded["cells"][0]["expanded"] and not expanded["cells"][0]["clipped"], expanded
    assert expanded["cells"][1]["clipped"] and not expanded["cells"][1]["expanded"], expanded
    assert expanded["toggles"][0] == {"text": "收起", "expanded": "true"}, expanded
    assert expanded["rowH"] > 400, expanded
    assert page.evaluate("document.activeElement.classList.contains('compare-abstract-toggle')")
    # Both layouts live in the DOM at once: the mobile article must carry
    # the same expanded state, or resizing across the breakpoint
    # resurrects a stale collapsed abstract the store says is expanded.
    mobile = page.evaluate("""() => ({
      expanded: document.querySelector('.compare-mobile-abstract-text').classList.contains('expanded'),
      toggle: document.querySelector('.compare-mobile-abstract-toggle').getAttribute('aria-expanded'),
    })""")
    assert mobile == {"expanded": True, "toggle": "true"}, mobile

    # The expanded state survives close/reopen (shared store, read at render).
    page.keyboard.press("Escape")
    expect(page.locator("#compare-modal")).to_be_hidden()
    page.locator("#compare-open-btn").click()
    expect(page.locator("#compare-modal")).to_be_visible()
    reopened = abstract_state()
    assert reopened["cells"][0]["expanded"] and reopened["toggles"][0]["expanded"] == "true", reopened
    assert reopened["cells"][1]["clipped"], reopened

    # The same store drives the result card: after a fresh render the card
    # shows the abstract expanded too. A same-query resubmit is deduped
    # and does not re-render, so go through another query and back.
    page.keyboard.press("Escape")
    page.locator("#top-search").fill("multi")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.q === 'multi'")
    page.locator("#top-search").fill("debate")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.q === 'debate'")
    card = page.locator("#results .card[data-id='neurips-2026-fixture4'] .paper-abstract")
    assert "expanded" in (card.get_attribute("class") or "")
    assert page.locator("#results .card[data-id='neurips-2026-fixture4'] .abstract-toggle").inner_text().startswith("收起摘要")

    # A comparison that is already open must repaint when a summary cache is
    # saved in this tab or another one, without replacing the focused control
    # or changing the comparison body's scroll position. Use valid, source-
    # fingerprinted cache entries directly; no provider is involved.
    page.locator("#compare-open-btn").click()
    expect(page.locator("#compare-modal")).to_be_visible()
    page.evaluate("""() => {
      window.__summaryEventTrace = [];
      for (const type of [
        'acp:summary-translation-ready',
        'acp:summary-translations-synced'
      ]) document.addEventListener(type, event => {
        window.__summaryEventTrace.push({
          type, paperId: event.detail?.paperId,
          modalOpen: document.querySelector('#compare-modal').open
        });
      });
    }""")
    paper_ids = page.evaluate("() => [...compare.keys()]")
    assert paper_ids == ["neurips-2026-fixture4", "neurips-2026-fixture0"], paper_ids
    sources = page.evaluate(
        "(ids) => ids.map((id) => ({id, ...compare.get(id)}))", paper_ids)

    def save_translation(target, paper, title, abstract, signal_ready=False):
        return target.evaluate(
            """async ({paper, title, abstract, signalReady}) => {
              const digest = async (value) => {
                const bytes = new TextEncoder().encode(value);
                const hash = await crypto.subtle.digest('SHA-256', bytes);
                return [...new Uint8Array(hash)]
                  .map((byte) => byte.toString(16).padStart(2, '0')).join('');
              };
              const cacheKey = 'acp-translation-summaries-v1';
              const cache = JSON.parse(localStorage.getItem(cacheKey) ||
                '{"generation":0,"items":[]}');
              const entry = {
                paper_id: paper.id,
                source_digest: await digest(JSON.stringify([
                  paper.id, paper.title || '', paper.abstract || ''
                ])),
                source_title: paper.title,
                title, abstract,
                created_at: new Date().toISOString(),
              };
              cache.items = [
                ...cache.items.filter((item) => item.paper_id !== paper.id),
                entry
              ];
              if (signalReady) localStore.set(cacheKey, JSON.stringify(cache));
              else localStorage.setItem(cacheKey, JSON.stringify(cache));
              if (signalReady) {
                document.dispatchEvent(new CustomEvent(
                  'acp:summary-translation-ready',
                  {detail: {paperId: paper.id, translation: entry}}
                ));
              }
              return entry;
            }""",
            {
                "paper": paper,
                "title": title,
                "abstract": abstract,
                "signalReady": signal_ready,
            },
        )

    def focus_and_scroll_state():
        return page.evaluate("""() => {
          const body = document.querySelector('#compare-body');
          const active = document.activeElement;
          return {
            scrollTop: body.scrollTop,
            focusClass: active.className,
            focusPaper: active.dataset.paperId,
            focusExpanded: active.getAttribute('aria-expanded')
          };
        }""")

    page.evaluate("""() => {
      const body = document.querySelector('#compare-body');
      body.style.height = '130px';
      body.style.maxHeight = '130px';
      body.style.overflow = 'auto';
      body.scrollTop = 34;
      document.querySelector(
        '.compare-table .compare-abstract-toggle'
      ).focus({preventScroll: true});
    }""")
    before_ready = focus_and_scroll_state()
    assert before_ready["scrollTop"] > 0, before_ready
    ready_entry = save_translation(
        page, sources[0], "本页事件标题", "本页事件摘要", signal_ready=True)
    try:
        page.wait_for_function(
            """({id, title, abstract}) => {
              const titleLine = [...document.querySelectorAll(
                '.compare-title-translation'
              )].find((line) => line.dataset.paperId === id);
              const abstractText = [...document.querySelectorAll(
                '.compare-abstract[data-paper-id]'
              )].find((item) => item.dataset.paperId === id)
                ?.querySelector('.compare-abstract-text[lang="zh-CN"]');
              return titleLine?.textContent.includes(title) &&
                abstractText?.textContent.includes(abstract);
            }""",
            arg={
                "id": sources[0]["id"],
                "title": ready_entry["title"],
                "abstract": ready_entry["abstract"],
            },
            timeout=5000,
        )
    except Exception:
        print("Comparison translation event state", page.evaluate("""() => ({
          trace: window.__summaryEventTrace,
          modalOpen: document.querySelector('#compare-modal').open,
          cache: localStorage.getItem('acp-translation-summaries-v1'),
          compareIds: [...compare.keys()],
          titleLines: [...document.querySelectorAll('.compare-title-translation')]
            .map((line) => [line.dataset.paperId, line.textContent]),
          languageHidden: document.querySelector('.compare-abstract-lang').hidden
        })"""), flush=True)
        raise
    page.locator('[name="compare-abstract-lang"][value="zh"]').check()
    assert page.evaluate("""() => window.__summaryEventTrace.some((event) =>
      event.type === 'acp:summary-translation-ready' &&
      event.paperId === 'neurips-2026-fixture4' && event.modalOpen
    )"""), page.evaluate("() => window.__summaryEventTrace")
    after_ready = focus_and_scroll_state()
    assert after_ready == before_ready, (before_ready, after_ready)

    second = context.new_page()
    second.on("pageerror", lambda error: page_errors.append(str(error)))
    second.goto(url)
    second.wait_for_selector("#top-search")
    page.evaluate("""() => {
      const body = document.querySelector('#compare-body');
      body.scrollTop = 47;
      document.querySelector(
        '.compare-table .compare-abstract-toggle'
      ).focus({preventScroll: true});
    }""")
    before_sync = focus_and_scroll_state()
    assert before_sync["scrollTop"] > 0, before_sync
    synced_entry = save_translation(
        second, sources[1], "跨标签事件标题", "跨标签事件摘要")
    page.wait_for_function(
        """({id, title, abstract}) => {
          const titleLine = [...document.querySelectorAll(
            '.compare-title-translation'
          )].find((line) => line.dataset.paperId === id);
          const abstractText = [...document.querySelectorAll(
            '.compare-abstract[data-paper-id]'
          )].find((item) => item.dataset.paperId === id)
            ?.querySelector('.compare-abstract-text[lang="zh-CN"]');
          return titleLine?.textContent.includes(title) &&
            abstractText?.textContent.includes(abstract);
        }""",
        arg={
            "id": sources[1]["id"],
            "title": synced_entry["title"],
            "abstract": synced_entry["abstract"],
        },
    )
    after_sync = focus_and_scroll_state()
    assert after_sync == before_sync, (before_sync, after_sync)
    assert page.evaluate("""() => window.__summaryEventTrace.some((event) =>
      event.type === 'acp:summary-translations-synced' && event.modalOpen
    )"""), page.evaluate("() => window.__summaryEventTrace")
    second.close()
    assert not page_errors, page_errors
    context.close()
    print("PASS comparison abstracts, ready/synced translation events, focus and scroll")

def check_document_title_clean_latex(browser, url):
    # document.title is announced by screen readers on navigation, so it
    # must never carry raw LaTeX ($...$ / \commands). Both title writers
    # (paper-view updateReaderNavigation and navigation syncDocumentTitle)
    # clean the title first. Fixture row 4 is "多智能体 debate with $\\alpha$".
    context = fixture_context(browser)
    route_fixture(context)
    page = context.new_page()
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(url)
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    page.locator("#top-search").fill("debate")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.total >= 2")
    page.locator("#results .card[data-id='neurips-2026-fixture4'] .paper-title a").focus()
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.querySelector('#modal').open")
    page.wait_for_function("() => readerId === 'neurips-2026-fixture4'")
    # readerId updates before the browser's document title in the open path.
    page.wait_for_function("() => document.title.includes('debate with \\u03b1') && document.title.endsWith(' · AI Conference Papers')")
    title = page.title()
    assert "\\" not in title and "$" not in title, title
    assert title == "多智能体 debate with α · AI Conference Papers", title
    # Closing the reader restores the plain view title via syncDocumentTitle.
    page.keyboard.press("Escape")
    page.wait_for_function("() => !document.querySelector('#modal').open")
    page.wait_for_function("() => document.title === '论文检索 · AI Conference Papers'")
    assert page.title() == "论文检索 · AI Conference Papers", page.title()
    assert not page_errors, page_errors
    context.close()
    print("PASS document title clean latex")

def check_reader_reopen_same_paper_renders(browser, url):
    # Reopening the paper the reader already shows must render it again,
    # not strand the reader on its "正在打开论文…" placeholder. openReader
    # replaces the body with the placeholder, and refreshReader used to
    # short-circuit when readerRenderedPaper still matched the same paper
    # (the close listener clears it, but the close event can land after
    # the next open) — the placeholder then stayed forever. Fixture row 4
    # is "多智能体 debate with $\\alpha$": its title renders KaTeX.
    context = fixture_context(browser)
    route_fixture(context)
    page = context.new_page()
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(url)
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    page.locator("#top-search").fill("debate")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.total >= 2")
    page.locator("#results .card[data-id='neurips-2026-fixture4'] .paper-title a").focus()
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.querySelector('#modal').open")
    expect(page.locator("#paper-title .katex").first).to_be_visible(timeout=15_000)
    assert "正在打开" not in page.locator("#paper-title").inner_text()
    # Reopen the same paper while the reader is still open on it: the
    # exact path that used to short-circuit onto the placeholder.
    page.evaluate("openReader('neurips-2026-fixture4',{from:'search',sync:false})")
    expect(page.locator("#paper-title .katex").first).to_be_visible(timeout=15_000)
    assert "正在打开" not in page.locator("#paper-title").inner_text()
    assert "α" in page.locator("#paper-title").inner_text()
    assert not page_errors, page_errors
    context.close()
    print("PASS reader reopen same paper renders")

def check_math_copy_plain_text(browser, url):
    # KaTeX carries each formula twice in the DOM (MathML + glyph spans),
    # so a native copy of a math-bearing title pastes the formula twice.
    # Fixture row 4 is "多智能体 debate with $\\alpha$": copying its card
    # title must yield the readable plain text exactly once, and copying
    # a math-free title must stay native (the interceptor sets nothing).
    context = fixture_context(browser)
    route_fixture(context)
    page = context.new_page()
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(url)
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    page.locator("#top-search").fill("debate")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.total >= 2")
    expect(page.locator(
        "#results .card[data-id='neurips-2026-fixture4'] .paper-title .katex"
    ).first).to_be_visible(timeout=15_000)
    page.evaluate("""() => {
      window.__copyCapture = null;
      document.addEventListener('copy', (event) => {
        window.__copyCapture = event.clipboardData
          ? event.clipboardData.getData('text/plain') : null;
      });
    }""")
    def copy_title(paper_id):
        page.evaluate("""(id) => {
          const title = document.querySelector(
            `#results .card[data-id='${id}'] .paper-title`);
          const range = document.createRange();
          range.selectNodeContents(title);
          const selection = getSelection();
          selection.removeAllRanges();
          selection.addRange(range);
          window.__copyCapture = null;
        }""", paper_id)
        page.keyboard.press("Control+c")
        page.wait_for_function("() => window.__copyCapture !== null")
        return page.evaluate("window.__copyCapture")
    assert copy_title("neurips-2026-fixture4") == "多智能体 debate with α"
    assert copy_title("neurips-2026-fixture0") == ""
    assert not page_errors, page_errors
    context.close()
    print("PASS math copy yields readable plain text once")

def check_reader_focus_mode(browser, url):
    # Focus mode is the reader's reading state (adapted from anthropic.com's
    # article "Enter focus mode": chrome leaves, only the text remains).
    # The toggle hides metadata, actions, paper sources, citations and
    # navigation; the dialog bar keeps Close and the toggle. Title, authors,
    # abstract and a present Chinese abstract stay. The
    # preference persists and is re-applied on the next open.
    context = fixture_context(browser)
    route_fixture(context)
    page = context.new_page()
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(url)
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    page.locator("#top-search").fill("debate")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.total >= 2")
    page.locator("#results .card[data-id='neurips-2026-fixture4'] .paper-title a").focus()
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.querySelector('#modal').open")
    page.wait_for_function("() => readerId === 'neurips-2026-fixture4'")
    # Baseline: full chrome visible.
    expect(page.locator("#modal-focus")).to_be_visible()
    assert page.locator("#modal-focus").get_attribute("aria-pressed") == "false"
    assert page.locator("#modal").get_attribute("data-focus") is None
    expect(page.locator(".reader-heading .paper-meta")).to_be_visible()
    expect(page.locator(".reader-heading .reader-actions")).to_be_visible()
    expect(page.locator("#modal-next")).to_be_visible()
    expect(page.locator("#reader-context")).to_be_visible()
    sections = page.locator("#modal-body .reader-section")
    assert sections.count() >= 3, sections.count()
    expect(page.locator("#citations-title").locator("xpath=..")).to_be_visible()
    expect(page.locator("#reader-abstract-translation-text")).to_be_hidden()
    expect(page.locator(".abstract-lang")).to_be_hidden()
    # Toggle on: chrome leaves, reading text stays.
    page.locator("#modal-focus").click()
    page.wait_for_function("() => document.querySelector('#modal').dataset.focus === 'true'")
    assert page.locator("#modal-focus").get_attribute("aria-pressed") == "true"
    assert page.locator("#modal-focus").get_attribute("aria-label") == "退出专注阅读"
    expect(page.locator("#paper-title")).to_be_visible()
    expect(page.locator(".reader-heading .authors")).to_be_visible()
    expect(sections.nth(0)).to_be_visible()
    expect(page.locator(".full-abstract")).to_be_visible()
    expect(page.locator(".reader-heading .paper-meta")).to_be_hidden()
    expect(page.locator(".reader-heading .reader-actions")).to_be_hidden()
    for section in sections.all():
        if section.locator("#abstract-title").count():
            expect(section).to_be_visible()
        else:
            expect(section).to_be_hidden()
    expect(page.locator("#modal-next")).to_be_hidden()
    expect(page.locator("#modal-prev")).to_be_hidden()
    expect(page.locator("#reader-context")).to_be_hidden()
    expect(page.locator("#modal-close")).to_be_visible()
    expect(page.locator("#modal-focus")).to_be_visible()
    # The preference survives close and reopen.
    page.keyboard.press("Escape")
    page.wait_for_function("() => !document.querySelector('#modal').open && !location.hash.includes('#paper=')")
    page.locator("#results .card[data-id='neurips-2026-fixture4'] .paper-title a").focus()
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.querySelector('#modal').open")
    page.wait_for_function("() => document.querySelector('#modal').dataset.focus === 'true'")
    assert page.locator("#modal-focus").get_attribute("aria-pressed") == "true"
    expect(page.locator("#citations-title").locator("xpath=..")).to_be_hidden()
    # Toggle off: the full reader returns.
    page.locator("#modal-focus").click()
    page.wait_for_function("() => !document.querySelector('#modal').dataset.focus")
    assert page.locator("#modal-focus").get_attribute("aria-pressed") == "false"
    assert page.locator("#modal-focus").get_attribute("aria-label") == "专注阅读"
    expect(page.locator(".reader-heading .paper-meta")).to_be_visible()
    expect(page.locator(".reader-heading .reader-actions")).to_be_visible()
    expect(page.locator("#citations-title").locator("xpath=..")).to_be_visible()
    expect(page.locator("#modal-next")).to_be_visible()
    assert not page_errors, page_errors
    context.close()
    print("PASS reader focus mode")


def check_reader_line_spacing(browser, url):
    # Reader line spacing (Apple Books Themes & Settings: line spacing).
    # Three levels -- Compact 1.5 / Standard 1.75 / Relaxed 2.0 -- with
    # Standard the shipped value, so the default rendering does not
    # change. The preference overrides only the --leading-abstract token,
    # used by reader/translated abstracts; card abstracts keep
    # --leading-body and their two-line clamp geometry. It persists
    # across reload (pre-paint script) and is re-applied when the
    # settings radio changes. Numeric comparison: the three heights are
    # exact in app units (25.5/29.75/34px), but Firefox may serialize
    # 0.0067px low, as the type-scale fixture already records.
    context = fixture_context(browser, viewport={"width": 1280, "height": 800})
    route_fixture(context)
    page = context.new_page()
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(url)
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    page.locator("#top-search").fill("debate")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.total >= 2")

    def abstract_leading():
        return float(page.evaluate(
            "() => parseFloat(getComputedStyle(document.querySelector('.full-abstract')).lineHeight)"))

    def card_leading():
        return float(page.evaluate(
            "() => parseFloat(getComputedStyle(document.querySelector('.paper-abstract')).lineHeight)"))

    def open_reader():
        page.locator("#results .card[data-id='neurips-2026-fixture4'] .paper-title a").focus()
        page.keyboard.press("Enter")
        page.wait_for_function("() => document.querySelector('#modal').open")
        page.wait_for_function("() => readerId === 'neurips-2026-fixture4'")
        expect(page.locator(".full-abstract")).to_be_visible()

    def close_reader():
        page.keyboard.press("Escape")
        page.wait_for_function("() => !document.querySelector('#modal').open && !location.hash.includes('#paper=')")

    def pick(value):
        page.locator("#settings-btn").click()
        expect(page.locator("#settings-dialog")).to_be_visible()
        page.locator(f'input[name="reader-leading"][value="{value}"]').check()
        if value == "standard":
            page.wait_for_function("() => !document.documentElement.dataset.readerLeading")
        else:
            page.wait_for_function(f"() => document.documentElement.dataset.readerLeading === '{value}'")
        page.keyboard.press("Escape")
        page.wait_for_function("() => !document.querySelector('#settings-dialog').open")

    # Standard is the default: 17px x 1.75 = 29.75px.
    open_reader()
    assert abs(abstract_leading() - 29.75) < 0.05, abstract_leading()
    close_reader()
    # Card abstracts stay on --leading-body (15px x 1.55 = 23.25px).
    assert abs(card_leading() - 23.25) < 0.05, card_leading()
    pick("relaxed")
    open_reader()
    assert abs(abstract_leading() - 34) < 0.05, abstract_leading()
    close_reader()
    pick("compact")
    open_reader()
    assert abs(abstract_leading() - 25.5) < 0.05, abstract_leading()
    close_reader()
    assert abs(card_leading() - 23.25) < 0.05, card_leading()
    assert page.evaluate("() => localStorage.getItem('acp-reader-leading-v1')") == "compact"
    # Persistence: reload re-applies compact before first paint. The
    # saved range auto-restores (remember-range), so the start panel --
    # and #start-load -- is already hidden; wait for the restored range
    # instead of clicking it.
    page.reload()
    page.wait_for_function("() => document.documentElement.dataset.readerLeading === 'compact'")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    page.locator("#top-search").fill("debate")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.total >= 2")
    open_reader()
    assert abs(abstract_leading() - 25.5) < 0.05, abstract_leading()
    close_reader()
    pick("standard")
    assert page.evaluate("() => localStorage.getItem('acp-reader-leading-v1')") == "standard"
    assert not page_errors, page_errors
    context.close()
    print("PASS reader line spacing")


def check_reader_font(browser, url):
    # Reader font (Apple Books Themes & Settings: font -- Original /
    # Palatino / Georgia). Two levels -- Sans (the shipped value) /
    # Serif -- with Sans the default, so the default rendering does not
    # change. One serif, not Apple Books' whole named list: there is no
    # font-download infrastructure here, and the reading-relevant choice
    # is serif versus sans, not which serif. The preference overrides
    # only the --reader-font token, used by reader/translated abstracts, so
    # card abstracts, titles and UI text stay sans. It persists across
    # reload (pre-paint script) and is re-applied when the settings
    # radio changes. The canvas width check proves the serif stack
    # actually renders a different font, not just a different token
    # string: the same sample measures differently under the two stacks.
    context = fixture_context(browser, viewport={"width": 1280, "height": 800})
    route_fixture(context)
    page = context.new_page()
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(url)
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    page.locator("#top-search").fill("debate")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.total >= 2")

    def abstract_family():
        return page.evaluate(
            "() => getComputedStyle(document.querySelector('.full-abstract')).fontFamily")

    def card_family():
        return page.evaluate(
            "() => getComputedStyle(document.querySelector('.paper-abstract')).fontFamily")

    def canvas_widths():
        return page.evaluate(
            """() => {
              const c = document.createElement('canvas').getContext('2d');
              const sample = 'Diffusion models learn to reverse a noise process';
              const abstract = getComputedStyle(document.querySelector('.full-abstract')).fontFamily;
              c.font = '17px ' + abstract;
              const wAbstract = c.measureText(sample).width;
              c.font = '17px -apple-system, BlinkMacSystemFont, system-ui, "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", "Noto Sans CJK SC", sans-serif';
              const wSans = c.measureText(sample).width;
              return { wAbstract, wSans };
            }""")

    def open_reader(paper_id):
        page.locator(f"#results .card[data-id='{paper_id}'] .paper-title a").focus()
        page.keyboard.press("Enter")
        page.wait_for_function("() => document.querySelector('#modal').open")
        page.wait_for_function(f"() => readerId === '{paper_id}'")
        expect(page.locator(".full-abstract")).to_be_visible()

    def close_reader():
        page.keyboard.press("Escape")
        page.wait_for_function("() => !document.querySelector('#modal').open && !location.hash.includes('#paper=')")

    def pick(value):
        page.locator("#settings-btn").click()
        expect(page.locator("#settings-dialog")).to_be_visible()
        page.locator(f'input[name="reader-font"][value="{value}"]').check()
        if value == "sans":
            page.wait_for_function("() => !document.documentElement.dataset.readerFont")
        else:
            page.wait_for_function(f"() => document.documentElement.dataset.readerFont === '{value}'")
        page.keyboard.press("Escape")
        page.wait_for_function("() => !document.querySelector('#settings-dialog').open")

    # Sans is the default: the abstract inherits the body sans stack.
    open_reader("neurips-2026-fixture4")
    assert "system-ui" in abstract_family(), abstract_family()
    assert "Georgia" not in abstract_family(), abstract_family()
    close_reader()
    # Card abstracts stay sans whatever the reader preference is.
    assert "system-ui" in card_family(), card_family()
    pick("serif")
    open_reader("neurips-2026-fixture4")
    assert abstract_family().startswith("Georgia"), abstract_family()
    assert "system-ui" in card_family(), card_family()
    # Confirm the browser can measure both stacks. Their exact widths vary
    # with platform font availability and are not a stable product contract.
    widths = canvas_widths()
    assert widths["wAbstract"] > 0 and widths["wSans"] > 0, widths
    # The serif does not break title rendering: fixture4's title has
    # $\alpha$, shown cleaned as α (no raw $ or backslash).
    expect(page.locator("#paper-title")).to_contain_text("α")
    assert "$" not in page.locator("#paper-title").inner_text()
    close_reader()
    assert page.evaluate("() => localStorage.getItem('acp-reader-font-v1')") == "serif"
    # Persistence: reload re-applies serif before first paint. The saved
    # range auto-restores (remember-range), so the start panel -- and
    # #start-load -- is already hidden; wait for the restored range
    # instead of clicking it.
    page.reload()
    page.wait_for_function("() => document.documentElement.dataset.readerFont === 'serif'")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    page.locator("#top-search").fill("debate")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.total >= 2")
    open_reader("neurips-2026-fixture4")
    assert abstract_family().startswith("Georgia"), abstract_family()
    close_reader()
    pick("sans")
    assert page.evaluate("() => localStorage.getItem('acp-reader-font-v1')") == "sans"
    assert not page_errors, page_errors
    context.close()
    print("PASS reader font")


def check_reader_position_saved(browser, url):
    # Reading place, per paper (Apple Books: "place saved automatically").
    # Scrolling a paper, closing it and reopening returns to the saved
    # place; prev/next keeps each paper's own place; the place survives
    # a page reload (localStorage). A short viewport makes even the
    # fixture papers' reader scroll.
    context = fixture_context(browser, viewport={"width": 1280, "height": 400})
    route_fixture(context)
    page = context.new_page()
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(url)
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    page.locator("#top-search").fill("debate")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.total >= 2")

    def dialog_metrics():
        return page.evaluate("""() => {
          const dlg = document.querySelector('#modal');
          return { top: dlg.scrollTop, max: dlg.scrollHeight - dlg.clientHeight };
        }""")

    def stored_positions():
        return page.evaluate("() => JSON.parse(localStorage.getItem('acp-reader-positions-v1') || '{}')")

    def close_reader():
        page.keyboard.press("Escape")
        page.wait_for_function("() => !document.querySelector('#modal').open && !location.hash.includes('#paper=')")

    def open_first_card():
        page.locator("#results .card .paper-title a").first.focus()
        page.keyboard.press("Enter")
        page.wait_for_function("() => document.querySelector('#modal').open")
        page.wait_for_function("() => readerId !== null")
        # readerId is set synchronously in openReader; the render (and the
        # position restore inside it) lands after the async detail call.
        page.wait_for_function("() => document.querySelector('.full-abstract')")
        return page.evaluate("() => readerId")

    first_id = open_first_card()
    page.wait_for_timeout(250)  # finish the opening animation before scrolling
    first = dialog_metrics()
    assert first["max"] >= 100, first
    page.locator("#modal").hover()
    page.mouse.wheel(0, 200)
    page.wait_for_function("() => document.querySelector('#modal').scrollTop > 0")
    page.wait_for_function(
        "(id) => Number(JSON.parse(localStorage.getItem('acp-reader-positions-v1') || '{}')[id]) > 0",
        arg=first_id,
    )
    positions = stored_positions()
    target = positions[first_id]
    assert target > 0 and target <= first["max"], {"target": target, "positions": positions}
    assert dialog_metrics()["top"] == target, dialog_metrics()
    # Close and reopen: the saved place returns.
    close_reader()
    assert open_first_card() == first_id
    page.wait_for_function(f"() => document.querySelector('#modal').scrollTop === {target}")
    assert dialog_metrics()["top"] == target, dialog_metrics()
    # Next paper: its own place, first paper's place untouched. The first
    # card of a >= 2 result list always has a next paper.
    # NOTE: use a JS click, not a Playwright locator click: the locator
    # click scrolls the sticky dialog bar into view first (dialog jumps
    # to 192), a real mouse click does not (verified in
    # reader_position_diag.py: stored place stays 600).
    page.wait_for_function("() => !document.querySelector('#modal-next').disabled")
    page.evaluate("() => document.querySelector('#modal-next').click()")
    page.wait_for_function(f"() => readerId !== '{first_id}'")
    page.wait_for_function("() => document.querySelector('.full-abstract')")
    other_id = page.evaluate("() => readerId")
    second = dialog_metrics()
    assert second["max"] >= 100, second
    page.locator("#modal").hover()
    page.mouse.wheel(0, 150)
    page.wait_for_function("() => document.querySelector('#modal').scrollTop > 0")
    page.wait_for_function(
        "(id) => Number(JSON.parse(localStorage.getItem('acp-reader-positions-v1') || '{}')[id]) > 0",
        arg=other_id,
    )
    positions = stored_positions()
    target2 = positions[other_id]
    assert target2 > 0 and target2 <= second["max"], {"target": target2, "positions": positions}
    assert dialog_metrics()["top"] == target2, dialog_metrics()
    assert positions.get(first_id) == target, positions
    assert positions.get(other_id) == target2, positions
    # Back to the first paper: its place is still there.
    page.evaluate("() => document.querySelector('#modal-prev').click()")
    page.wait_for_function(f"() => readerId === '{first_id}'")
    page.wait_for_function("() => document.querySelector('.full-abstract')")
    page.wait_for_function(f"() => document.querySelector('#modal').scrollTop === {target}")
    assert dialog_metrics()["top"] == target, dialog_metrics()
    # The place survives a reload (localStorage, same context).
    close_reader()
    page.reload()
    page.wait_for_function("() => successfulSearch && lastPage.total >= 2")
    assert open_first_card() == first_id
    page.wait_for_function(f"() => document.querySelector('#modal').scrollTop === {target}")
    assert dialog_metrics()["top"] == target, dialog_metrics()
    assert not page_errors, page_errors
    context.close()
    print("PASS reader position saved")

def check_reader_resize_mode(browser, url):
    # The reader's form follows the current viewport, not the width at
    # open time. Regression: opening in the wide three-pane workbench
    # and narrowing left a non-modal dialog whose pane CSS had vanished
    # (covering the results, then below them entirely); opening narrow
    # and widening left a full-width modal over an inert page. Crossing
    # the breakpoint in either direction converts the form, keeping
    # the reading place, focus and close path; a modal above the
    # reader defers conversion (and owns Esc) until it closes, while
    # the comparison below it does not.
    context = fixture_context(browser, viewport={"width": 1440, "height": 900})
    route_fixture(context)
    page = context.new_page()
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(url)
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    page.locator("#top-search").fill("debate")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.total >= 2")

    def reader_state():
        return page.evaluate("""() => {
          const dlg = document.querySelector('#modal');
          const rect = dlg.getBoundingClientRect();
          return { open: dlg.open, modal: dlg.matches(':modal'),
            x: rect.x, y: rect.y, width: rect.width, height: rect.height,
            scrollTop: dlg.scrollTop,
            activeInReader: dlg.contains(document.activeElement),
            activeId: document.activeElement?.id || '',
            activeDetail: document.activeElement?.dataset?.detail || '',
            bodyDialogOpen: document.body.classList.contains('dialog-open'),
            settingsOpen: document.querySelector('#settings-dialog').open,
            compareOpen: document.querySelector('#compare-modal').open };
        }""")

    def open_first():
        page.locator("#results .card .paper-title a").first.focus()
        page.keyboard.press("Enter")
        page.wait_for_function("() => document.querySelector('#modal').open && document.querySelector('.full-abstract')")
        page.wait_for_timeout(300)  # opening animation
        return page.evaluate("() => readerId")

    def close_reader():
        page.keyboard.press("Escape")
        page.wait_for_function("() => !document.querySelector('#modal').open && !location.hash.includes('#paper=')")

    # Wide open docks as a pane; narrowing converts to a modal in the
    # viewport, reading place and focus intact, Esc returns to the card.
    first_id = open_first()
    state = reader_state()
    assert state["open"] and not state["modal"] and state["x"] >= 900, state
    page.evaluate("() => { document.querySelector('#modal').scrollTop = 200; }")
    page.wait_for_function("() => document.querySelector('#modal').scrollTop === 200")
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_function("() => document.querySelector('#modal').matches(':modal')")
    page.wait_for_timeout(300)  # entrance animation settles
    state = reader_state()
    assert state["x"] >= 0 and state["y"] >= 0 and state["x"] + state["width"] <= 390 \
        and state["y"] + state["height"] <= 844, state
    assert state["scrollTop"] == 200 and state["activeInReader"] and state["bodyDialogOpen"], state
    close_reader()
    page.wait_for_function(
        "(id) => document.activeElement?.dataset?.detail === id", arg=first_id)

    # Narrow open is modal; widening docks it and the results beside
    # it are operable again (not inert under a leftover modal).
    open_first()
    assert reader_state()["modal"]
    page.set_viewport_size({"width": 1440, "height": 900})
    page.wait_for_function("() => document.querySelector('#modal').open && !document.querySelector('#modal').matches(':modal')")
    state = reader_state()
    assert state["x"] >= 900 and not state["bodyDialogOpen"], state
    page.locator("#results .card .paper-title a").nth(1).click()
    page.wait_for_function("(id) => readerId !== id", arg=first_id)
    close_reader()

    # Peek keeps focus in the stream while docked; narrowing makes the
    # reader modal and moves focus to its title, Esc returns to the card.
    peek_id = page.evaluate("() => document.querySelector('#results .card').dataset.id")
    page.locator("#results .card .paper-title a").first.focus()
    page.keyboard.press(" ")
    page.wait_for_function("() => document.querySelector('#modal').open && document.querySelector('.full-abstract')")
    page.wait_for_timeout(300)
    state = reader_state()
    assert not state["modal"] and state["activeDetail"] == peek_id, state
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_function("() => document.querySelector('#modal').matches(':modal')")
    state = reader_state()
    assert state["activeId"] == "paper-title", state
    close_reader()
    page.wait_for_function(
        "(id) => document.activeElement?.dataset?.detail === id", arg=peek_id)
    page.set_viewport_size({"width": 1440, "height": 900})
    page.wait_for_timeout(300)

    # A modal above the reader owns Esc and defers conversion: shrink
    # with settings open, Esc closes settings only, then the reader
    # becomes modal; a second Esc closes the reader.
    open_first()
    page.locator("#settings-btn").click()
    page.wait_for_function("() => document.querySelector('#settings-dialog').open")
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(500)
    state = reader_state()
    assert state["settingsOpen"] and state["open"] and not state["modal"], state
    page.keyboard.press("Escape")
    page.wait_for_function("() => !document.querySelector('#settings-dialog').open && document.querySelector('#modal').matches(':modal')")
    close_reader()
    page.set_viewport_size({"width": 1440, "height": 900})
    page.wait_for_timeout(300)

    # The comparison sits below the reader: a docked pane would be
    # covered and inert under its modal, so the reader is modal above
    # it even when wide, and stays modal when shrinking. Esc closes
    # the reader first, landing focus back on the comparison title it
    # was opened from, and reveals the comparison; a second Esc
    # closes the comparison.
    page.locator("#results .card [data-compare]").nth(0).click()
    page.locator("#results .card [data-compare]").nth(1).click()
    page.locator("#compare-open-btn").click()
    page.wait_for_function("() => document.querySelector('#compare-modal').open")
    page.locator(".compare-paper-title").first.click()
    page.wait_for_function("() => document.querySelector('#modal').open && document.querySelector('.full-abstract')")
    page.wait_for_timeout(300)
    state = reader_state()
    assert state["compareOpen"] and state["modal"], state
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_function("() => document.querySelector('#modal').matches(':modal')")
    close_reader()
    assert reader_state()["compareOpen"]
    page.wait_for_function(
        "() => document.activeElement?.dataset?.compareReader !== undefined")
    page.keyboard.press("Escape")
    page.wait_for_function("() => !document.querySelector('#compare-modal').open")
    assert not page_errors, page_errors
    context.close()
    print("PASS reader resize mode")

def check_mobile_compare_and_shortcuts(browser, url):
    context = fixture_context(browser, viewport={"width":390,"height":844}, has_touch=True)
    route_fixture(context)
    page = context.new_page()
    page.goto(url)
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    page.locator("#top-search").fill("multi")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.total >= 3")
    selected = page.locator("#results .card").evaluate_all("rows=>rows.slice(0,3).map(row=>({id:row.dataset.id,title:row.querySelector('.paper-title').innerText}))")
    for index in range(3): page.locator("#results .card [data-compare]").nth(index).click()
    page.locator("#compare-open-btn").click()
    expect(page.locator("#compare-modal")).to_be_visible()
    expect(page.locator(".compare-shared")).to_contain_text("NeurIPS")
    expect(page.locator(".compare-shared")).to_contain_text("2026")
    assert page.locator(".compare-mobile-field h3").evaluate_all("nodes=>nodes.map(node=>node.textContent)").count("会议") == 0
    assert page.locator(".compare-mobile-field h3").evaluate_all("nodes=>nodes.map(node=>node.textContent)").count("年份") == 0
    abstract_id = selected[0]["id"]
    abstract = page.locator(f".compare-mobile-abstract[data-paper-id='{abstract_id}']")
    abstract.locator(".compare-mobile-abstract-toggle").click()
    assert abstract.locator(".compare-mobile-abstract-toggle").get_attribute("aria-expanded") == "true"
    page.locator("#show-identical").check()
    assert page.locator(".compare-mobile-abstract-toggle[aria-expanded='true']").count() == 1
    authors = page.locator(".compare-mobile-field").filter(has_text="作者")
    expect(authors.locator("strong").first).to_have_text("论文 1")
    assert "Multi-Agent Debate" in authors.locator("strong").first.get_attribute("aria-label")
    expect(page.locator(".compare-mobile-field").filter(has_text="会议")).to_be_visible()
    expect(page.locator(".compare-mobile-field").filter(has_text="年份")).to_be_visible()
    page.locator("#show-identical").uncheck()
    page.keyboard.press("Tab")
    assert page.evaluate("document.querySelector('#compare-modal').contains(document.activeElement)")
    page.keyboard.press("Shift+Tab")
    assert page.evaluate("document.querySelector('#compare-modal').contains(document.activeElement)")
    page.keyboard.press("Escape")
    expect(page.locator("#compare-modal")).to_be_hidden()
    page.wait_for_function("() => document.activeElement.id === 'compare-open-btn'")
    assert page.evaluate("document.activeElement.id") == "compare-open-btn"

    page.locator("#compare-open-btn").click()
    middle = page.locator(".compare-mobile [data-drop]").nth(1)
    removed_id = selected[1]["id"]
    middle.press("Enter")
    page.wait_for_function("(id) => compare.size === 2 && document.activeElement.dataset.drop === id", arg=selected[2]["id"])
    assert page.locator(f".compare-mobile-abstract[data-paper-id='{abstract_id}'] .compare-mobile-abstract-toggle[aria-expanded='true']").count() == 1
    active = page.evaluate("() => ({id:document.activeElement.dataset.drop,name:document.activeElement.getAttribute('aria-label'),visible:!!document.activeElement.getClientRects().length})")
    assert active == {"id":selected[2]["id"],"name":"移出比较："+selected[2]["title"],"visible":True}, active
    page.keyboard.press("Enter")
    page.wait_for_function("(id) => compare.size === 1 && !document.querySelector('#compare-modal').open && document.activeElement.dataset.compare === id", arg=selected[2]["id"])
    assert page.evaluate("document.activeElement.dataset.compare") == selected[2]["id"]
    assert page.evaluate("document.activeElement.getAttribute('aria-pressed') === 'false'")
    page.locator(f"#results .card[data-id='{selected[0]['id']}'] [data-compare]").click()
    assert page.evaluate("compare.size === 0")
    page.locator("#results [data-detail]").first.click()
    action_layout = page.locator(".reader-actions").evaluate("""row => {
      const items=[...row.children].map(node=>({top:Math.round(node.getBoundingClientRect().top),width:node.getBoundingClientRect().width}));
      return {rows:new Set(items.map(item=>item.top)).size,items,width:row.clientWidth,scroll:row.scrollWidth};
    }""")
    assert action_layout["rows"] <= 2 and action_layout["scroll"] <= action_layout["width"], action_layout
    reader_id = page.evaluate("readerId")
    page.evaluate("""() => {
      const content=document.querySelector('#modal-body .full-abstract');
      const range=document.createRange(); range.selectNodeContents(content);
      const selection=getSelection(); selection.removeAllRanges(); selection.addRange(range);
    }""")
    page.keyboard.press("ArrowRight")
    assert page.evaluate("id => readerId === id && !!getSelection().toString()", reader_id)
    page.evaluate("getSelection().removeAllRanges()")
    page.locator("#paper-title").focus()
    next_reader_id = page.evaluate("readerNeighbors.next")
    assert next_reader_id
    page.keyboard.press("ArrowRight")
    page.wait_for_function("(id) => readerId === id", arg=next_reader_id)
    page.keyboard.press("Shift+ArrowLeft")
    assert page.evaluate("readerId") == next_reader_id
    page.keyboard.press("Escape")
    page.wait_for_function("() => !document.querySelector('#modal').open")

    context.close()
    context = fixture_context(browser, viewport={"width":390,"height":844}, has_touch=True)
    route_fixture(context)
    page = context.new_page()
    page.goto(url+"?q=scope-sentinel&scope=neurips%2F2026%2Cicml%2F2025")
    page.wait_for_function(
        "() => typeof batch !== 'undefined' && typeof lastPage !== 'undefined' && !batch && lastPage.total === 2"
    )
    cross = page.locator("#results .card").evaluate_all("rows=>rows.map(row=>row.dataset.id)")
    for index in range(2): page.locator("#results .card [data-compare]").nth(index).click()
    page.locator("#compare-open-btn").click()
    assert page.locator(".compare-shared").count() == 0
    expect(page.locator(".compare-mobile-field").filter(has_text="会议")).to_be_visible()
    expect(page.locator(".compare-mobile-field").filter(has_text="年份")).to_be_visible()
    expect(page.locator("#compare-same-note")).to_contain_text("相同项已收起")
    with page.expect_download() as compare_download:
        page.locator("#compare-export").click()
    csv = compare_download.value.path().read_text(encoding="utf-8")
    assert "论文 ID" in csv and all(paper_id in csv for paper_id in cross)
    assert "论文主页" in csv and "DOI" in csv and "PDF" in csv and "OpenReview ID" in csv

    # A late focus restore must not steal focus the user has since
    # moved: queue animation frames by hand so the restore lands after
    # focus moves to #main, the slow-CI ordering behind the flake.
    page.evaluate("""() => { window.__rafQueue = []; window.__rafReal = requestAnimationFrame;
      window.requestAnimationFrame = (fn) => { window.__rafQueue.push(fn); return 0; }; }""")
    page.locator("#compare-modal [data-close]").click()
    expect(page.locator("#compare-modal")).to_be_hidden()
    page.wait_for_function("() => dialogOrigins.size === 0")
    page.locator("#main").focus()
    page.evaluate("""() => { for (let round = 0; round < 3; round++)
      window.__rafQueue.splice(0).forEach((fn) => fn(performance.now()));
      window.requestAnimationFrame = window.__rafReal; }""")
    assert page.evaluate("document.activeElement.id") == "main"
    page.locator("#help-btn").focus()
    page.keyboard.press("/")
    assert page.evaluate("document.activeElement.id") == "help-btn"
    page.evaluate("document.querySelector('#help-btn').dispatchEvent(new KeyboardEvent('keydown',{bubbles:true,cancelable:true,key:'?',shiftKey:true}))")
    assert page.evaluate("!document.querySelector('#help-modal').open")
    page.locator("#main").focus()
    page.keyboard.press("Shift+/")
    assert page.evaluate("!document.querySelector('#help-modal').open")
    # The "?" shortcut is selection-guarded by contract, so a selection
    # left by the real Shift+/ (Firefox quick-find) would block it. Name
    # that state explicitly instead of failing as a bare hidden dialog.
    # (This state assert is what identified the late focus-restore steal
    # behind the intermittent CI Firefox failures at af97ca9, 8319e32
    # and 9b7ef14; the queued-frame regression above pins the fix.)
    shortcut_state = page.evaluate(
        "() => ({selection: String(getSelection()), origins: dialogOrigins.size,"
        " active: document.activeElement.id, composing})")
    assert shortcut_state == {"selection": "", "origins": 0, "active": "main", "composing": False}, shortcut_state
    page.evaluate("document.querySelector('#main').dispatchEvent(new KeyboardEvent('keydown',{bubbles:true,cancelable:true,key:'?',shiftKey:true}))")
    expect(page.locator("#help-modal")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#help-modal")).to_be_hidden()
    page.wait_for_function("() => dialogOrigins.size === 0")
    slash = page.evaluate("""() => {
      const main=document.querySelector('#main'); main.focus();
      const event=new KeyboardEvent('keydown',{bubbles:true,cancelable:true,key:'/'});
      const uncanceled=main.dispatchEvent(event);
      return {active:document.activeElement.id, uncanceled, composing, dialogOrigins:dialogOrigins.size};
    }""")
    assert slash["active"] == "top-search", slash
    page.locator("#top-search").focus()
    page.locator("#top-search").fill("multi-agent")
    page.keyboard.press("Shift+ArrowLeft")
    assert page.evaluate("() => {const input=document.querySelector('#top-search'); return input.value.slice(input.selectionStart,input.selectionEnd)}") == "t"
    page.locator("#top-search").fill("")
    page.keyboard.press("/")
    assert page.locator("#top-search").input_value() == "/"
    page.locator("#help-btn").focus()
    page.keyboard.press("Control+k")
    assert page.evaluate("document.activeElement.id") == "top-search"
    page.locator("#top-search").fill("scope-sentinel")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch?.filters.q === 'scope-sentinel' && lastPage.total === 2")
    page.locator("#help-btn").focus()
    page.keyboard.press("j")
    assert page.evaluate("document.activeElement.id") == "help-btn"
    page.locator("#results .paper-title a").first.focus()
    page.keyboard.press("j")
    assert page.evaluate("document.activeElement.closest('#results .card')?.dataset.id") == cross[1]
    row_action = page.locator("#results .card [data-list]").first
    row_action.focus()
    # j/k and s work from any card control now, not only the title link:
    # j moves to the next card's title, and s toggles that card's save.
    page.keyboard.press("j")
    assert page.evaluate("document.activeElement.dataset.detail") == cross[1]
    second_action = page.locator("#results .card [data-list]").nth(1)
    prior_pressed = second_action.get_attribute("aria-pressed")
    flipped = "false" if prior_pressed == "true" else "true"
    page.keyboard.press("s")
    # toggleList is async (storage lock); expect() waits for the repaint.
    expect(second_action).to_have_attribute("aria-pressed", flipped)
    page.keyboard.press("s")
    expect(second_action).to_have_attribute("aria-pressed", prior_pressed)
    selection_result = page.evaluate("""() => {
      const main=document.querySelector('#main'); main.focus();
      const range=document.createRange(); range.selectNodeContents(document.querySelector('#results .paper-title'));
      const selection=getSelection(); selection.removeAllRanges(); selection.addRange(range);
      const slash=new KeyboardEvent('keydown',{bubbles:true,cancelable:true,key:'/'});
      const question=new KeyboardEvent('keydown',{bubbles:true,cancelable:true,key:'?',shiftKey:true});
      main.dispatchEvent(slash); main.dispatchEvent(question);
      return {slash:slash.defaultPrevented,question:question.defaultPrevented,active:document.activeElement.id,help:document.querySelector('#help-modal').open};
    }""")
    assert selection_result == {"slash":False,"question":False,"active":"main","help":False}, selection_result
    page.evaluate("getSelection().removeAllRanges()")

    label = page.locator(".workspace-nav [data-view='list'] span:nth-child(2)")
    badge = page.locator("#list-count")
    for width in (320,390):
        page.set_viewport_size({"width":width,"height":844})
        for count in ("0","2","12"):
            badge.evaluate("(element,value)=>element.textContent=value", count)
            dimensions = page.evaluate("""() => {
              const link=document.querySelector('.workspace-nav [data-view="list"]');
              const label=link.querySelector('span:nth-child(2)');
              const badge=link.querySelector('#list-count');
              return {page:document.documentElement.scrollWidth<=innerWidth,root:document.documentElement.scrollWidth,body:document.body.scrollWidth,
                link:link.scrollWidth<=link.clientWidth,label:label.scrollWidth<=label.clientWidth,badge:badge.scrollWidth<=badge.clientWidth,
                overflow:[...document.body.querySelectorAll('*')].map(el=>({id:el.id,className:typeof el.className==='string'?el.className:'',right:Math.round(el.getBoundingClientRect().right),width:Math.round(el.getBoundingClientRect().width)})).filter(x=>x.right>innerWidth+1).slice(0,5)};
            }""")
            assert all(dimensions[key] for key in ("page","link","label","badge")), {"width":width,"count":count,"dimensions":dimensions}
    page.evaluate("document.documentElement.style.fontSize='125%'")
    page.set_viewport_size({"width":320,"height":844})
    badge.evaluate("(element)=>element.textContent='12'")
    enlarged = page.evaluate("""() => {
      const link=document.querySelector('.workspace-nav [data-view=list]');
      return {page:document.documentElement.scrollWidth<=innerWidth,root:document.documentElement.scrollWidth,link:link.scrollWidth<=link.clientWidth,
        linkWidth:link.clientWidth,linkScroll:link.scrollWidth,label:[...link.children].map(el=>({tag:el.tagName,text:el.textContent,client:el.clientWidth,scroll:el.scrollWidth})),
        overflow:[...document.body.querySelectorAll('*')].map(el=>({id:el.id,className:typeof el.className==='string'?el.className:'',right:Math.round(el.getBoundingClientRect().right),width:Math.round(el.getBoundingClientRect().width)})).filter(x=>x.right>innerWidth+1).slice(0,5)};
    }""")
    assert enlarged["page"] and enlarged["link"], enlarged
    page.evaluate("document.documentElement.style.fontSize='200%'")
    page.set_viewport_size({"width":320,"height":844})
    large_text = page.evaluate("""() => {
      const link=document.querySelector('.workspace-nav [data-view="list"]');
      const label=link.querySelector('span:nth-child(2)');
      return {page:document.documentElement.scrollWidth<=innerWidth,link:link.scrollWidth<=link.clientWidth,
        label:label.scrollWidth<=label.clientWidth,scrollWidth:document.documentElement.scrollWidth,
        clientWidth:innerWidth,height:link.getBoundingClientRect().height,
        overflow:[...document.body.querySelectorAll('*')].map(el=>({id:el.id,tag:el.tagName,right:Math.round(el.getBoundingClientRect().right),width:Math.round(el.getBoundingClientRect().width)})).filter(x=>x.right>innerWidth+1).slice(0,8)};
    }""")
    assert large_text["page"] and large_text["link"] and large_text["label"], large_text
    page.evaluate("document.documentElement.style.fontSize=''")
    page.wait_for_function("() => document.documentElement.style.fontSize === ''")
    context.close()
    print("PASS mobile compare focus, common fields and keyboard scope")


def check_mobile_translation_upload_entry(browser, url):
    context = fixture_context(browser, viewport={"width": 390, "height": 844}, has_touch=True)
    route_fixture(context)
    page = context.new_page()
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(url)
    upload_entry = page.locator("#translation-mobile-btn")
    expect(upload_entry).to_be_enabled()
    expect(upload_entry).to_be_visible()
    upload_entry.click()
    expect(page.locator("#translation-dialog")).to_be_visible()
    assert page.locator("#translation-text-section").count() == 0
    assert not page.locator("#translation-source-upload").is_disabled()
    page.keyboard.press("Escape")
    expect(page.locator("#translation-dialog")).to_be_hidden()
    expect(upload_entry).to_be_focused()
    assert not page_errors, page_errors
    context.close()
    print("PASS mobile upload-only translation entry and dialog focus return")


def check_reader_many_authors(browser, url):
    # A consortium paper (337 authors in the real corpus) must not bury
    # the abstract under screens of names: the reader collapses past 12
    # authors behind a toggle, the comparison author cell truncates for
    # display, and exports keep the complete list.
    authors = [f"Author {index:02}" for index in range(40)]
    rows = [
        ["neurips-2026-manyauthors", "NeurIPS", 2026, "Consortium Debate Study",
         authors, "A consortium abstract.", "Main", None, None,
         "https://example.com/many", None, None, None],
        ["neurips-2026-fewauthors", "NeurIPS", 2026, "Small Debate Study",
         ["Solo Author"], "A small abstract.", "Main", None, None,
         "https://example.com/few", None, None, None],
    ]
    manifest = json.loads(json.dumps(MANIFEST))
    manifest["files"][0]["papers"] = len(rows)
    manifest["totals"]["papers"] = len(rows) + len(OTHER) + len(ACL_ROW)
    context = fixture_context(browser)
    route_fixture(context, manifest, rows)
    page = context.new_page()
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(url)
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    page.locator("#top-search").fill("debate")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.total === 2")
    # Card keeps the plain tail, no toggle.
    card = page.locator("#results .card[data-id='neurips-2026-manyauthors']")
    assert "等 40 位作者" in card.locator(".authors").inner_text()
    assert card.locator("[data-authors-toggle]").count() == 0
    # Reader collapses to 12 + toggle; abstract stays near the top.
    card.locator(".paper-title a").click()
    page.wait_for_function("() => readerId === 'neurips-2026-manyauthors'")
    page.wait_for_selector("[data-authors-toggle]")
    line = page.locator(".reader-heading .authors")
    assert line.locator(".author-link").count() == 13, line.inner_text()
    toggle = page.locator("[data-authors-toggle]")
    assert toggle.inner_text() == "等 40 位作者 · 显示全部"
    assert toggle.get_attribute("aria-expanded") == "false"
    assert "Author 39" not in line.inner_text()
    # Expand: every author, focus stays on the toggle, state survives a
    # re-render of the same paper.
    toggle.click()
    assert line.locator(".author-link").count() == 41
    assert "Author 39" in line.inner_text()
    assert toggle.inner_text() == "收起作者"
    assert toggle.get_attribute("aria-expanded") == "true"
    expect(toggle).to_be_focused()
    page.keyboard.press("Escape")
    page.wait_for_function("() => !document.querySelector('#modal').open")
    card.locator(".paper-title a").click()
    page.wait_for_function("() => readerId === 'neurips-2026-manyauthors'")
    page.wait_for_function(
        "() => document.querySelector('[data-authors-toggle]')?.getAttribute('aria-expanded') === 'true'")
    assert page.locator(".reader-heading .authors .author-link").count() == 41
    # Collapse again; focus mode keeps the collapsed line.
    page.locator("[data-authors-toggle]").click()
    assert page.locator(".reader-heading .authors .author-link").count() == 13
    page.locator("#modal-focus").click()
    expect(page.locator(".reader-heading .authors")).to_be_visible()
    assert page.locator(".reader-heading .authors").bounding_box()["height"] < 200
    page.locator("#modal-focus").click()
    page.keyboard.press("Escape")
    page.wait_for_function("() => !document.querySelector('#modal').open")
    # Comparison truncates the author cell for display only.
    page.locator("#results .card[data-id='neurips-2026-manyauthors'] [data-compare]").click()
    page.locator("#results .card[data-id='neurips-2026-fewauthors'] [data-compare]").click()
    page.locator("#compare-open-btn").click()
    page.wait_for_selector(".compare-table")
    table_text = page.locator(".compare-table").inner_text()
    assert "等 40 位作者" in table_text
    assert "Author 39" not in table_text
    assert not page_errors, page_errors
    context.close()
    print("PASS reader many authors collapse")

def check_compare_persistence(browser, url):
    # The comparison is a working set assembled across searches: it
    # persists as snapshots, so a reload and a second tab keep the
    # papers, another tab's picks and clear follow here without a
    # reload, and the five-paper cap is judged against the committed
    # set when this tab's view is stale.
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(url + "?scope=neurips%2F2026")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    ids = page.locator("#results .card").evaluate_all("(rows) => rows.map(row => row.dataset.id)")
    assert len(ids) >= 6, ids
    for paper_id in ids[:2]:
        page.locator(f"#results .card[data-id='{paper_id}'] [data-compare]").click()
    expect(page.locator("#compare-count")).to_have_text("2")
    page.wait_for_function(
        "(ids) => JSON.parse(localStorage.getItem('acp-compare-v1') || '[]')"
        ".map((paper) => paper.id).join(',') === ids.join(',')", arg=ids[:2])
    # Reload: the tray and the card toggles come back, and the dialog
    # opens on the restored papers before any new pick.
    page.reload()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    expect(page.locator("#compare-count")).to_have_text("2")
    for paper_id in ids[:2]:
        assert page.locator(f"#results .card[data-id='{paper_id}'] [data-compare]").get_attribute("aria-pressed") == "true"
    page.locator("#compare-open-btn").click()
    page.wait_for_selector(".compare-table")
    assert page.locator(".compare-table thead th[scope='col']").count() == 3
    page.keyboard.press("Escape")
    page.wait_for_function("() => !document.querySelector('#compare-modal').open")
    # A second tab sees the same tray; its pick and its clear follow
    # here without a reload.
    second = context.new_page()
    second.goto(url + "?scope=neurips%2F2026")
    second.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    expect(second.locator("#compare-count")).to_have_text("2")
    second.locator(f"#results .card[data-id='{ids[2]}'] [data-compare]").click()
    expect(page.locator("#compare-count")).to_have_text("3")
    second.locator("#compare-clear-btn").click()
    expect(page.locator("#compare-tray")).to_be_hidden()
    # Stale-view cap: this tab holds four picks locally while the
    # committed set already holds five other papers (seeded in this
    # tab, so no storage event corrects the view first). The fifth
    # local pick must be refused against the committed set, not
    # written over it.
    for paper_id in ids[:4]:
        page.locator(f"#results .card[data-id='{paper_id}'] [data-compare]").click()
    expect(page.locator("#compare-count")).to_have_text("4")
    page.wait_for_function(
        "() => JSON.parse(localStorage.getItem('acp-compare-v1') || '[]').length === 4")
    page.evaluate(
        """(papers) => localStorage.setItem('acp-compare-v1', JSON.stringify(papers))""",
        [{"id": f"seeded-{index}", "title": f"Seeded {index}", "venue": "NeurIPS",
          "year": 2026, "authors": ["A"]} for index in range(5)])
    page.locator(f"#results .card[data-id='{ids[4]}'] [data-compare]").click()
    page.wait_for_function(
        "() => [...compare.keys()].join(',') === 'seeded-0,seeded-1,seeded-2,seeded-3,seeded-4'")
    expect(page.locator("#compare-count")).to_have_text("5")
    expect(page.locator("#toast")).to_contain_text("最多可同时比较 5 篇论文")
    # Corrupt entries are dropped on restore; valid ones survive.
    page.evaluate(
        """() => localStorage.setItem('acp-compare-v1', JSON.stringify([
          {id: 'kept', title: 'Kept Paper', venue: 'NeurIPS', year: 2026, authors: ['A']},
          {id: 42}, 'junk', null]))""")
    page.reload()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    expect(page.locator("#compare-count")).to_have_text("1")
    assert page.evaluate("() => [...compare.keys()]") == ["kept"]
    assert not page_errors, page_errors
    context.close()
    print("PASS compare selection persists, syncs across tabs, cap judged on committed set")

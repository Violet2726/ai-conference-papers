"""Content Security Policy browser check (P1-13)."""
from .fixture_support import expect, fixture_context, route_fixture


def check_content_security_policy(browser, url):
    # The meta CSP in index.html must be enforced by the browser, not just
    # present in the file: the hashed inline pre-paint script still runs
    # (saved dark theme applied), every same-origin resource loads (module
    # Worker included — a blocked worker would fall back to the in-page
    # engine and announce it), KaTeX renders its formula title, and an
    # inline script injected through the DOM is refused. Any violation
    # outside the deliberate probe fails the check.
    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    context.add_init_script("try { localStorage.setItem('acp-theme-v1', 'dark'); } catch {}")
    page = context.new_page()
    violations = []
    page_errors = []
    page.on("console", lambda message: violations.append(message.text)
            if message.type == "error" and ("Content Security Policy" in message.text
            or "Content-Security-Policy" in message.text) else None)
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(url)
    assert page.locator('meta[http-equiv="Content-Security-Policy"]').count() == 1
    # The hashed inline script ran under the policy: the saved theme applied.
    assert page.evaluate("() => document.documentElement.dataset.theme") == "dark"
    page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
    page.locator("#start-load").click()
    page.wait_for_function("() => !batch && loaded.has('neurips/2026')")
    page.locator("#top-search").fill("debate")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => successfulSearch && lastPage.total >= 2")
    # Fixture row 4 carries $\alpha$ in its title: the card renders KaTeX
    # (lazy-loaded, so wait for the in-place upgrade), whose inline styles
    # are only allowed through style-src 'unsafe-inline'.
    expect(page.locator("#results .card[data-id='neurips-2026-fixture4'] .katex")).to_have_count(1)
    assert page.evaluate("() => document.querySelector(\"#results .card[data-id='neurips-2026-fixture4'] .katex\").offsetHeight > 0")
    # The Worker is alive: no fallback toast, no failure flag, no violation.
    assert page.evaluate("() => corpusInstanceFailed") is False
    assert "无法启动检索进程" not in page.locator("#toast").inner_text()
    assert not violations, violations

    # Deliberate probe: an inline script injected through the DOM must not run.
    page.evaluate("""() => {
      const script = document.createElement('script');
      script.textContent = 'window.__cspProbe = 1';
      document.body.appendChild(script);
    }""")
    assert page.evaluate("() => window.__cspProbe") is None
    page.wait_for_timeout(500)
    assert len(violations) == 1, violations
    assert "script-src" in violations[0] and (
        "Refused to execute" in violations[0] or "inline script" in violations[0]
    ), violations
    assert not page_errors, page_errors
    context.close()

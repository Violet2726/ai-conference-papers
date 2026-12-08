"""Frontend Performance real-data browser scenarios.

Budgets (report §3.3, ranked item 11 — "Performance budgets as CI gates"):
measured on this VM (1.5 shared CPUs, headless shell, local server) and
recorded in docs/validation.md. Every budget is a regression gate, not
a field certification: CI runners differ from user hardware, so each budget
carries at least ~2x headroom over the measured value, except where the
report states a binding number (LCP, CLS) and the product already meets it.
Two report targets are NOT met today and are deliberately not gated at the
report value — see the comments on QUERY_MEDIAN_MS and the full-load shift.
Firefox is ~3x slower than the headless shell on the two load phases on
this VM (first readable 9800 ms vs 2978 ms, full load ~89000 ms vs
24120 ms), and its query/render medians run ~2x hotter and noisier
run to run (query medians 384–825 ms across two runs), so those budgets
are per-engine; the rest are single budgets with headroom over the
slower engine's measurement.
"""

from .frontend_support import *

# Report §3.3 binding numbers the product already meets.
FIRST_LOAD_LCP_MS = 2500
INTERACTION_LAYOUT_SHIFT = 0.1
# Regression gates: measured value × ~2–3 headroom (see validation.md).
# The two load phases are per-engine: the headless shell (CI's engine)
# is ~3x faster than Firefox on this VM.
FIRST_READABLE_MS = 10000  # headless shell 2978; Firefox 9800
FULL_LOAD_MS = 60000  # headless shell 24120; Firefox ~89000
# Firefox overrides: same ~2x-headroom rule applied to the Firefox
# measurements, which run ~2x hotter and noisier than the headless shell
# on this shared-CPU VM (two runs: query medians 384–825 ms, formula
# reader 461–958 ms, list-500 complete 3142–4528 ms, first paint
# 319–649 ms). CI gates Chrome, whose budgets above are untouched.
FIREFOX_BUDGET_OVERRIDES = {
    "first_readable_ms": 20000,
    "full_load_ms": 180000,
    "query_median_ms": 1600,
    "formula_reader_median_ms": 2000,
    "list_500_complete_ms": 9000,
    "list_500_first_paint_ms": 1500,
}
# Report §3.3 wants a cached query under 300 ms; measured medians are
# 367–519 ms in Firefox (OR 519 is the slowest), so 300 would fail on
# current code. Gate at 1000 ms to catch regressions; closing the 300 ms
# gap is a separate optimisation item, not hidden by this gate. The
# phrase query used to be the outlier (1386 ms in Firefox: matchTokenPart
# scanned every token of all 97k records); a stem-set pre-filter in
# corpus.js brought it to 371 ms with identical semantics (this run:
# 384 ms in Firefox).
QUERY_MEDIAN_MS = 1000
FORMULA_READER_MEDIAN_MS = 1000  # headless shell 382; Firefox 461–958
LIST_500_COMPLETE_MS = 5000  # headless shell 2063; Firefox 3142–4528
LIST_500_FIRST_PAINT_MS = 1000  # headless shell 389; Firefox 319–649
LONG_TASK_TOTAL_MS = 15000  # measured 7783
MAX_LONG_TASK_MS = 1500  # measured 738

PERFORMANCE_BUDGETS = {
    "first_load_lcp_ms": FIRST_LOAD_LCP_MS,
    "first_readable_ms": FIRST_READABLE_MS,
    "full_load_ms": FULL_LOAD_MS,
    "query_median_ms": QUERY_MEDIAN_MS,
    "formula_reader_median_ms": FORMULA_READER_MEDIAN_MS,
    "list_500_complete_ms": LIST_500_COMPLETE_MS,
    "list_500_first_paint_ms": LIST_500_FIRST_PAINT_MS,
    "interaction_layout_shift": INTERACTION_LAYOUT_SHIFT,
    "long_task_total_ms": LONG_TASK_TOTAL_MS,
    "max_long_task_ms": MAX_LONG_TASK_MS,
}


def check_performance_budgets(measured, engine="chromium"):
    # Firefox does not expose the longtask entry type: when unsupported
    # there is no observation, so the long-task budgets cannot be
    # asserted here (Chrome, the CI engine, observes them). Asserting
    # the vacuous 0 would hide that.
    budgets = dict(PERFORMANCE_BUDGETS)
    if engine == "firefox":
        budgets.update(FIREFOX_BUDGET_OVERRIDES)
    skip = set() if measured.get("longtask_supported", True) else {"long_task_total_ms", "max_long_task_ms"}
    failures = [
        f"{name} {value} exceeds budget {budgets[name]}"
        for name, value in measured.items()
        if name in budgets and name not in skip
        and (value is None or value > budgets[name])
    ]
    assert not failures, "performance budget exceeded: " + "; ".join(failures)


def performance_measurements(browser, url):
    context = fixture_context(browser, viewport={"width":1440,"height":900})
    shard_transfer_bytes = []
    def measure_shard_response(response):
        if "/assets/data/" in response.url and response.url.endswith(".json.gz"):
            try: shard_transfer_bytes.append(int(response.headers.get("content-length", "0")))
            except ValueError: shard_transfer_bytes.append(0)
    context.on("response", measure_shard_response)
    context.add_init_script("""(() => {
      window.__longTasks = [];
      window.__layoutShifts = [];
      window.__lcp = [];
      if (PerformanceObserver.supportedEntryTypes?.includes('longtask')) {
        new PerformanceObserver(list => window.__longTasks.push(...list.getEntries().map(entry => entry.duration)))
          .observe({type:'longtask', buffered:true});
      }
      if (PerformanceObserver.supportedEntryTypes?.includes('layout-shift')) {
        new PerformanceObserver(list => window.__layoutShifts.push(...list.getEntries()
          .filter(entry => !entry.hadRecentInput).map(entry => entry.value)))
          .observe({type:'layout-shift', buffered:true});
      }
      if (PerformanceObserver.supportedEntryTypes?.includes('largest-contentful-paint')) {
        new PerformanceObserver(list => window.__lcp.push(...list.getEntries().map(entry => entry.startTime)))
          .observe({type:'largest-contentful-paint', buffered:true});
      }
    })();""")
    page = context.new_page()
    page.goto(url)
    page.locator("#start-load").wait_for(state="visible", timeout=15_000)
    # getEntriesByType('largest-contentful-paint') returns nothing in the
    # headless shell even when entries exist; the buffered observer above
    # is the only reliable read path here.
    first_lcp = page.evaluate("() => window.__lcp.length ? Math.round(Math.max(...window.__lcp)) : null")
    first_started = page.evaluate("performance.getEntriesByType('navigation')[0].startTime")
    page.locator("#start-load").click()
    wait_rows(page)
    first_ready = page.evaluate("start => performance.now() - start", first_started)
    page.locator(".rail-scope [data-open-scope]").click()
    all_started = page.evaluate("performance.now()")
    page.locator("#load-all-btn").click()
    # Firefox full load takes ~90 s on this VM; the wait must clear it
    # with room, or the gate flakes at the boundary. The budget itself
    # (not this wait) is what gates the time.
    page.wait_for_function("() => !batch && loaded.size === manifestEntries.length", timeout=180_000)
    all_loaded = page.evaluate("start => performance.now() - start", all_started)
    # Full-load and the loading UI have their own reflow behavior; reset so
    # this sample measures user-like search and reader interactions only.
    page.evaluate("() => { window.__layoutShifts = []; }")
    page.keyboard.press("Escape")
    queries = ['retrieval augmented generation', 'multi-agent debate', '"high-dimensional spheres"']
    measurements = {}
    for query in queries:
        samples, counts = [], []
        for _ in range(3):
            submit(page, "diffusion")
            page.wait_for_function("() => successfulSearch?.filters.q === 'diffusion'")
            start = page.evaluate("performance.now()")
            submit(page, query)
            page.wait_for_function("(q) => successfulSearch?.filters.q === q && document.querySelector('#results').getAttribute('aria-busy') !== 'true'", arg=query)
            samples.append(page.evaluate("start => performance.now() - start", start))
            counts.append(page.evaluate("lastPage.total"))
        measurements[query] = {"median_ms": round(statistics.median(samples), 1), "range_ms": [round(min(samples), 1), round(max(samples), 1)], "counts": counts}
    page.locator("#f-any").check()
    page.wait_for_function("() => state.any === true")
    samples, counts = [], []
    for _ in range(3):
        submit(page, "diffusion")
        page.wait_for_function("() => successfulSearch?.filters.q === 'diffusion'")
        start = page.evaluate("performance.now()")
        submit(page, "retrieval augmented generation")
        page.wait_for_function("() => successfulSearch?.filters.q === 'retrieval augmented generation' && successfulSearch.filters.any && document.querySelector('#results').getAttribute('aria-busy') !== 'true'")
        samples.append(page.evaluate("start => performance.now() - start", start))
        counts.append(page.evaluate("lastPage.total"))
    measurements["OR retrieval augmented generation"] = {
        "median_ms": round(statistics.median(samples), 1), "range_ms": [round(min(samples), 1), round(max(samples), 1)], "counts": counts,
    }
    formula_samples = []
    for _ in range(3):
        start = page.evaluate("performance.now()")
        page.evaluate("openReader('iclr-2023-r90KYcuB7JS',{from:'search',sync:false})")
        expect(page.locator("#modal-body .full-abstract .katex").first).to_be_visible(timeout=15_000)
        formula_samples.append(page.evaluate("start => performance.now() - start", start))
        page.keyboard.press("Escape")
        expect(page.locator("#modal")).to_be_hidden()
    measurements["formula reader"] = {
        "median_ms": round(statistics.median(formula_samples), 1),
        "range_ms": [round(min(formula_samples), 1), round(max(formula_samples), 1)],
    }
    interaction_layout_shift = page.evaluate(
        "() => Math.round((window.__layoutShifts || []).reduce((sum, value) => sum + value, 0) * 1000) / 1000"
    )
    # The following reading-list benchmark deliberately replaces 0/1/200/500
    # records and removes rows without user input. Report its layout shifts
    # separately; they are not a user-interaction CLS sample.
    page.evaluate("() => { window.__layoutShifts = []; }")
    list_measurements = page.evaluate("""async () => {
      const filters={...queryState(),q:'',author:'',venue:'',year:'',track:'',topic:'',presentation:'',any:false,sort:'relevance'};
      const papers=(await corpus('search',{filters,keys:[...loaded],page:1,per:500})).papers;
      const measurements=[];
      for(const count of [0,1,200,500]){
        const selected=papers.slice(0,count);
        localStorage.setItem('acp-reading-list-v1',JSON.stringify(selected));
        localStore.forget(keys.list);
        readingList=new Map(localStore.readArray(keys.list,validStoredPaper).map(paper=>[paper.id,paper]));
        const output=document.querySelector('#reading-list');
        output.replaceChildren();
        const renderStarted=performance.now();
        setView('list');
        await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
        const firstPaintMs=performance.now()-renderStarted;
        const firstFrameRows=output.querySelectorAll(':scope > .card').length;
        while(output.querySelectorAll(':scope > .card').length<count || output.getAttribute('aria-busy')==='true')
          await new Promise(resolve=>requestAnimationFrame(resolve));
        const completeRenderMs=performance.now()-renderStarted;
        let removeMs=null;
        if(count){
          const removeStarted=performance.now();
          output.querySelector('.card [data-list]').click();
          while(readingList.size!==count-1 || output.querySelectorAll(':scope > .card').length!==count-1 || output.getAttribute('aria-busy')==='true')
            await new Promise(resolve=>requestAnimationFrame(resolve));
          removeMs=performance.now()-removeStarted;
        }
        measurements.push({count,firstFrameRows,firstPaint_ms:firstPaintMs,completeRender_ms:completeRenderMs,remove_ms:removeMs,remaining:readingList.size});
      }
      return measurements;
    }""")
    transfer_metrics = page.evaluate("""() => {
      const longTasks=window.__longTasks||[];
      return {longTaskCount:longTasks.length,longTaskMs:Math.round(longTasks.reduce((sum,duration)=>sum+duration,0)),
        maxLongTaskMs:Math.round(Math.max(0,...longTasks)),layoutShift:Math.round((window.__layoutShifts||[]).reduce((sum,value)=>sum+value,0)*1000)/1000,
        longtaskSupported:PerformanceObserver.supportedEntryTypes?.includes('longtask') ?? false};
    }""")
    transfer_metrics["shards"] = len(shard_transfer_bytes)
    transfer_metrics["shardContentLengthBytes"] = sum(shard_transfer_bytes)
    synthetic_list_layout_shift = transfer_metrics["layoutShift"]
    context.close()
    print("Cold context timings (ms): first readable results %.1f; first shard to 42 shards %.1f" % (first_ready, all_loaded), flush=True)
    print("Full-corpus Chrome query response samples (42 shards):", measurements, flush=True)
    print("Reading-list empty/1/200/500 first-visible/full-render/removal samples (ms):", list_measurements, flush=True)
    print("Resource and main-thread samples:", transfer_metrics, flush=True)
    print("Synthetic reading-list layout shift (excluded from interaction CLS):", synthetic_list_layout_shift, flush=True)
    query_medians = [
        entry["median_ms"] for name, entry in measurements.items()
        if name != "formula reader"
    ]
    list_500 = next(item for item in list_measurements if item["count"] == 500)
    measured = {
        "first_load_lcp_ms": first_lcp,
        "first_readable_ms": round(first_ready, 1),
        "full_load_ms": round(all_loaded, 1),
        "query_median_ms": max(query_medians),
        "formula_reader_median_ms": measurements["formula reader"]["median_ms"],
        "list_500_complete_ms": round(list_500["completeRender_ms"], 1),
        "list_500_first_paint_ms": round(list_500["firstPaint_ms"], 1),
        "interaction_layout_shift": interaction_layout_shift,
        "long_task_total_ms": transfer_metrics["longTaskMs"],
        "max_long_task_ms": transfer_metrics["maxLongTaskMs"],
        "longtask_supported": transfer_metrics["longtaskSupported"],
    }
    print("Performance measurements:", measured, flush=True)
    check_performance_budgets(measured, engine=browser.browser_type.name)
    print("PASS performance budgets:", measured, flush=True)

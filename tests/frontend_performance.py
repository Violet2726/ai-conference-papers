"""Real-data browser performance checks with conservative CI regression bounds.

These bounds catch substantial regressions on shared runners. They are not
field measurements, user-facing service levels, or semantic quality evidence.
"""

from .frontend_support import *

# Product-facing layout budgets.
FIRST_LOAD_LCP_MS = 2500
INTERACTION_LAYOUT_SHIFT = 0.1
# Initial render and full-corpus load have browser-specific bounds because
# CI engines and shared runners have different throughput.
FIRST_READABLE_MS = 10000
FULL_LOAD_MS = 60000
FIREFOX_BUDGET_OVERRIDES = {
    "first_readable_ms": 20000,
    "full_load_ms": 180000,
    "query_median_ms": 1600,
    "formula_reader_median_ms": 2000,
    "list_500_complete_ms": 9000,
    "list_500_first_paint_ms": 1500,
}
# Query and rendering limits catch material regressions without claiming a
# universal response-time target across devices.
QUERY_MEDIAN_MS = 1000
FORMULA_READER_MEDIAN_MS = 1000
LIST_500_COMPLETE_MS = 5000
LIST_500_FIRST_PAINT_MS = 1000
LONG_TASK_TOTAL_MS = 15000
MAX_LONG_TASK_MS = 1500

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
    samples, counts = [], []
    for _ in range(3):
        submit(page, "diffusion")
        page.wait_for_function("() => successfulSearch?.filters.q === 'diffusion'")
        start = page.evaluate("performance.now()")
        submit(page, "retrieval OR augmented OR generation")
        page.wait_for_function("() => successfulSearch?.filters.q === 'retrieval OR augmented OR generation' && document.querySelector('#results').getAttribute('aria-busy') !== 'true'")
        samples.append(page.evaluate("start => performance.now() - start", start))
        counts.append(page.evaluate("lastPage.total"))
    measurements["OR retrieval augmented generation"] = {
        "median_ms": round(statistics.median(samples), 1), "range_ms": [round(min(samples), 1), round(max(samples), 1)], "counts": counts,
    }
    # Use the result link so the browser attributes the docked layout
    # change to the click, just as it does in the reading workflow.
    submit(page, '"high-dimensional spheres"')
    formula_link = page.locator("#results .card[data-id='iclr-2023-r90KYcuB7JS'] [data-detail]")
    expect(formula_link).to_be_visible()
    formula_samples = []
    for _ in range(3):
        start = page.evaluate("performance.now()")
        formula_link.click()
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
        // The list reveals one page at a time; reaching every row means
        // driving the same "显示更多" control a reader uses. Bounded waits:
        // a render regression must fail here, not hang the whole gate.
        const deadline=performance.now()+30000;
        while(output.querySelectorAll(':scope > .card').length<count || output.getAttribute('aria-busy')==='true'){
          if(performance.now()>deadline) throw new Error(`reading list stuck at ${output.querySelectorAll(':scope > .card').length}/${count} rows`);
          const more=document.querySelector('#list-more-btn');
          if(output.getAttribute('aria-busy')!=='true' && more && !document.querySelector('#list-more').hidden) more.click();
          await new Promise(resolve=>requestAnimationFrame(resolve));
        }
        const completeRenderMs=performance.now()-renderStarted;
        let removeMs=null;
        if(count){
          const removeStarted=performance.now();
          output.querySelector('.card [data-list]').click();
          while(readingList.size!==count-1 || output.querySelectorAll(':scope > .card').length!==count-1 || output.getAttribute('aria-busy')==='true'){
            if(performance.now()>deadline) throw new Error(`reading list removal stuck at ${readingList.size}/${count-1}`);
            await new Promise(resolve=>requestAnimationFrame(resolve));
          }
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

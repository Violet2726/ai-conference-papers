# Reproducing the service checks

Use a fresh checkout, a new disposable environment and Python 3.12. Commands run from the source root. Test identities are generated in memory. Test scripts create their own temporary data directories, listen on loopback, and do not read the operator's configured provider list. Do not use credentials or a running production data directory.

## Text and recovery

~~~bash
uv sync --locked --python 3.12 --no-dev
.venv/bin/scisvc doctor
.venv/bin/scisvc openapi | cmp - docs/openapi.json
.venv/bin/python -m scripts.http_acceptance
.venv/bin/python -m scripts.recovery_acceptance
~~~

The first HTTP test starts Uvicorn, exercises a CORS preflight, reads capabilities, authenticates a temporary client, translates a reference sample using fixed responses, replays the operation, checks the artifact digest and deletes the result. The recovery test discards the response to a submission, restarts its own test instance during another job, and checks that recovery never causes another model request. No model quality can be inferred from these tests.

## Engine and fixtures

~~~bash
uv sync --locked --python 3.12 --extra pdf --group fixtures
.venv/bin/ruff check src scripts tests
.venv/bin/ruff format --check src scripts tests
.venv/bin/python -m pytest -q -m 'not engine'
~~~

For engine tests use a local Linux environment with working unprivileged namespaces. Prepare the cache and binary in [Operations](operations.md). Export SCISVC_TEST_ASSETS and SCISVC_TEST_BWRAP with absolute paths to the cache and Bubblewrap. A skipped engine test is not a pass.

~~~bash
export SCISVC_TEST_ASSETS=/absolute/path/to/babeldoc
export SCISVC_TEST_BWRAP=/usr/bin/bwrap
.venv/bin/python -m pytest -q
.venv/bin/python -m scripts.http_acceptance --pdf \
  --assets "$SCISVC_TEST_ASSETS" --bwrap "$SCISVC_TEST_BWRAP"
~~~

## Full workspace check

[The system workflow](../../.github/workflows/system.yml) checks the engine and its clients at the same revision. It uses a full catalog build, runs Bubblewrap and BabelDOC, and drives upload, receipt recovery, reading and verified downloads in Chromium. The Ubuntu runner loads the distribution's Bubblewrap AppArmor profile and tests network isolation before installing the engine. The model is a local fixed responder. No hosted key, private paper or deployment is involved.

To repeat the browser step, build the site at the repository root, install Playwright Chromium and follow the browser step in `web/`. Set `ACP_TEST_SERVICE` to the absolute path of `translation/` with the PDF environment above. The public layout assets are checked against the locked engine's digest inventory before rendering.

## Optional local experiments

[Public layout inputs](../scripts/layout_acceptance.py) are identified by their digest and original publication. Obtain them separately under the [applicable terms](third-party-notices.md). The layout experiment does not translate. It exercises range extraction, processing and separate checks of the resulting files. Use a new output directory each time.

~~~bash
.venv/bin/python -m scripts.layout_acceptance --sources "$SOURCES" --output "$OUT/layout" \
  --assets "$SCISVC_TEST_ASSETS" --bwrap "$SCISVC_TEST_BWRAP"
~~~

## Identities, quotas and lookup

Run these from the source checkout with the base environment. The CLI exercise uses three fresh server processes on the same temporary data directory. It creates a client, verifies that online rotation is refused, rotates the token offline and revokes the client.

The claim test compares 250 altered passages with 250 controls across 25 authored patterns. It distinguishes structural rejection from an advisory review cue. Check whether each percentage expresses a change or a final level and keeps its own metric, setting, limit and approximation when clauses move. An unrecognized construction can escape detection. Only a positively matched claim can replace a flagged measurement during the single correction attempt. These controls measure specific rules and supply no independent estimate of translation accuracy.

~~~bash
.venv/bin/python -m scripts.cli_acceptance
.venv/bin/python -m scripts.corpus.claims
~~~

The catalog check needs read-only access to `paperdata/release` and an independently trusted manifest SHA-256. It reads the verified details directory one block at a time, checks every locator field against its record, distinguishes missing links and inactive publications and refuses any network request. It cannot establish that a publisher will serve a PDF.

For titles and abstracts containing a recognized formula, code span, URL, DOI link or email, the same check prepares the actual summary request without a model. It verifies that each spelling survives inside protected values as many times as it appeared, including after TeX and spacing normalization. The counts use the translation parser. This check cannot establish semantic accuracy, typesetting quality or the recognition of unsupported syntax.

~~~bash
.venv/bin/python -m scripts.catalog_acceptance --catalog "$CATALOG" --snapshot "$SNAPSHOT"
~~~

In the monorepo, build the locked WebAssembly core and use Node 24 to supply an independent set of ranges from the shared reader. Both commands must use the same pinned catalog. From `translation/` run

~~~bash
set -o pipefail
node ../tools/math/catalog.ts | .venv/bin/python -m scripts.catalog_acceptance \
  --reader-math --catalog ../paperdata/release --snapshot "$SNAPSHOT"
~~~

`reader_spans` includes inline style groups. Each raw UTF-16 range must also occur among the engine's protected expressions before presentation changes. The reader can leave extra notation such as display environments literal. Only field fingerprints and ranges travel through the pipe. The installed translation service needs neither the reader nor a catalog for text requests.

## Reproducible page layouts

Use the PDF environment with the fixtures group. Set OUT to a private working directory and create it first. The following commands generate their own English test documents without a provider key or network access outside loopback. Use a fresh output path. The driver deletes its test-service uploads and results but retains a separate copy of the synthetic outputs for inspection.

~~~bash
.venv/bin/python -m scripts.corpus.run --start 1 --count 60 \
  --assets "$SCISVC_TEST_ASSETS" --bwrap "$SCISVC_TEST_BWRAP" --output "$OUT/layouts"
.venv/bin/python -m scripts.corpus.report "$OUT/layouts" > "$OUT/summary.json"
.venv/bin/python -m scripts.corpus.manuscript "$OUT/study.pdf"
~~~

The 60 five-page examples cover 15 layout families. The last three families are separate from the 48 development examples. Subsequent regression runs on the same inputs are no longer blind. The layout driver uses the real API, isolated renderer and local fixed replies. Only the runner uses the service. The report regenerates each input, verifies file hashes, reopens both outputs and checks page mappings, searchable text, number and phrase associations, relevant links, table cells, formula labels, chart geometry and margin numbers. Run the report only against the trusted synthetic files created by this procedure.

Stage start times are observed by polling. Short stages can go unobserved. Timings include queue and local work. The fixed response timer excludes network and renderer time. The sampled RSS sum can count shared pages more than once. Neither the timing nor the stub token counts predict a remote model bill.

The two-page study is separate. Generating it makes no translation request. For an authorized model trial, verify the target, set a budget and record the model, prompt revision, selection, measured usage, errors and any unanswered dispatches. Never substitute automated checks for an independent bilingual assessment. Have two readers review aligned source and target passages, record errors and their severity separately, and adjudicate disagreements before reporting a quality rate.

## Comparing model runs

Hold the original SHA-256, page range, requested files, model profile, reasoning settings and caller limits fixed. Alternate engine versions over several fresh runs. Count rejected attempts separately and report the median and spread of successful runs, requested and reused responses, repairs and actual provider usage. A checkpoint replay measures recovery. Keep it outside the fresh-run timing series. Account exports can be compared locally with the [cloud comparison tool](../../cloud/tools/compare-translations.ts). Keep exports private.

For a proposed automatic correction, evaluate two drafts of each source claim under the same
conditions. Introduce one known error in one and use a faithful paraphrase in the other.
For example, pair a spurious increase in elapsed time with a legitimate increase in speed
for the same work. Freeze the pairs before inference. Pass each draft through
`validate_candidate` with the original markers and a fresh session. Record the final text,
remaining warnings, extra requests and tokens with the correction enabled and disabled.
Count errors fixed and correct claims damaged separately, especially changes that also
clear a warning. Use unmodified paper runs to measure how often the mechanism actually
fires. Constructed pairs measure susceptibility, not error prevalence. The offline
`test_opposite_verbs_alone_never_authorize_a_change_of_direction` checks the boundary.

### Local CPU studies

On x86-64 Linux, use the locked PDF environment above, curl, util-linux and a private cache. Check upstream terms and available disk space for the selected [model](../scripts/inference.py). The optional weights take about 2.5 GB for `qwen3`, 3.0 GB for `qwen35`, 5.2 GB for `gemma4` and 5.7 GB for `qwen35-9b`. No application or service installation downloads them.

For a larger local comparison, use `--engine qwen35-9b` with the same samples and slot sizes as the smaller models. In six runs over three papers on four CPU cores, the 9B server alone reached about 9.9 GiB of resident memory with two 16,384-token slots. Leave headroom for the PDF worker and the host. Use one server at a time and compare dispatch counts and measured tokens separately from wall time on a shared machine. The CI selectors still use the smaller profiles.

~~~sh
export SCISVC_TEST_ASSETS="$HOME/.cache/babeldoc"
export SCISVC_TEST_BWRAP=/usr/bin/bwrap
.venv/bin/python -m scripts.live_regression --engine qwen3 --prepare-only --sample article range statistics
nice -n 5 .venv/bin/python -m scripts.live_regression "$HOME/papers-study/run1" \
  --engine qwen3 --sample article range statistics
~~~

Use one fresh output directory per run. `--sample` accepts one or more distinct cases. Grouped runs fetch and verify all public inputs first, keep one authenticated loopback server in memory and start a fresh isolated application session per paper. The reader summary checks run once per group. Use `--threads` to reduce CPU use below the detected affinity and cgroup quota. Keep memory for the renderer. Two inference slots share the CPU. A second server using the same cache is refused.

In a Linux container, check that PID 1 reaps exited children. A long-lived container running a placeholder command as PID 1 can accumulate defunct sandbox workers. Use the container's init option or prefix the study and isolated test commands with `tini -s --` in that environment. Keep sandbox isolation enabled. Interrupt the launcher with SIGTERM for orderly shutdown. Check that the server has exited before resuming from a new directory.

The cache is `${XDG_CACHE_HOME:-$HOME/.cache}/ai-conference-papers/inference` (mode 0700). Files are named by SHA-256. The launcher verifies size and hash at each use, resumes partial transfers and extracts the verified runtime in a temporary directory. After a network interruption the next curl process reads the retained byte count. The launcher allows up to four transfer attempts per file. If all fail, rerun the same preparation command to resume. A server that refuses ranges or a prefix that fails the final digest check can require one clean download.

`--prepare-only` fetches the runner and weights. Adding `--sample` also prepares the pinned publisher PDFs. With the layout assets already installed, subsequent experiments on those files can run offline. Each run verifies its own temporary copies of the originals before starting the model. To check a fresh download, use an empty cache. Actions runs the same entry point with a fresh inference cache. Only the separate layout assets use the shared Actions cache. Caching all three weights there would use about 10.7 GB before accounting for dependencies or older revisions. Check the repository's active cache usage and retention limits before considering a shared weight cache.

Stop with Ctrl-C or SIGTERM. The launcher releases the process and discards the session key and server log. Delete unneeded digests or partials when the cache is idle. Keep weights, credentials, raw logs and private inputs out of the checkout and artifacts.

`inference.json` identifies the model and executable archive, worker source, scripts, lock, fixtures and paper. Each study snapshots the worker before loading the model. Keep its virtual environment unchanged during the run. `timings.json` reports end-to-end study time after cache verification, peak child RSS and rates per active slot. Processed prompt tokens can differ from usage after prefix caching. Use task receipts for actual requests, tokens and elapsed time.

The pinned server defaults to two independent slots of 16,384 tokens each, with context shifting disabled. For memory-constrained local experiments, `--tokens-per-slot 8192` reduces the context allocation without reducing the number of slots, changing completion budgets or shortening prompts. Long requests can fail. Check peak request sizes and the actual translations before using this setting on a new paper. Keep the same setting when resuming an interrupted study. Independent CI uses the default.

At shutdown the launcher checks the effective startup limits from the server log and pairs completed generations with slot releases by slot and task number. Each new request in the PDF and summary task receipts must have one unique pair. A truncated context, duplicate or missing measurement fails acceptance even if the server returned a reply. `context.max_tokens_at_release` includes cached prefixes and can exclude the final sampled token. An output length stop is recorded separately. A study replayed entirely from a checkpoint can have zero releases and a null peak.

To continue an interrupted local PDF, point to its individual directory. This requires the same study inputs and thread count, a complete checkpoint of the replies received so far and no terminal paper receipt.

~~~sh
.venv/bin/python -m scripts.live_regression "$HOME/papers-study/continued" \
  --engine qwen3 --sample article --resume-from "$HOME/papers-study/run1/article"
~~~

This explicit action reuses recorded replies, runs PDF checks again and may issue new requests to the local model. It skips summaries and counts new usage separately from reused responses. Keep the original receipts. No hosted or potentially billed request is resumed by this tool.

To measure a worker change with the original drafts held fixed, first try the [offline replay](#offline-replay-of-public-responses). If the changed worker needs new replies, explicitly select a **comparison** with one trusted, completed, fresh public study. Verify the source archive against its Actions digest first. Use the same engine, thread count, context size and page selection.

```sh
.venv/bin/python -m scripts.live_regression "$HOME/papers-study/compared" \
  --engine qwen3 --sample article --compare-from "$HOME/papers-study/baseline/article"
```

The study code can differ. The local server answers misses only after the first match. Prose matches include context, output mode and occurrence. The glossary is reused by document part and system prompt and revalidated against the text. Use a fresh run to evaluate terminology extraction or a changed first prompt. Neither imported mode sends summaries.

`inference.json` identifies fresh runs, comparisons and continuations. For an import, keep the parent study and checkpoint digests alongside the receipts. Subtract `paper.json` usage.reused from `inference.json` imported_replies to count unused replies. The new checkpoint retains unused replies for interruption recovery. Its per-purpose totals therefore describe the pool, not the work in this run. Use `usage-by-purpose.json` for new dispatches. A comparison, even with zero new calls, cannot establish fresh-run throughput, cost or robustness.

During the public PDF run, `last-observation.json` records progress and usage from the most recent sampled task update. It can lag a dispatch or a checkpoint. An interruption can leave unreported requests even if the previous sample was complete. Only the verified checkpoint can supply replies for a continuation. A terminal `paper.json` replaces the sample as the record of that attempt.

### Evaluating unfamiliar layouts

The [public evaluation set](../tests/fixtures/holdout.json) is separate from reader integration. The `holdout` selector runs the entire set. Pass individual case names to run a subset locally, e.g. `--sample lasso indic`. A single case can run independently in Actions with `paper=causal` or `[model-check] [holdout causal]`. Compare the manifest and study fingerprints before grouping results from different versions.

* The first pair was selected after freezing the engine at `63a74d06`. The JOSS article was the first Crossref result for “uncertainty regression” in journal 2475-9066. The ACL short paper number was one plus that hexadecimal commit ID modulo 100. Their first results informed later changes to name and sentence handling. They are regression cases now.
* The second pair was selected by layout with the engine in `46601dee`, before viewing any translations of either paper. The single-column JMLR selection contains mathematical reasoning, explicit conditions and a figure. The full ACL paper combines two-column prose, multilingual examples and dense tables. Only the first runs on this frozen engine are independent of changes informed by their outputs.
* CausalQueries was selected after freezing the engine at `521e16b6`. The first article in JSS volume 117 has consecutive pages with code, a conditional comparison, a figure and a software table. Use the same frozen engine for both first passes. The sample tests those layouts. It does not establish general performance or constitute human review.
* The GIScience paper (`spatial`) was selected with the engine at `cde8ebe7`, before inference. It adds a different publisher's page design, maps, statistical tables and a conclusion qualified by the study setting. Both the publisher record and the article specify CC BY 4.0. Run the full six pages on each model with identical study code before making changes based on the results.
* The first article of Advances in Statistical Climatology, Meteorology and Oceanography volume 10 (`cycles`) was selected with the engine at `ffd4d4cc`. Physical pages 2–4 span the model definition, a hypothesis table and seven numbered equations in two columns. The PDF and Crossref record for the version of record specify CC BY 4.0. Compare first passes on the same engine before using either translation to guide changes.

* The short JOSS paper on UMAP and two JMLR excerpts were selected against `e34cbc38` to compare terminology and repair costs. They cover a publication sidebar, model efficiency tables and a library interface. For WEFE, the author list follows the title page. The copyright line preserves the separate order in the printed notice.
* UltraSparseBERT (`ultra`) and EfficientNet (`efficient`) were selected against `8e832873` to test technical names, numerical comparisons and table boundaries. Their first runs used the same layout code with the document glossary disabled. Both are regression samples now. Keep the PMLR proceedings citation and link with each EfficientNet study.
* MEC (`mec`) exposed a reversal at a page break under two decoding settings on the same model. Treat it as a regression sample for item boundaries and method attribution. Preserve the PMLR citation, link and notice.
* The JMLR tree height study (`canopy`) was first evaluated with two decoding settings. It now tests whether a quoted label in a Chinese gloss can cause an entire caption to remain in English. Check the statistical terminology and the accuracy of the next page independently.

* Two further samples were selected at `18856084` before translating either. The Findings of EMNLP 2023 paper (`graph`) has publication number one plus that hexadecimal ID modulo 1,000. The first research article in volume 18 of The Cryosphere (`glaciers`) tests an unfamiliar layout and scientific domain. Freeze a single candidate for both first runs. Record findings against the questions below before using either output for development.

Keep the original credits and file hashes. Never send these review questions to the model. Once a result informs a change, retain the case for regression and select new material for independent evaluation.

With the Linux engine assets available, run each model into a fresh directory. Each run uses one local model process and a separate service session for each PDF. The scripts download pinned test binaries and weights.

~~~sh
.venv/bin/python -m scripts.live_regression "$HOME/papers-study/qwen" --engine qwen3 --sample holdout
.venv/bin/python -m scripts.live_regression "$HOME/papers-study/gemma" --engine gemma4 --sample holdout
~~~

Before seeing translations, record the evidence to inspect in both files. Keep translation review separate from timing and coverage.

| Case | Physical page | Check in the source and each translated edition |
| --- | --- | --- |
| Segmented regression | 1 | Three breakpoints in simulated data, test for at least one breakpoint, and the strict inequality for the p-value. Check the separate license column. |
| Segmented regression | 2 | First slope and change of slope, noise and step function, nonlinear problem and linear approximation. Check both equations, the plot and its caption. |
| Segmented regression | 3–4 | Check every item in Features against its own printed bullet, especially the first two. Verify bootstrap restarts to escape local optima, minimization of the information criterion with a complexity penalty, and intact links and references. |
| Model ensembles | 1–2 | Which model assigns low perplexity to which data, normalization, sign of the combination, and the distinction between parameters and tokens. |
| Model ensembles | 3 | Match both recall improvements to their respective cutoffs, comparator and table rows. |
| Model ensembles | 4–6 | Processing times, total and additional costs, recall, example text, stated limitations and citations. |
| Network Lasso | 2–3 | Follow the objective, index sets, graph weights and equality constraints. Compare sufficient conditions, recovery claims and the distinction between local and global optima. |
| Network Lasso | 4 | Check both panels and their labels, proposition and theorem references, norms and the direction of the final inequality. Output page 3 must map to source page 4. |
| IndicIRSuite | 1–3 | Check the dataset size and language counts, translation and indexing stages, training objective, negative examples, hardware and throughput units. |
| IndicIRSuite | 4–5 | Compare each table header, language, system, score, cutoff and split against the narrative. Distinguish zero-shot results from fine-tuning. |
| IndicIRSuite | 6–9 | Inspect the ethics statement, references, links and the language examples in the figures. Compare the captions, the example text and all figure boundaries. |
| CausalQueries | 3 | Check the three object types, order of model operations, prior versus posterior, R prompts, assignment and graph arrows. Follow the full effect, joint conditioning and instrument inequality through both editions. |
| CausalQueries | 4 | Locate each of ATE, PoC and LATE in Table 1. Verify the means 0.55, 0.63 and 0.70, interval endpoints, and the different plot order. Compare the multiline pipeline, its continuation operators, and the computational caveat. |
| CausalQueries | 5 | Inspect each package's language, distribution channel and wrapped scope bullets in the comparison table. Check the source page number and links. |
| Spatial modelling | 1–2 | Check the spline construction, units, the 1991–2006 study period and the distinction between a trend and an explanation. |
| Spatial modelling | 3–4 | Compare both map and trend panels, the four combinations of settings and their two scores. Check the sign, standard error and significance column for every coefficient. |
| Spatial modelling | 5–6 | Follow the time axis and intervals, the limits on the preferred fit and the map labels. Check citations, compound page labels and the last references. |
| Annual cycles | 2 | Check independence between the two series versus dependence within each. Verify the roles of deterministic forcing and covariance, starred parameters and both VARX equations. |
| Annual cycles | 3 | Check exclusion of the intercept from the null hypothesis, cycle forcing versus response, and the order of the three tests with the stopping rule. Match equations 3 and 4 with the text across columns. |
| Annual cycles | 4 | Inspect all four hypothesis rows, the final two parameter columns, and equations 5–7 including labels and transposes. A term explaining 90% can be insignificant while one explaining only 5% can be significant. Check both qualifications, the link targets and the start of section 3. |
| UMAP | 1–2 | Check the speed comparison against most implementations, partially labelled data, transformation of unseen samples, publication dates and sidebar links. Follow references onto the last page. |
| BitNet | 13–14 | Match the bit widths, activation range and training token count. Read each speed and GPU memory ratio against the correct model size and baseline. Check dataset names at line breaks, footnotes, per-head quantization and both KV cache results. In Table 6 read through the hanging indent. The caption must express one lossless operation, the bit width and when it applies, with a consistent type size across lines. |
| WEFE | 3–4 | Distinguish target and attribute sets, learning a transformation and applying it, and the two word lists. Compare the six metrics in the prose with seven in the source table. Preserve that discrepancy. Verify its caption, the three competitors and the limitations of query-only input. |
| UltraSparseBERT | 4 | Check the pseudocode, conditionals and unavailable primitives. Identify the fastest native FF baseline for each of the reported CPU and GPU speedups. Match the processors, libraries, timing statistic and variation to their tests. |
| EfficientNet | 6 | Check the full note under the table, including which models the authors excluded. Distinguish the learning-rate decay factor from the interval in epochs. Match the parameter and FLOPS reductions to the correct comparator. |
| EfficientNet | 7 | Verify the CPU setup, batch size and averaging period. Identify each latency comparison, its baseline and its model variant. Check the transfer datasets against the source. |
| MEC | 7–8 | Read Figure 4's discussion across the page turn. Compare the printed bullets, CPU speedups and their baselines. Identify which GPU method has the least overhead and which incurs a large overhead. Confirm the scope of the percentage in (f), the count of layers in (c) and the exact code identifiers. Inspect both PDFs for missing prose and broken item boundaries. |
| Tree canopy height | 18 | Read the full table caption. Locate the initialization labels, ten training runs, standard deviations across runs and two standard errors for ties. Check which layers were tuned. |
| Tree canopy height | 19 | Bind each improvement in metres to the correct metric, percentage and comparison group. Separate the comparison against the best global product from the one against the best locally fine-tuned model. |
| Grenade | 6 | Check the legend, symbols and exceptions for Table 2. Read the clustering scores in Table 3. How does the gap to GIANT and GLEM change with the number of labels? Distinguish node classification from clustering. |
| Grenade | 7 | Trace the cluster label assignment across pages. Which method is excluded and why? Verify Table 4's scores, one or two positives against 1,000 negatives per query, and what MRR measures. |
| Rock glaciers | 6 | Identify the eastern exception, then match the two altitude differences to the correct activity classes. Inspect the figure labels, comparison group and approximation signs. |
| Rock glaciers | 7–8 | Match each region's share to its volume range and unit. Read both estimates across the page turn. Verify which method gives a ratio of 1.1 to 1, and which type of glacier has 1.69 times as much water in the other comparison. Check the uncertainty and the table notes. |

The worker typesets one translation and restores its font maps and layout before assembly. The left side of a spread uses the original selected pages, including their own fonts. The right side uses the same corrected vector pages as the standalone edition. Link regions, destinations, bookmarks and colour profiles are restored on the finished sheets. A bilingual-only request discards the working translation before delivery. If the engine cannot merge a long document, recovery requires one translation per consecutive part and the ordinary output checks.

Check the text, rendered figures, math and working link destinations at reading size. `paper.json` counts characters and links on the translated side of each spread. `page-checks.json` compares each half with the corresponding publisher or monolingual page. Live studies and offline replay require the whole requested page range, matching dimensions, visible content and matching words with their boundaries.

Both halves are rendered separately in RGB at 144 dpi without annotations. Each pixel contributes the largest absolute difference among its three channels. For raster rounding the maximum must stay below 16 on a scale of 255 and the sum across a half-page below 255. Inspect even a small difference in context. This detects a missing plot even when text survives. It cannot detect a shared error in both translated editions or verify a link destination.

The separate `navigation` check uses the displayed page coordinates after crop, rotation and scaling. It compares supported web links and in-range jumps on the original half to the publisher's page. It compares internal links on the translated half to the standalone edition, including the destination half at the width of the target page. The click rectangles and landing points must agree within 0.02 pt. Both outlines must preserve the publisher's titles and positions for the selection. Counts in `excluded_source` include links outside the selected range.

A visible web address must still be linked. A label with no printed URL may stay clickable only in the standalone translation. The check reports such omissions as `unmirrored_labels` and rejects URLs absent from the source half. The original side's `outside_selection` count identifies jumps to pages omitted by the requested range.

The `destinations` check compares the standalone translation directly with the publisher. Count distinct web addresses and page landing points on each page, so wrapping one citation across several lines does not multiply its weight. A citation can move to the edge of an adjacent page when the sentence crosses a page break. One landing point cannot account for citations on both pages. An unexpected destination fails the study even when both translations agree. A missing destination requires a `review` receipt with a link warning for the corresponding source and output page. This records a known loss. Inspect it before accepting the translation. A swapped label or a missing occurrence of a repeated destination on one page can still escape this check. Follow those references manually.

If unchanged strokes or chart fills shift by a single channel value, check the document colour profile as well as the page drawing commands. Page extraction and both editions retain one embedded ICC output intent with a matching Gray, RGB or CMYK profile up to 8 MiB. The worker reconstructs only the standard purpose and colour stream, leaving printer metadata and other PDF object references behind. External, ambiguous and malformed profiles are unsupported. Retaining an output profile does not certify PDF/A or print conformance.

Compare `usage` and elapsed seconds in each receipt, together with completed calls by purpose in `checkpoint.json`. A repair is a new generation and may occur with zero transport retries. Keep different machines, cache states and replay timings separate. Record the reviewer type and disagreements. A single fresh run per cell is descriptive evidence only.

When a layout callback revisits a failed paragraph, the worker remembers the last 128 sentence repairs within that document. Two completed answers rejected on content exhaust the same repair, including its feedback attempt. A different glossary, neighbouring text, layout or formula can change the request. A fresh draft can still pass independently. Overlapping requests, eviction and a new worker can produce repeats. The record contains no rejected text and does not affect provider or billing error handling.

To compare repair policies offline, replay both against the same original and checkpoint. Check request identity including system instructions, output mode and occurrence, then compare coverage, rendered pages, text positions and links in both editions. Separate any differences also seen between unchanged replays. A saved reply can establish what was lost by omitting a call on that run. It cannot establish the outcome or cost of a fresh generation.

`usage-by-purpose.json` groups newly dispatched PDF requests by purpose. Each metered attempt, including a length stop and any subsequent larger request, counts separately. Times run from budget reservation to settlement, including transport backoff. They overlap for concurrent requests, so use the job receipt for wall time. A token count sums only the reported values and stays null if none were reported. Check the unreported count before drawing cost conclusions. Successful studies reconcile both token columns and request counts with the task receipt. Reused replies, earlier attempts from a resumed directory and separate summary jobs are excluded.

`max_request_tokens` is the largest sum of prompt and completion tokens reported together for one dispatch in that group. Incomplete pairs never contribute to that peak. Use the measured peak as a lower bound when sizing the context. Leave room for longer inputs, different tokenizers and longer completions.

Terminology requests at most 60 pairs per part, limited by the remaining space and the count of recurring expressions and table labels. Even a sparse part has room for up to 12 terms from the excerpts. Complete author–year attributions, unmapped glyphs and unreadable formula slots mark gaps in the evidence. They cannot supply terms or join the words on either side. The original values remain in the PDF translation path.

Guidance and post-translation review match whole expressions, including attested regular plurals. Check a term both on its own and inside a longer phrase. A consistent rendering can still be factually wrong. For high-frequency concepts, read the original in context and check occurrences in both rendered editions. Independent reverse translations can suggest examples to inspect. Synonyms and broader terms make a string comparison insufficient.

The glossary output ceiling is 4,096 tokens or the lower applicable limit. A provider length stop consumes the request and any reported usage. The checkpoint records a `MODEL_OUTPUT_TRUNCATED` error for that glossary instead of partial terms. Replay keeps earlier terms, raises `terminology_incomplete` for review and skips a second call. Timeouts, refusals, transport failures and budget errors still stop the job. A length stop on prose can only use the separate metered retry rule.

When testing recovery, inject an error at a nested dispatch such as a review of reversed conditions. Assert that the short-line or sentence callback, the enclosing batch and any subsequent callback propagate the broker failure without issuing another request. Check the original token counters. The same error code can arise locally while validating a completed reply, where a bounded correction may still be appropriate.

Check each recovered value against its subject in both editions. An omitted marker may stand for a lost predicate or a complete comparison. Local restoration requires positive evidence such as the exact printed identifier or an unambiguous style boundary. Other omissions go through contextual revision and full validation. Check examples where the lost clause also needs a unit, a comparison baseline or a different word order. For format changes, verify the text inside each style run.

Compare emphasised phrases in the rendered paper with both the initial response and any revision. A restored pair of empty style markers can hide a lost qualifier, even when all numeric checks pass. Check whether the word moved outside the span before judging the meaning. A page hint must retain neither the selected words nor the surrounding private text.

For a controlled comparison, hold the first drafts fixed and measure every newly dispatched correction, including sentence fallback. Then translate unseen papers from the original PDFs without replay. Compare both editions, review reasons, requests and tokens for the same pages and provider settings. Unused replies in a historical checkpoint alone cannot establish a saving.

Check that a failed paragraph revision does not force a second translation of every sentence. Reuse is local to that recovery. It requires corresponding sentence boundaries and a content anchor in each damaged sentence. A candidate sentence must contain exactly its source markers, including at least one content anchor. It passes the same checks as a new sentence and the assembled paragraph is checked again. Move an anchor across a boundary, split a sentence, or insert an extra number to test rejection. Verify the subjects of comparisons against the rendered page even when all markers survive.

### Paired readings against source pages

For trusted, locally verified study artifacts, set the questions before reading either translation. Use the regression [questions](review-questions.json) or make a new plan of the same shape for a previously unseen paper. These questions stay outside the worker and its prompts. A reviewer needs only the `packet/` directory and `answers.json`. The coordinator keeps `key.json` private until both readings have been recorded.

~~~sh
.venv/bin/python -m scripts.review_study prepare indic "$PDF" "$FIRST" "$SECOND" \
  --questions docs/review-questions.json --output "$OUT/pair"
.venv/bin/python -m scripts.review_study report "$OUT/pair" \
  --answers "$OUT/pair/answers.json" > "$OUT/paired-reading.json"
~~~

Each pair uses one randomized order throughout the document. For each question, compare the source with A and B using the 144 dpi page images and extracted text. File numbers refer to the original physical pages even for a range. Record the source finding, an observation for each translation, and one verdict per side. Use `pass` for the specific check, `minor` for a defect that leaves the claim clear, `major` for missing or misleading content, and `uncertain` when the evidence is insufficient. Record `reviewer` as `human` or `ai` and disclose prior exposure in `previously_seen`. The counts are per dimension. An entire English paragraph may retain every number and still fail the omission check.

The tool checks source identity, page correspondence and both output digests. It rejects changed materials, incomplete forms and conflicting inference receipts. Verify the origin of the artifacts separately before opening PDFs. Rendering a packet does not test clickable links or the reader's search navigation. Inspect those in the original files with the edition checks and clients. A reading never changes the engine's `semantic_review` field. Synthetic fixtures remain in the deterministic corpus. Older real runs without a mode are reported as `legacy`. A comparison bills the new requests only. Study time and child RSS may include other papers or summaries in a grouped study. Offline replay reports no new model usage and requires a replay receipt with the two PDF digests.

### Paired regression findings

These were source-based AI readings with prior exposure. Six pairs covered 22 questions. The first four comparisons matched the exact parent checkpoint and used the same weights as that parent. The results identify defects and local changes. They do not establish an independent benchmark win.

| Original run | Comparison | Reused / new PDF requests | New tokens | Structurally verified before → after | Source observation |
| --- | --- | ---: | ---: | ---: | --- |
| 353 | Scoped repair | 62 / 11 | 13,802 | 121/121 → 121/121 | Both prints still list 42.19 EM alongside the dataset on p. 5, misassigning the 40.91 result. The extracted text agrees with the visible error. |
| 396 | Context gap check | 91 / 5 | 4,300 | 124/126 → 125/126 | The p. 4–5 explanation now distinguishes no bias from too little data. The source words are inconsistently glossed. Both readings preserve separate SGNS, GloVe and preparation times on p. 8. |
| 402 | Metrics and counts | 78 / 23 | 19,751 | 47/54 → 48/54 | The dataset construction paragraph on p. 2 is translated, but the first contribution and the language-specific comparison on p. 5 remain English. |
| 407 | List labels and names | 19 / 1 | 916 | 14/14 → 14/14 | The second item label is intact and the two method names appear once each. Their separator is weak, and p. 7 still repeats the evaluation label at the column change. |
| 408 | Offline replay | 11 / 0 | 0 | 22/25 → 25/25 | The plastic model's thickness is correctly translated. The altitude relation still needs review as described below. |

Two additional fresh runs on IndicIRSuite used Qwen3-4B (405, 103 requests, 120,502 tokens, 47/54) and Gemma 4 E4B (414, 67 requests, 80,654 tokens, 51/54). Both reproduce the scaled passage, query and triplet counts. The second translates both contribution bullets on p. 2. Both leave the p. 5 ranking and correlations in English. The engine revision also changed between these runs, so the difference cannot be attributed to the model alone.

### Checking who owns a score

For a coordinated list of scores on a shared metric, record which method, setting and split each score belongs to. Check the preceding sentence, any explicit table entry and the translated pronouns. A `result_assignment` finding means that the source did not give each score its own identifiable setting. It locates uncertainty even when the printed values are intact. The field or page stays in coverage, and this check issues no inference requests.

The second strategy on p. 5 of the article regression scores 40.91 EM on NQ-TABLES. The ablation using only answer generator confidence scores 42.19 EM, consistent with the preceding comparison. A Qwen3.5-4B CPU probe with the preceding score linked as context kept both numbers, their order and the dataset. Its translation used “后者” to attach both to the ablation. Check for that failure separately from the earlier substitution of a score for a dataset in run 353. Neither source context nor a successful check of metric order establishes method ownership.

### First readings of the graph and rock glacier samples

Both runs generated new replies with Qwen3.5-4B-Q4_K_M, llama.cpp b13852, four threads and two 16,384-token slots. The study SHA-256 was `ea3a00d54edba8dbc86659647089002c6035253e5fe49d3f6f3b314acecdbd28` in both receipts. Neither run reused replies, truncated context or stopped at the output limit. Each sample has one observation on a hosted runner. The times include the study, the memory figure is maximum child RSS, and no monetary rate was supplied.

| Run | Pages | Required units verified | Requests (sentence repair) | Prompt + output tokens | Seconds | KiB |
|---|---|---:|---:|---:|---:|---:|
| [407](https://github.com/Violet2726/ai-conference-papers/actions/runs/53261322170), `1e570416` | 6–7 | 14/14 | 20 (9) | 21,804 + 2,948 | 920.95 | 6,564,080 |
| [408](https://github.com/Violet2726/ai-conference-papers/actions/runs/53261588643), `e7a6d1e8` | 6–8 | 22/25 | 54 (26) | 57,246 + 6,707 | 1,531.57 | 6,615,116 |

A separate AI inspection compared the publisher text with the translated text and rendered pages against the questions above. Both receipts remain under review with `semantic_review=not_performed`. These are selective checks. Neither paper has a human adequacy rating.

* **Graph, p. 6.** Table 2 has the release stars and missing GLEM results, with their explanation intact. Table 3 reports clustering. More labels narrow the gap while Grenade retains its advantage. However, the second list marker lost its parentheses and both comparison methods appear twice. The duplicate names are visible on the page.
* **Graph, p. 7.** The majority-label rule moved to the end of p. 6, intact. GLEM needs labels during representation learning and is excluded from clustering. The ten runs, Table 4 values and provenance symbols, one or two positives against 1,000 negatives per query, MRR definition and at least 4% improvement survive. The evaluation phrase repeats a word across columns.
* **Rock glaciers, p. 6.** The higher proportion of relict forms in the east survives. The active versus transitional and relict differences (about 76 and 195 m) remain in English. The percent sign after 26 wraps to another line. The exponent in the total area reads as an inline digit.
* **Rock glaciers, pp. 7–8.** The central, western and eastern shares and ranges (about 80%, 2.78–4.17 km³, 9%, 0.31–0.46 km³, about 11%, 0.37–0.55 km³) remain in English. So do the weighted 1.1 to 1 comparison and the plastic model's 16.40 ± 3.4 m. The sentence switches languages at the page boundary. Its conclusion correctly assigns about 1.69 times the rock glacier water equivalent to glaciers. Table 4 retains the concentrations and regional data, but the caption loses the qualifier “ice”. The translation reproduces the unusual within/between degrees of freedom printed on p. 8. The journal name in the footer changed.

All five pages had zero differing pixels in each comparison at 144 dpi. Six in-range graph links matched on each side. Sixteen source links were outside the selection. The glacier pages had no link annotations. Per-page multisets of unsigned numeric strings, allowing whitespace before %, matched in both samples. That check cannot verify signs, exponents, regional assignments or whether any prose was translated. Reuse these cases for regression once they guide changes.

### Glacier follow-up with frozen responses

After the first reading, normalizing detached rate units on both sides of the comparison let the renderer finish with 11 exact request matches from run 408, leaving 43 responses unused. There was no model endpoint. The three missing paragraphs now render in Chinese and coverage reads 25/25. This replay cannot establish savings on new inference or model stability.

The weighted ratio, the plastic model's thickness, the 11.96 m difference and the direction of the 1.69 ratio survive. The western 9% is phrased ambiguously. Most importantly, two distinct differences on p. 6 became one interval, “高出∼76 至∼195米”. Both numbers survived as formula glyphs. An automated review cue now locates that discrepancy on source p. 6 (output p. 1) without changing the translation, inferring an owner, or requesting another completion. The 4800–5400 m interval in the same paragraph is legitimate. With and without the cue, the two PDFs have identical text and pixels at 144 dpi. This translation still fails the altitude comparison on that page.

### Offline replay of public responses

Download a trusted `public-model-evaluation` artifact and verify its archive digest against the Actions record. Obtain the corresponding publisher PDF separately. Use a fresh output path.

~~~sh
.venv/bin/python -m scripts.replay_benchmark --paper range --artifact "$ARTIFACT" \
  --pdf "$PDF" --assets "$SCISVC_TEST_ASSETS" --bwrap "$SCISVC_TEST_BWRAP" \
  --output "$OUT/replay"
~~~

Use `article`, `range` or `statistics` for reader studies. For a grouped run use its individual subdirectory and the case name from the public evaluation set. The isolated renderer runs all parsing, translation checks and layout steps. It has no model endpoint. A request missing from the checkpoint stops the replay. Changes in batching or repairs can leave unused replies, so compare the per-page outputs and the recorded reuse counts. The report is named `replay.json` to keep it separate from a live receipt. Even an identical rendering requires independent semantic review.

## Visual checks on translated pages

Check short structural headings against the printed row. The renderer and inspector use the same exact labels, including single-character translations. Numbering, formula slots, punctuation and style runs stay in their original positions. A label with descriptive prose still requires translation. Inspect actual pixels and text when a coverage change claims to fix only the verdict.

The worker counts visible Greek letters and non-ASCII mathematical operators in formula fonts on each source page. If a translated panel has fewer copies of a symbol, the review links to that page. Counts cannot prove order, attachment to the right base, or the meaning of a formula. Check a repeated variable both in the paragraph and in the next display, including the first and last characters of each wrapped line. An unrecognised font, an outline or an image may be outside this check.

Some single-byte Type 1 fonts assign a mathematical glyph to a control or space code. Without a Unicode map the paragraph parser can discard it. For an observed symbol, the worker tests the font in a disposable document handle and supplies a temporary mapping to the engine. The output must restore the previous font mappings, including shared ones. When changing this path, compare the extracted symbols and rendered glyphs in both editions.

Compare the source, translated page and both halves of the bilingual output at reading size. Check an algorithm's identifiers, aligned comments and line numbers together. In a measurement grid, compare row and column order, metric names, units, decimal points and emphasised scores. The renderer can preserve the numeric grid while translating its caption. A retained label can still require interpretation.

Where a caption defines the fields of an experimental prompt, compare the field names in the caption with the body. Original examples can include intentional translation errors. Verify those examples against the source in both PDFs. For a long text cell, follow one answer through every printed line and check where the next row begins. A footnote link can remain clickable even if the verb next to it is missing. Check both sides of the link. Compare every dot in grouped identifiers and calls to numbered sections across page breaks. Look for a directional claim in which a response falls as another quantity rises. The relation must survive even if the translation reverses the order of the variables. Read a wrapped equation with the preceding noun phrase and the following operand. When an exponent or overprint is in doubt, compare the visible glyph, the searchable text and the same expression on the source half of the bilingual page.

For aligned examples marked as correct or incorrect, compare the actual words under the line and through the strike in each output. Include a control with only underlines. Check that printed examples stay in their original language while their surrounding explanation is translated.

For a statement broken by a matrix, read the introductory phrase, the expression and the predicate as a single sentence. Confirm that a moved citation opens the same reference from the translated half. A nearby repeated author or formula number is not sufficient evidence for a jump. Check both repeated references and the link target on a neighbouring page. In the text layer, independently compare a short indexed variable with the same letters printed as a word.

A column of plots and the descriptions beside them may be detected together. Verify the uninterrupted table edges and one-to-one alignment of descriptions with images. A hanging mark outside an isolated text cell can be fitted with its formula strokes as one unit when both page frames agree. The worker discards the change if text, neighbouring operations or link positions differ. In a mathematical algorithm, check the two branches separately and verify the operands below every fraction bar.

A thin separator can land across text after reflow. The worker moves an isolated source stroke only into a measured neighbouring gap. It checks the ordered text, links and rendered page outside the two stroke locations. An unverified adjustment is discarded. Check any reported overlap on the downloaded page, including near footnotes. Pixel checks at one scale cannot guarantee correctness in every viewer.

For a heading or note immediately below a table rule, compare the **painted edge** with the top of the glyphs at 144 and 288 dpi. A single translated line can move down if the original contains the same rule and one matching baseline with visible clearance. The worker checks the space below it, including vertical text, graphics and links. Where the evidence is ambiguous, leave the line in place. Compare text selection, link targets and the rest of each page in both editions.

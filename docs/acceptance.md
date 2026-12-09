# Acceptance and performance record

Recorded 2026-12-09. Evidence is separated into deterministic service behavior, real PDF engine behavior, fixed-reference translation through the production adapter, and actual-model semantic translation. The checked-in reference text is deterministic test data and has not been independently reviewed by a human translator.

## Environment and deterministic checks

- Windows 11 x64, Python 3.12, BabelDOC 0.8.1, 16 logical CPUs; Chrome 159 is available through Playwright.
- Poppler (`pdftoppm`, `pdfinfo`) and PyMuPDF are available. `pdfjs-dist` is not installed in this checkout.
- Local deterministic suite: **74 passed, 1 deselected**. The separate pinned-source run passed: **1 passed, 74 deselected**.
- Ruff check/format and `git diff --check` passed after the current changes.
- Docker CLI is unavailable on this Windows host; the branch's Compose workflow is checked remotely after the final push.

The local OpenAI-compatible endpoint returns only fixed reference strings. An unknown passage is an error; no repeated or generated placeholder text can pass the formal coverage path. It is a controlled protocol/reference endpoint, not a genuine model or a human-reviewed translation source.

## Latest product integration run

The built frontend `dist/` contains 89 runtime files and was served directly for Chrome 159 acceptance. The full-corpus browser run used the pinned 97,155-paper catalog (42 shards): first readable results appeared in 1.01 s, all shards loaded in 10.29 s, median measured query response was 184 ms, the 500-item reading list completed in 1.13 s, maximum long task was 146 ms, and interaction layout shift was zero. Search, filters, reader, comparison, export, mobile layout, keyboard controls, recovery paths, and large-list behavior passed against the packaged artifact.

The same `dist/` was exercised with a local Services API and a local fixed-reference OpenAI-compatible endpoint: reader paper selection, service authentication, provider check, title/abstract translation, idempotent PDF upload, the production Worker and BabelDOC engine, both PDF downloads, task recovery after reload, and credential clearing all passed in Chrome with no page errors. Advanced request and cost controls are collapsed until requested, and the title/abstract trial is hidden for upload-only sessions. A Chrome 159 headless run then opened the public Vercel production origin and connected to `127.0.0.1:8000`; capabilities, readiness, authenticated session, and recent tasks all succeeded without CORS or CSP errors. The Permissions API still reported `local-network-access: prompt`, but this headless run did not display the browser permission prompt, so the visible grant/deny flow remains unverified and no permission was granted. An explicit CORS preflight test confirms the production Vercel origin is allowed while an unlisted origin receives no `Access-Control-Allow-Origin`. The PDF UI run used a generated one-page CC BY test excerpt and fixed reference strings; it does not establish publisher-original full-paper translation or model quality. The actual pinned publisher PDF is separately fetched by the `real_source` test, which confirms source resolution and rejects echoed source text.

## Production adapter and fixed reference excerpts

`uv run python scripts/reference_api_acceptance.py --output-dir <empty-directory>` uploads one-page excerpt specimens for two appropriately licensed papers and runs the real authenticated API, `ModelGateway`, `BoundedOpenAITranslator`, Worker subprocess, BabelDOC parser/typesetter, and both PDF outputs. The excerpt PDFs are reconstructed from public bibliographic metadata and abstracts; they are not the publisher's original page layouts or full translations. The fixed Chinese strings are not independently human-reviewed, so this run verifies service integration and rendering mechanics only. Each visible PDF retains the citation, license notice, and a clickable source link.

| Fixed reference excerpt | Worker processing | Calls / reference profile | Worker-tree peak RSS | Coverage |
|---|---:|---:|---:|---:|
| ICML 2025, PMLR 267, `icml-2025-x5RQnF7Vw9` | 8.70 s | 2: glossary + one paragraph batch | 1.00 GB | 1/1 page |
| ACL 2024 Findings, `2024.findings-acl.488` | 8.58 s | 3: glossary + two paragraph batches | 1.01 GB | 1/1 page |

Both passed paragraph coverage with zero provider failures, zero translated-paragraph fallback calls, no visible translation label, searchable text, and the source URL clickable in both PDFs. The local fixture sets a high RPM ceiling to isolate adapter/engine work; production defaults remain 60 RPM. Each had two BabelDOC passthrough flags for preserved author/copyright rows, with no additional provider request. The local endpoint reported synthetic token counts, and no cost estimate is claimed. The acceptance output was opened and rendered with both PyMuPDF and Poppler. These fixed references are not an independent human translation review or a general semantic quality result.

The original-page sample remains available with `uv run python scripts/reference_layout_acceptance.py --output-dir <empty-directory>`. It rendered pages 1–2 of the real PMLR ICML paper in 16.27 s with 1,164 MiB reported peak memory. The fixed title/abstract strings are not independently human-reviewed; the check confirms the original dual-column body, equations, citations, author block, copyright statement, CJK fonts, selection/search, and page numbering remain visible. Visual inspection found a small gap between the two Chinese title fragments at the source line break. The direct translator bypasses the production adapter; the excerpt API tests above cover that separate boundary.

Sources and license terms: [PMLR paper](https://proceedings.mlr.press/v267/pituk25a.html), [PMLR publication agreement](https://proceedings.mlr.press/pmlr-license-agreement.html), [ACL Anthology paper](https://aclanthology.org/2024.findings-acl.488/), [ACL copyright/license policy](https://aclanthology.org/faq/copyright/).

## Real main-snapshot PDF performance

`uv run python scripts/performance_acceptance.py --output-dir <empty-directory>` profiles the pinned 39-page ICML PDF from main. The script verifies the manifest/shard hashes, measures cold and same-shard warm metadata lookup, downloads the PDF, and runs parse-only reconstruction in a separate Worker. It makes no model calls and does not evaluate translation.

Latest run: 5.91 MB input, 39 output pages, 6.89 MB output, **13.58 s Worker wall**, **14.70 s process-tree CPU**, and **862 MB peak process-tree RSS**. The ONNX layout model initialized in 0.46 s. BabelDOC reported 9.29 s engine wall; its stages included 1.39 s parse/IR and 2.46 s drawing-instruction generation. A second parse-only pass with OpenCV capped at one thread took 13.75 s, 15.13 CPU seconds, and similar memory. There is no measured benefit to changing the default 16-thread setting. The upstream CPU path remains in place; no local Rust/PyO3 replacement or unverified GPU backend was introduced.

In the same run, resolving the first paper required 3.03 s for the pinned manifest and shard; a second paper in that shard resolved from the 64 MiB hash-keyed cache in 0.34 s. Downloading the PDF took 4.59 s. These network measurements vary by run and publisher latency.

A controlled gateway scheduler probe with a 150 ms local endpoint compared four requests: max parallelism 1 took 0.70 s; max parallelism 2 took 0.36 s and observed two in-flight requests. A separate 60 RPM probe took 1.15 s for two requests, including 0.86 s rate wait. This isolates the gate and does not predict a paid provider's network or generation latency.

## What happened to the old 275-call / 50-fallback run

The earlier 39-page “full translation” was run against repeated Chinese placeholder output, not an authorized model. It produced 275 requests in 137.78 s and 50 fallback records; those counts are not a real model performance or error rate. The saved report has only the set of fallback categories, not per-category counts, so its exact historical split cannot be reconstructed. Source inspection showed two concrete causes: the placeholder fixture's short synthetic outputs can trigger the Rust batcher's length-ratio fallback, and BabelDOC 0.8.1's Python bridge calls `interpret_response(..., false)`, so identical author/legal passthrough text is still marked as an upstream fallback. The latter caused two passthrough flags in each fixed-reference excerpt; the service now recognizes them and returns the source directly in the fallback callback, so they make **zero extra model requests**. Current metrics separate `preserved_source_fallbacks`, translated-paragraph fallbacks, and model calls by kind.

The `qps=1` setting was not a real service limit: BabelDOC's CLI sets its process-global limiter, but `async_translate(config)` does not. The service used the limiter's default instead. A single `ModelGateway` now applies caller-supplied RPM, optional conservative TPM, parallelism, budget reservation, usage, error classification, and latency across term extraction, paragraph batches, repairs, and fallbacks. Defaults are 60 RPM and one concurrent request. The unused `disable_same_text_fallback` setting has been removed. See [upstream translator](https://github.com/funstory-ai/BabelDOC/blob/v0.8.1/babeldoc/translator/translator.py), [upstream CLI](https://github.com/funstory-ai/BabelDOC/blob/v0.8.1/babeldoc/main.py), and [Rust bridge](https://github.com/funstory-ai/BabelDOC/blob/v0.8.1/rust/py_bridge/src/translation/llm_only.rs).

The batcher's 0.8.1 limits remain fixed at 200 source tokens or five paragraphs. They were not increased without an actual model and provider limits to prove cost and quality effects.

## PDF links, renderers, and current limitation

For the 39-page PMLR PDF, PyMuPDF found 458 source link annotations: four HTTP(S) links and 454 internal named cross-references. External links are now associated one-to-one from source page positions and geometry to output anchors; duplicate anchor text cannot broadcast one URL to every match, and existing conflicting annotations are preserved rather than overwritten. Unmatched, ambiguous, conflicting, and internal destinations remain explicitly reported in `metrics.hyperlinks` and `pdf_links_not_fully_preserved`. The earlier per-link full-page text-search experiment raised artifact-validation time from about 1.7 s to 46.6 s and remains removed; the current path uses source geometry and does not repeat that scan. Visible citation text and numbering remain, but internal click targets are not restored.

The earlier Poppler title omission did not reproduce: the latest real-source parse-only output displays the title in both PyMuPDF and Poppler, and both extract searchable text. Chrome/PDF.js were unavailable for this run. The generated fixed-reference output PDFs and PNGs are outside Git; the command above regenerates them.

## Genuine model quality

Not completed. No authorized external model or available local model was present. The checked-in fixed references are not independently human-reviewed; they verify exact strings, protocol handling, and typography mechanics only. They do not establish full-paper fidelity, terminology consistency, repair efficacy, or provider-reported cost. Full-paper semantic acceptance remains pending both independent human review and an authorized model credential.

## Data contract audit

The main manifest contains 42 shards totaling 188,255,433 bytes and 97,155 records. Each shard's SHA-256 was checked against the immutable manifest. The audit found 57 valid IDs whose OpenReview suffix starts with `-` or `_`, plus long CVPR/ICCV title slugs; the maximum observed ID length is 152 characters and the maximum suffix is 142. The broadened schema matched all 97,155 records with no other character or structure exceptions. `PaperCatalog` caches hash-verified raw shards and ID offsets in a bounded 64 MiB LRU keyed by snapshot and shard digest, caps each cached ID index at 100,000 rows, and a regression verifies two IDs in one shard trigger one shard download.

The frontend revision `a54803bba32eff0c5230cb953b3340271b71ea9a` and services snapshot `a54803bba32eff0c5230cb953b3340271b71ea9a` still share manifest digest `907c30c2c61aa3df3a669b078ce9e3e7c10ab637587926e617172dab97ab4d8f` and identical data trees.

## Remote CI

Commit `a4de930fbba266bcd9605837ec13434524e6ace6` passed the remote `services CI` workflow on 2026-12-08 at 11:48:36 UTC ([run 48052732314](https://github.com/Violet2726/ai-conference-papers/actions/runs/48052732314)). The workflow built the image, started the non-root/read-only Compose service, checked readiness, created a client token, and completed upload → Worker → BabelDOC → download → delete. Its deterministic reference phrases prove protocol and document processing, not actual model semantics.

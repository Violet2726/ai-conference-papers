# Acceptance record

Recorded 2026-12-08. Four evidence levels are kept separate: deterministic service/API behavior, the real PDF engine and page coverage, a manually authored reference-layout specimen, and semantic translation by an actual provider.

## Environment

- Windows 11 x64, Python 3.12.3, uv 0.9.28, BabelDOC 0.8.1.
- The pinned BabelDOC engine previously completed a 39-page parse-only run in this environment.
- No model API credentials were present and no local Ollama/LM Studio endpoint was listening. The local endpoint used below is a deterministic protocol fixture; its content is not a translation.
- The local machine has no Docker CLI. Compose must be validated by the remote `services` CI run.

## Deterministic service and PDF engine

Last local checks:

- `uv lock --check`: passed, 91 resolved packages.
- `uv run ruff check .`: passed.
- `uv run pytest -q -m "not real_source"`: 36 passed.
- `uv run python -m build`: sdist and wheel built successfully.
- `scripts/container_acceptance.py` against a local `uvicorn` process: upload → Worker → BabelDOC → both PDF downloads → delete passed; 2 fixture model calls and 610,979 output bytes. This validates the acceptance client, not the Docker runtime.
- The deterministic end-to-end suite exercises API auth, provider check, title/abstract JSON, uploads, paper selection, idempotency, task polling, real BabelDOC translation/typesetting, both PDFs, download, expiry, delete, damaged PDF, and resource admission. The paper fixture uses a pinned manifest shape and OpenReview URL with query parameters through the actual catalog/downloader code.
- The page-preview-to-full regression reuses the same retained upload ID without another upload. The preview skips automatic glossary extraction, the full task rebuilds its glossary and translates its requested pages again, and the client resubmits its ephemeral BYOK provider configuration. The full task reports its own usage; no cross-task text cache is used.
- A separate real-source run downloads the ICML 2025 paper `icml-2025-x5RQnF7Vw9` from the actual pinned main snapshot, then submits pages 1–2 through the API and Worker. The source PDF SHA-256 is `1534e26ef8f2c9b04313976971c1a208be792252891868792204b724af99f04a`; the original has 39 pages. The task produced structurally valid two-page bilingual and monolingual PDFs.

The real-source page-preview run used a **local controlled protocol fixture** that returns deterministic Chinese placeholder text while preserving protected markers. It exercises the request, placeholder, budget, parser, PDF-layout, output, and download paths without paid API calls. It is not a semantic translation. The latest two-page preview took 14.016 seconds, peaked at 1,195,413,504 bytes (about 1.11 GiB), used 14 local protocol requests, and produced 1,639,653 output bytes. It tracked both requested pages and reported `translation_coverage_status: passed`; automatic glossary extraction was skipped for the page-range preview, and four recovered BabelDOC per-paragraph fallbacks remain visible in `quality_flags`/metrics. Fixture token counts are local synthetic counts, not provider usage or a cost estimate.

A second real-source run translated all 39 pages of the same paper through two BabelDOC split parts. It passed 39/39 page tracking and paragraph coverage with 275 local protocol requests, 137.781 seconds processing time, 1,320,009,728 bytes peak Worker RSS (about 1.23 GiB), and 21,540,662 output bytes. Fifty upstream per-paragraph fallbacks were recovered and surfaced as a quality flag. The repeated-placeholder PDF is not a usable translation and was not used to assess layout. This run verifies the long-document split/merge and tracking path only; its locally reported token counts are synthetic. The first full-document run failed on page 14 because an echo detector counted HTML style/id tags as source words; the detector now strips presentation tags and code before comparing English text, and the 39-page rerun passes.

Both protocol-fixture output PDFs were opened and visually inspected. Their text is visibly not a usable translation: the mono output contains repeated placeholder phrases and English passages. This is test-protocol output and is not used to judge layout or translation quality. It is not included in Git.

`scisvc engine-smoke` now succeeds on the same 39-page PDF in parse-only mode: 39 output pages, 10.922 seconds, and 790,806,528 bytes peak memory. A regression test also runs parse-only on an English-only PDF, proving that translation coverage is not checked in parse-only mode. Poppler did not paint the original title on the parse-only output, while PyMuPDF rendered it and both readers extracted the title text; the actual translated reference specimen below renders its Chinese title with Poppler. Keep this renderer difference under review.

## Manual reference layout specimen

The repeatable command is `uv run python scripts/reference_layout_acceptance.py --output-dir <empty-directory>`. It downloads the CC BY 4.0 ICML 2025 PMLR paper `icml-2025-x5RQnF7Vw9` (source SHA-256 above), uses manually authored reference translations for the title, abstract heading, and complete abstract, and runs BabelDOC 0.8.1 without any provider call. The fixture includes the required paper citation and source link; PMLR's publication agreement grants CC BY 4.0 and requires attribution to the proceedings and a PMLR link ([paper](https://proceedings.mlr.press/v267/pituk25a.html), [license agreement](https://proceedings.mlr.press/pmlr-license-agreement.html)).

The two-page mono and bilingual PDFs were rendered and visually inspected. The latest run took 12.532 seconds and BabelDOC reported 1,157.96 MiB peak memory with zero provider calls. The Chinese title and abstract use embedded CJK fonts, wrap legibly in the source columns, and have no added translation label or watermark. Author names, affiliation, original copyright statement, body layout, inline references, page numbering, and page 2 equations remain visible. The reference text is selectable/searchable. The selected pages contain no hyperlinks, so link preservation was not measured. This is a typography specimen only: all body passages outside the manually translated title/abstract scope remain unchanged English; it is not a full translation. The PDFs and PNG previews are generated outside Git.

## Real provider and semantic quality

Not completed. No authorized real model endpoint or local model was available. The reference specimen's title and abstract are manually authored and do not verify an LLM. There is no evidence yet for real-model provider compatibility, full-paper faithful prose, term consistency, real provider token counts/cost, or semantic repair effectiveness. No fake score or translation-quality pass is claimed.

Run `scripts/real_translation_acceptance.py` in a controlled environment with an authorized endpoint and client token. It checks a live provider request, submits a real main-snapshot paper, polls the task, and downloads both outputs. Review the resulting pages for negation, uncertainty, formulas, units, references, tables, figures, captions, reading order, and terminology. The script records provider-reported usage only; requests with no response remain unreported.

## Remaining deployment evidence

- Docker Compose was not runnable on the local Windows host because Docker CLI is absent.
- Remote `services` CI run [#22 for commit `ed730f2`](https://github.com/Violet2726/ai-conference-papers/actions/runs/48026881444) passed on 2026-12-08 in 2m33s. Ruff, formatting, deterministic API/lifecycle/real-PDF-engine tests, package builds, and the locked Compose service step all passed. Compose started the worker, waited for `/readyz`, verified UID 10001, created a client token, and ran `scripts/container_acceptance.py` through upload, BabelDOC processing, both PDF downloads, and deletion.
- This verifies the Docker/Compose startup path, first-use BabelDOC assets, non-root/read-only deployment, and a deterministic local-protocol-model PDF flow. It does not certify semantic translation quality; that remains unverified until an authorized real model is exercised.

## Snapshot consistency

The current service fetches the immutable main commit `a54803bba32eff0c5230cb953b3340271b71ea9a` with manifest digest `907c30c2c61aa3df3a669b078ce9e3e7c10ab637587926e617172dab97ab4d8f`. The frontend branch advertises revision `f5fbfbe3daa08740befdc80bea181b82a9ece580`; its manifest digest is identical and its complete `data/` tree matches current main. The API compares the digest, not commit-string equality, so it rejects a changed dataset but accepts these two exact-equivalent revisions.

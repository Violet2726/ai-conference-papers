# AI Conference Papers services

[中文](README.md) | English

An optional, self-hosted research service for on-demand paper translation through a caller-owned model endpoint and API key. It provides no platform model credits, public translation cache, or shared translation database.

## Local start

Python 3.12 and `uv` are the verified development path (install uv from its [documentation](https://docs.astral.sh/uv/getting-started/installation/)). The client token is shown only once; save it. For the full walkthrough from clone to a connected website, see the [quickstart](https://github.com/Violet2726/ai-conference-papers/blob/main/docs/quickstart.en.md#route-3-add-the-translation-service-byok).

```powershell
uv sync --locked --group dev
uv run scisvc create-client --label researcher
$env:SCISVC_CLIENT_TOKEN = "<token printed once by the command>"
uv run uvicorn scisvc.app:app --reload
```

The service supports one ASGI process per `DATA_DIR`; a process lock rejects a second instance. It binds to loopback when using the supplied Compose file. Use separate client tokens for separate researchers.

For self-hosted deployment, copy `.env.example` to `.env` and run:

```sh
docker compose up --build -d
docker compose exec services scisvc create-client --label lab-member
```

CORS allows only the hosted site (`https://ai-conference-papers-web.vercel.app`), the development-branch preview (`https://ai-conference-papers-web-git-d-8dd966-violets-projects-1e3f4f5c.vercel.app`), and `localhost:3000` by default; when connecting from a local frontend, add its origin (for example `http://127.0.0.1:8765`) to `CORS_ORIGINS` and restart. The Compose service runs as a non-root user with a read-only root filesystem, explicit CORS origins, a persistent private data volume, and memory, CPU, PID, task, and storage limits. Public multi-tenant hosting is not supported in this release.

## API

- `GET /healthz` is a liveness check. `GET /readyz` stays false until the task/cleanup loops, database, installed engine, and verified BabelDOC assets are ready.
- `GET /v1/capabilities` lists enabled features, source-data manifest identity, and limits.
- `POST /v1/providers/check` sends a real short translation request; a model list is not treated as proof of translation capability.
- `POST /v1/translations/text` translates a paper title and abstract.
- `POST /v1/uploads` accepts a PDF after the caller confirms translation rights.
- `POST /v1/translations` queues a full or page-range PDF translation from an upload or the pinned paper dataset.
- `GET /v1/translations` lists the authenticated client’s tasks. Filter by `paper_id` and use `before_created_at` and `before_id` together to read older pages. Reconnect with the same client token to recover history.
- `GET /v1/translations/{id}` reports state, progress, usage completeness, structural validation, and semantic-review status.
- `GET /v1/translations/{id}/artifacts/{kind}` downloads the bilingual or monolingual PDF.
- `POST /v1/translations/{id}/cancel` cancels queued or running work.
- `DELETE /v1/translations/{id}` removes the task and files; `DELETE /v1/uploads/{id}` removes a retained upload source.

The running service publishes its OpenAPI schema at `/openapi.json`. See the [frontend contract](docs/frontend-integration.md) for complete requests, error handling, snapshot checks, and browser-network requirements.

## Current architecture and limits

FastAPI, SQLite, private files, one database-backed admission path, one supervised task runner, and one fresh BabelDOC subprocess per PDF. The service owns auth, source selection, BYOK handling, task state, budgets, progress, and cleanup. BabelDOC 0.8.1 owns document layout and PDF reconstruction. One `ModelGateway` owns all provider requests, including the consolidated glossary, batches, targeted repairs, and fallbacks; caller-selected RPM, optional TPM, concurrency, request, token, and cost limits apply at that boundary. Metrics split request counts, token usage, latency, rate wait, and failures by call kind. The custom translator protects formula, numeric, unit, identifier, citation, URL, code, and rich-text spans and disables shared translation-text caching and SDK retries.

The process entry point in `worker.py` handles preflight, progress, and cancellation boundaries. `babeldoc_adapter.py` isolates the pinned upstream prompt/paragraph contract and translation execution; `paragraph_validation.py` holds the one paragraph check shared by execution and inspection; `output_inspection.py` owns post-run verification -- the engine tracking record and the rendered PDF (unchanged-English runs, searchable text layer, embedded CJK fonts); `content_classification.py` parses the engine row protocol and is the single authority on what each extracted row is -- retention evidence, model routing, translation requirement, and bibliography-region membership derived from document structure; `glossary.py` owns supported-term filtering and adherence measurement; `text_shape.py` holds the English shape vocabulary and surface token patterns every layer reads; `protection.py` owns the marker mechanism that hides formulas, numbers, and citations from the model and restores them verbatim; `translation_quality.py` holds the deterministic content checks shared with provider text translation. `jobs.py` remains the single task, admission, storage, and cleanup owner.

The caller supplies request, rate, prompt, completion, and optional estimated-cost budgets. A started request that times out without provider usage is reported as unreported; the service never invents zero usage. `succeeded` means the artifacts were produced and passed structural validation. Clients read quality from the top-level `quality_review` alone (present only on a `succeeded` task, `null` otherwise): `level` is `ok`, `review`, or `retained_only`, and `reasons` lists every reason to look — retained pseudocode still in English, unverified alignment, a missing or deformed identifier (arXiv number, DOI, or URL), fallback handling, incompletely preserved links — with source and output page numbers; no reason hides another. Unverified alignment reaches `reasons` only at material magnitude (at least 2.5% of a page's characters on either side, one unverified source block of at least 40 words, or at least 300 unverified characters) and then carries `unverified_block_count` and `unverified_source_char_share`; heading- or formula-fragment-sized unverified blocks stay in the metrics diagnostics and do not ask for review. `metrics.translation_coverage_status` (`passed`/`partial`; partial only when retained pseudocode remains in English) and `metrics.possible_untranslated_pages` are the service's internal coverage record, not something clients recombine. `quality_status` remains `not_semantically_verified`; users still need to check technical meaning and terminology. External HTTP(S) links are restored only when source positions map unambiguously to output anchors. Page-mapped internal links are restored in the preserved source area of bilingual PDFs when both pages are included; monolingual PDFs, out-of-range targets, and unresolved links remain reported limitations in `quality_flags`.

Paper selection requires a stable `paper_id` plus the frontend's snapshot revision and `manifest_sha256`. The service verifies the manifest digest and each data-shard hash before resolving the paper, then restricts PDF downloads to approved HTTPS publisher hosts and revalidates redirects. Uploads and paper downloads enter the same queue after resource admission.

See the [frontend integration contract](docs/frontend-integration.md), [security boundaries](docs/security.md), [operations](docs/operations.md), and [third-party notices](docs/third-party-notices.md).

## Checks

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest -q -m "not real_source"
uv run python -m build
```

The deterministic suite uses fixed reference strings and the real BabelDOC engine. These checks establish protocol, PDF-engine, and structural behavior only; they do not establish semantic translation quality. The `real_source` marker fetches a licensed paper from the pinned main snapshot and verifies source resolution and PDF processing. Use `uv run python scripts/real_translation_acceptance.py --help` for staged calls to an authorized provider; actual model quality requires a separately reviewed translation.

## License

This branch is licensed under AGPL-3.0-only because the selected PDF engine and PyMuPDF use AGPL terms. Paper content, generated outputs, fonts, and other upstream resources remain under their own licenses and rights. See [third-party notices](docs/third-party-notices.md).

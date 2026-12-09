# AI Conference Papers services

An independent, orphan-history branch for private research enhancement services. The first service translates papers on demand with a caller-owned model endpoint and API key. There are no platform model credits, public translation cache, or shared translation database.

## Local start

Python 3.12 and `uv` are the verified development path:

```powershell
uv sync --group dev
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

The Compose service runs as a non-root user with a read-only root filesystem, explicit CORS origins, a persistent private data volume, and memory, CPU, PID, task, and storage limits. Public multi-tenant hosting is not supported in this release.

## API

- `GET /healthz` is a liveness check. `GET /readyz` stays false until the task/cleanup loops, database, installed engine, and verified BabelDOC assets are ready.
- `GET /v1/capabilities` lists enabled features, source-data manifest identity, and limits.
- `POST /v1/providers/check` sends a real short translation request; a model list is not treated as proof of translation capability.
- `POST /v1/translations/text` translates a paper title and abstract.
- `POST /v1/uploads` accepts a PDF after the caller confirms translation rights.
- `POST /v1/translations` queues a full or page-range PDF translation from an upload or the pinned paper dataset.
- `GET /v1/translations/{id}` reports state, progress, usage completeness, structural validation, and semantic-review status.
- `GET /v1/translations/{id}/artifacts/{kind}` downloads the bilingual or monolingual PDF.
- `POST /v1/translations/{id}/cancel` cancels queued or running work.
- `DELETE /v1/translations/{id}` removes the task and files; `DELETE /v1/uploads/{id}` removes a retained upload source.

The running service publishes its OpenAPI schema at `/openapi.json`. See the [frontend contract](docs/frontend-integration.md) for complete requests, error handling, snapshot checks, and browser-network requirements.

## Current architecture and limits

FastAPI, SQLite, private files, one database-backed admission path, one supervised task runner, and one fresh BabelDOC subprocess per PDF. The service owns auth, source selection, BYOK handling, task state, budgets, progress, and cleanup. BabelDOC 0.8.1 owns document layout and PDF reconstruction. One `ModelGateway` owns all provider requests, including term extraction, batches, targeted repairs, and fallbacks; caller-selected RPM, optional TPM, concurrency, request, token, and cost limits apply at that boundary. Metrics split request counts, token usage, latency, rate wait, and failures by call kind. The custom translator protects formula, numeric, unit, identifier, citation, URL, code, and rich-text spans and disables shared translation-text caching and SDK retries.

The process entry point in `worker.py` handles preflight, progress, cancellation boundaries, and artifact checks. `babeldoc_adapter.py` isolates the pinned upstream prompt/paragraph/tracking contract; `translation_quality.py` holds the deterministic content checks shared with provider text translation. `jobs.py` remains the single task, admission, storage, and cleanup owner.

The caller supplies request, rate, prompt, completion, and optional estimated-cost budgets. A started request that times out without provider usage is reported as unreported; the service never invents zero usage. Every successful task has passed final-PDF validity, page mapping, bilingual original-region, embedded CJK font, searchable-text, and translation-coverage checks. `quality_status` remains `not_semantically_verified`; users still need to check technical meaning and terminology. External HTTP(S) links are restored only when source positions map unambiguously to output anchors. Ambiguous links and internal PDF cross-reference annotations remain reported limitations in `quality_flags`.

Paper selection requires a stable `paper_id` plus the frontend's snapshot revision and `manifest_sha256`. The service verifies the manifest digest and each data-shard hash before resolving the paper, then restricts PDF downloads to approved HTTPS publisher hosts and revalidates redirects. Uploads and paper downloads enter the same queue after resource admission.

See [research and upstream constraints](docs/research.md), [security boundaries](docs/security.md), [operations](docs/operations.md), [third-party notices](docs/third-party-notices.md), and the [acceptance and performance record](docs/acceptance.md).

## Checks

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest -q -m "not real_source"
uv run python -m build
```

The deterministic suite uses a local endpoint with fixed reference strings and the real BabelDOC engine. The references are not independently reviewed by a human translator and are not semantic-quality evidence. `uv run pytest -q -m real_source` fetches a licensed paper from the pinned main snapshot and verifies that echoed source is rejected. `scripts/reference_api_acceptance.py` covers two fixed-reference paper excerpts through the production adapter; `scripts/performance_acceptance.py` profiles the real 39-page parse-only path. None of these is a genuine-model semantic result; that requires an authorized model endpoint and `scripts/real_translation_acceptance.py`.

`uv run python scripts/reference_api_acceptance.py --output-dir <empty-directory>` runs two fixed CC BY 4.0 paper-excerpt references through the authenticated API, production adapter, Worker, and PDF engine. They are not independently human-reviewed. `uv run python scripts/performance_acceptance.py --output-dir <empty-directory>` profiles the real 39-page main-snapshot PDF through catalog lookup/download and parse-only reconstruction; neither script calls an external model.

## License

This branch is licensed under AGPL-3.0-only because the selected PDF engine and PyMuPDF use AGPL terms. Paper content, generated outputs, fonts, and other upstream resources remain under their own licenses and rights. See [third-party notices](docs/third-party-notices.md).

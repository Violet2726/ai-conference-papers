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

FastAPI, SQLite, private files, one database-backed admission path, one supervised task runner, and one fresh BabelDOC subprocess per PDF. The service owns auth, source selection, BYOK handling, task state, budgets, progress, and cleanup. BabelDOC 0.8.1 owns document layout and PDF reconstruction. The custom translator preserves formula, numeric, unit, identifier, citation, and rich-text placeholders; it disables the shared translation cache and unbounded provider retries.

The process entry point in `worker.py` handles preflight, progress, cancellation boundaries, and artifact checks. `babeldoc_adapter.py` isolates the pinned upstream prompt/paragraph/tracking contract; `translation_quality.py` holds the deterministic content checks shared with provider text translation. `jobs.py` remains the single task, admission, storage, and cleanup owner.

The caller supplies request, prompt, completion, and optional estimated-cost budgets. A started request that times out without provider usage is reported as unreported; the service never invents zero usage. Every successful task has passed PDF validity, requested-page-count, and tracked paragraph-coverage checks. `quality_status` remains `not_semantically_verified`; users still need to check technical meaning and terminology.

Paper selection requires a stable `paper_id` plus the frontend's snapshot revision and `manifest_sha256`. The service verifies the manifest digest and each data-shard hash before resolving the paper, then restricts PDF downloads to approved HTTPS publisher hosts and revalidates redirects. Uploads and paper downloads enter the same queue after resource admission.

See [research and upstream constraints](docs/research.md), [security boundaries](docs/security.md), [operations](docs/operations.md), [third-party notices](docs/third-party-notices.md), and the [acceptance record](docs/acceptance.md).

## Checks

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest -q -m "not real_source"
uv run python -m build
```

The deterministic suite uses a local controllable OpenAI-compatible endpoint and the real BabelDOC engine. `uv run pytest -q -m real_source` additionally fetches a licensed paper from the actual pinned main snapshot. Neither path proves real-model semantic quality; that requires an authorized model endpoint and the separate acceptance script.

## License

This branch is licensed under AGPL-3.0-only because the selected PDF engine and PyMuPDF use AGPL terms. Paper content, generated outputs, fonts, and other upstream resources remain under their own licenses and rights. See [third-party notices](docs/third-party-notices.md).

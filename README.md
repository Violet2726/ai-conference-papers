# AI Conference Papers services

An independent, orphan-history branch for private research enhancement services. The first service translates papers on demand using a model endpoint and API key supplied by the caller. The project never supplies model credits and does not publish user documents or translations.

## Start locally

Python 3.12 and `uv` are the verified development path. Docker Compose is the recommended self-hosted deployment.

```powershell
uv sync --group dev
uv run scisvc create-client --label researcher
$env:SCISVC_CLIENT_TOKEN = "<token printed once by the command>"
uv run uvicorn scisvc.app:app --reload
```

Set `DATA_DIR`, `CORS_ORIGINS`, and (optionally) `PAPER_SNAPSHOT_REF` as described in [operations](docs/operations.md). Start the server only on a trusted network. Each client sends a bearer token; create a distinct token for each researcher.

## API

- `GET /healthz` — process health.
- `GET /v1/capabilities` — enabled features, data snapshot version, and configured source link.
- `POST /v1/providers/check` — makes a real low-cost translation request; it does not only inspect `/models`.
- `POST /v1/translations/text` — translate title and abstract in one model request.
- `POST /v1/uploads` — upload a PDF after confirming permission to translate it.
- `POST /v1/translations` — queue a full or page-range PDF translation.
- `GET /v1/translations/{id}` — real stage progress and final usage.
- `GET /v1/translations/{id}/artifacts/{kind}` — download `bilingual` or `monolingual` PDF.
- `POST /v1/translations/{id}/cancel` — cancel a queued or running task.
- `DELETE /v1/translations/{id}` — delete its database record and files.
- `DELETE /v1/uploads/{id}` — delete an unconsumed upload.

The authoritative request and response contract is generated at `/openapi.json`; see [frontend integration](docs/frontend-integration.md) for complete examples and browser/network requirements.

## Design and limits

The service owns authentication, tenant-scoped storage, API-key handling, job state, model checks, title/abstract translation, source resolution, lifecycle, limits, and progress. BabelDOC performs layout-aware PDF translation and typesetting in a separate process per job. Automatic translation-text caching is disabled. The model key is passed over the child process's stdin and is never written to SQLite or the job directory.

The first release supports English-to-Simplified-Chinese and OpenAI-compatible Chat Completions endpoints. It returns both bilingual and monolingual outputs by default. Paper-library lookup is disabled until the operator pins an immutable main snapshot SHA. Upload remains available. See [research](docs/research.md), [security](docs/security.md), and the actual [acceptance record](docs/acceptance.md).

## Licensing

This branch is licensed under AGPL-3.0-only because it integrates BabelDOC. Paper files, translation outputs, fonts, and upstream software remain subject to their own rights and licenses. See [third-party and paper rights](docs/research.md).

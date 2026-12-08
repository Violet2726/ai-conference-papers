# Operations

This release targets a personal deployment or a trusted lab. It is not a public multi-tenant hosting service. The ASGI app must run as one process for each `DATA_DIR`; a file lock rejects a second owner. Keep the Compose default loopback binding unless a trusted reverse proxy is required.

## Docker Compose

```sh
cp .env.example .env
# Review the data snapshot, CORS origins, storage limits, and private-model setting.
docker compose up --build -d
docker compose ps
docker compose exec services scisvc create-client --label researcher
```

The token is printed once. Store it in a local secret manager. The SQLite database stores only its SHA-256 verifier. Each model configuration, including API key, travels in each provider request and is not persisted.

Create additional client tokens with the same command. Revoke a client with `scisvc revoke-client --client-id <id>` only while the service is stopped; the data-directory lock enforces this so file deletion cannot race active downloads.

Compose runs the service as UID 10001 with a read-only root filesystem, dropped capabilities, a private named data volume, a 6 GiB memory cap, 2 CPU quota, and a PID cap. At startup, BabelDOC runtime fonts, CMaps, tokenizer data, and the document-layout model are fetched if missing, SHA-3 verified by the engine, and stored under the data volume. `readyz` stays false until that warm-up, database, task runner, and cleanup loop are ready. The first startup therefore needs outbound access to those documented upstream asset sources.

The Python service caps PDF bytes, page count, task workspace, worker RSS, output bytes, total storage, active/queued tasks, upload storage, model requests, prompt/completion token budgets, task time, and retention. Compose adds a hard container memory and CPU ceiling. The storage budget includes private files and engine cache; retain free disk headroom for SQLite WAL and temporary writes.

## Model endpoint and browser access

Self-hosted mode can connect to a local or LAN OpenAI-compatible Chat Completions endpoint, such as Ollama or LM Studio. With `ALLOW_PRIVATE_PROVIDER_URLS=true`, HTTP endpoints are accepted only when DNS resolves to private or loopback addresses. The app does not use environment proxies or follow model redirects. This freedom is for trusted clients on a trusted network; a bearer token holder can ask the service to contact that configured endpoint.

Set `CORS_ORIGINS` to exact browser origins. `allow_credentials` is disabled; clients send their bearer token explicitly. If users access the service remotely, terminate TLS at a trusted proxy and configure network access deliberately. Direct public browser access to a user's `localhost` or LAN is subject to browser HTTPS and Local Network Access rules. Public hosted operation is unsupported: this service does not impose operator egress filtering or public abuse controls.

## Paper snapshot maintenance

The current service fetches paper metadata from main commit `a54803bba32eff0c5230cb953b3340271b71ea9a` and verifies the raw manifest SHA-256 `907c30c2c61aa3df3a669b078ce9e3e7c10ab637587926e617172dab97ab4d8f`, plus each shard hash. The current frontend data revision is `a54803bba32eff0c5230cb953b3340271b71ea9a`; its manifest digest matches, and the complete `data/` trees are identical. Paper submissions carry the manifest digest, so the API accepts equivalent commit revisions only when they identify the exact same dataset manifest.

The main-branch `sync-from-main` workflow is the single update path for both consumers. It resolves one immutable main commit and exact manifest SHA, advances frontend's `data-version.json` and this branch's `Settings` defaults only when the manifest digest changes, validates both consumers, then pushes their independent commits. The default Actions token does not trigger the consumers' normal push workflows, so the main workflow runs their checks before either push. The service rejects a request whose manifest SHA differs; paper IDs are never silently resolved against a changed snapshot.

For a manual recovery, run `python scripts/update_snapshot_pin.py --revision <main-commit> --manifest-sha256 <manifest-digest>`, then run the deterministic API/PDF suite and the source-snapshot test. The script updates the two service defaults only when the manifest changes; it does not copy main's data into this repository.

## Queues, restarts, and cleanup

There is one PDF worker at a time; `MAX_ACTIVE_JOBS` bounds queued plus running work. Each client may hold one active PDF job. Admission reservations are taken before paper metadata/PDF network requests and before task files are created. Cancellation removes a queued ID or terminates the running process group and its descendants. The queue is an in-memory view of database `queued` state; only the process owning the data directory may start it.

Graceful shutdown marks queued/running tasks `WORKER_SHUTDOWN`. Abrupt restart marks them `WORKER_RESTARTED` and deletes their private task copies; API keys are not recoverable from disk. The caller submits a new task with a new idempotency key. Successful outputs and reusable uploads expire after 24 hours by default; terminal task metadata expires after 30 days. Clients can delete tasks sooner.

Cleanup removes expired uploads, outputs, and stale intake directories without touching active downloads or in-progress uploads. A cleanup failure marks readiness false and prevents new PDF admissions until a later cleanup succeeds. Logs include operation and exception type only, not source text, API keys, or raw provider bodies.

## Deterministic and real acceptance

`uv run pytest -q -m "not real_source"` runs API lifecycle, local OpenAI-compatible protocol, and real BabelDOC PDF-engine E2E tests with a local controlled endpoint. `.github/workflows/ci.yml` additionally runs the same complete upload → Worker → PDF → download → delete flow inside the Compose service with its restricted user and read-only root filesystem.

`uv run pytest -q -m real_source` fetches a real paper from the pinned main snapshot and runs the same PDF engine using the local protocol fixture. That confirms source resolution, PDF download, page-range output, and structural checks; it is not semantic translation-quality evidence. Real provider quality and cost acceptance requires an authorized model endpoint and is recorded separately in [acceptance](acceptance.md).

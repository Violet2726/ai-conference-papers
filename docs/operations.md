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

Compose runs the service as UID 10001 with a read-only root filesystem, dropped capabilities, a private named data volume, a 6 GiB memory cap (the single worker's 4 GiB RSS cap, the 1 GiB tmpfs, and API headroom; `MAX_ACTIVE_JOBS` admits queued plus running work and does not multiply worker memory), 2 CPU quota, and a PID cap. At startup, BabelDOC runtime fonts, CMaps, tokenizer data, and the document-layout model are fetched if missing, SHA-3 verified by the engine, and stored under the data volume. `readyz` stays false until that warm-up, database, task runner, and cleanup loop are ready. The first startup therefore needs outbound access to those documented upstream asset sources.

The Python service caps PDF bytes, page count, task workspace, worker RSS, output bytes, total storage, active/queued tasks, upload storage, model requests, prompt/completion token budgets, task time, and retention. Each PDF task gets a 2 GiB workspace by default, configurable up to 4 GiB; Compose adds a hard container memory and CPU ceiling. The storage budget includes private files and engine cache; retain free disk headroom for SQLite WAL and temporary writes.

## Model endpoint and browser access

Self-hosted mode can connect to a local or LAN OpenAI-compatible Chat Completions endpoint, such as Ollama or LM Studio. With `ALLOW_PRIVATE_PROVIDER_URLS=true`, HTTP endpoints are accepted only when DNS resolves to private or loopback addresses. The app does not use environment proxies or follow model redirects. This freedom is for trusted clients on a trusted network; a bearer token holder can ask the service to contact that configured endpoint.

Set `CORS_ORIGINS` to exact browser origins; the default includes `https://ai-conference-papers-web.vercel.app`, the development-branch preview origin `https://ai-conference-papers-web-git-d-8dd966-violets-projects-1e3f4f5c.vercel.app`, and the two local development origins. `allow_credentials` is disabled; the frontend sends its bearer token explicitly. The official static frontend can call Services over HTTPS or the user's loopback `localhost:8000` / `127.0.0.1:8000` endpoint. For another frontend origin, add that exact origin. If users access the service remotely, terminate TLS at a trusted proxy and configure network access deliberately. Browser Local Network Access permission may be required for loopback calls from the public HTTPS page. Public hosted operation is unsupported: this service does not impose operator egress filtering or public abuse controls.

## Paper snapshot maintenance

Services and frontend each keep a `data-version.json` pin with an immutable source revision and the SHA-256 identity of main's `data/manifest.json`. The digest identifies the dataset contents; the revision is the immutable address used to retrieve them. Consumers may retain different revisions when the manifest digest is equal. Requests carry both values, and Services rejects a digest mismatch rather than resolving a paper ID against different metadata.

The main-branch `sync-from-main` workflow is the single update path for both consumers. It resolves one immutable main commit and exact manifest SHA, advances each consumer pin only when its manifest digest differs, validates each changed consumer, checks that its branch has not advanced during validation, then pushes independent pin-only commits without force. If one consumer push succeeds and another fails, rerunning starts from each current branch and updates only the missing digest. If a developer commit races with validation or push, the non-fast-forward update fails without replacing that commit; rerun the workflow so the new code is validated before its pin is published.

For a manual recovery, run `python scripts/update_snapshot_pin.py --revision <main-commit> --manifest-sha256 <manifest-digest>`, then run the deterministic API/PDF suite and the source-snapshot test. The script updates the single Services JSON pin only when the manifest changes; it does not copy main's data into this repository.

## Queues, restarts, and cleanup

There is one PDF worker at a time; `MAX_ACTIVE_JOBS` bounds queued plus running work. Each client may hold one active PDF job. Admission reservations are taken before paper metadata/PDF network requests and before task files are created. Cancellation removes a queued ID or terminates the running process group and its descendants. The queue is an in-memory view of database `queued` state; only the process owning the data directory may start it.

Graceful shutdown marks queued/running tasks `WORKER_SHUTDOWN`. Abrupt restart marks them `WORKER_RESTARTED` and deletes their private task copies; API keys are not recoverable from disk. The caller submits a new task with a new idempotency key. Successful outputs and reusable uploads expire after 24 hours by default; a full retained-upload quota (per-client or global) evicts the least recently used already-used upload instead of rejecting new papers (never-submitted uploads are never evicted); an upload idempotency key stays bound to its original bytes for 30 days after the upload is gone; terminal task metadata expires after 30 days. Clients can delete tasks sooner.

Cleanup removes expired uploads, outputs, and stale intake directories without touching active downloads or in-progress uploads. A cleanup failure marks readiness false and prevents new PDF admissions until a later cleanup succeeds. Logs include operation and exception type only, not source text, API keys, or raw provider bodies.

## Deterministic and real acceptance

`uv run pytest -q -m "not real_source"` runs API lifecycle, local OpenAI-compatible protocol, and real BabelDOC PDF-engine E2E tests with a local controlled endpoint. `.github/workflows/ci.yml` additionally runs the same complete upload → Worker → PDF → download → delete flow inside the Compose service with its restricted user and read-only root filesystem.

`uv run pytest -q -m real_source` fetches a real paper from the pinned main snapshot and exercises source resolution, PDF download, page-range output, and structural checks with a local protocol fixture. It is not semantic translation-quality evidence. Use `uv run python scripts/real_translation_acceptance.py --help` to inspect the staged real-provider workflow; run it only with an authorized endpoint and confirmed source rights. Supply both token prices to report a cost estimate, and `--max-cost-usd` when a hard cap is required. Without prices, USD cost remains unknown rather than being treated as zero.

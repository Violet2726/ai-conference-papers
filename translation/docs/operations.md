# Operating a personal service

[中文上手](../README.md) · [English quick start](../README.en.md) · [HTTP](frontend-integration.md) · [Verification](verification.md)

## Choose a deployment

| Deployment | Text | PDFs | Intended use |
|---|---|---|---|
| Native Linux or WSL, base install | Yes | Disabled | One personal server, no typesetting dependencies |
| Native Linux or WSL, PDF extra | Yes | Requires isolated rendering and local assets | Process authorized PDF pages on the same host |
| Compose | Yes | Disabled | A non-root, read-only text container with a private data volume |

Start with a new directory on local storage. There is one SQLite owner process per data directory. Network shares, multiple HTTP workers, auto-reload and multi-tenant public hosting are outside the supported scope. The service uses the release's own schema. Do not point it at an earlier service's working data. Keep old data separate until you have exported any results you intend to keep.

## Native installation

Use Python 3.12 and uv. Initial package installation requires a package source or a prepared cache. Model weights and document assets are independent. In the source root, copy the example configuration only if you have no configuration yet.

~~~bash
test -f .env || cp .env.example .env
uv sync --locked --no-dev --python 3.12
.venv/bin/scisvc doctor
.venv/bin/scisvc create-client --label reader
.venv/bin/scisvc serve --port 8000
~~~

The listener binds to 127.0.0.1. `GET /healthz` checks the process. `GET /readyz` checks local readiness. Use `GET /v1/capabilities` to determine what a client can actually submit. The operator diagnostic never contacts a provider. A configured provider can be offline even when the service reports the feature enabled.

The default browser origin is the portable reader at `http://127.0.0.1:8765`. The API itself listens on port 8000. For any different site, set `CORS_ORIGINS` to its exact origin without a path or trailing slash. A comma-separated list replaces the default. Register only sites you trust. To opt into the hosted reader while keeping the portable origin, set `CORS_ORIGINS=http://127.0.0.1:8765,https://ai-conference-papers-web.vercel.app` and restart. Your browser may ask whether that origin may access a local service. The public website has no shared model or service account. Native SDK and CLI requests do not require a browser origin.

### Models

`PROVIDERS` is a JSON list. Use a provider's base path, typically ending in `/v1`. Do not append `/chat/completions`. Register model names exactly as served. Model servers must accept the Chat Completions format, the completion-token cap, optional JSON-object repair requests and nonstreaming text responses. Configure `supports_reasoning_effort` only if a server understands the explicit options.

~~~dotenv
PROVIDERS=[{"id":"local","label":"Local CPU","base_url":"http://127.0.0.1:8080/v1","models":["research"],"requires_key":false,"timeout_seconds":180,"max_parallel_requests":1}]
~~~

Only a loopback model server may use an explicitly configured per-request timeout above 300 seconds, up to 7200 seconds. The effective deadline is bounded by the job and operator limits. A longer request timeout never extends the task. The default remains 90 seconds.

Use a local server you operate. For an already downloaded, trusted instruction model and a compatible llama.cpp build, an example start command in a separate terminal is below. Confirm rights, CPU time, memory and model-specific settings before use.

~~~bash
llama-server --offline --host 127.0.0.1 --port 8080 --alias research --model /path/to/model.gguf --ctx-size 8192 --parallel 1 --no-webui
~~~

The operator controls origin, model list, rate limits, per-request output caps and optional prices. Both input and output prices in USD per million tokens must be supplied together. An absent price is unknown. Only use a zero price for a model with no metered charge. If you configure a remote provider, require HTTPS and the user's explicit authorization. Do not put API keys in the registry. The optional user-supplied key goes in the translation request header. There is no global environment key fallback.

### Optional hosted provider

The following example enables a single registered [OpenAI model](https://developers.openai.com/api/docs/models/gpt-6-luna). Confirm the model name, terms, current rates and available settings before use. This choice is optional and may incur a charge. It never runs during installation, search, capability discovery, health checks or PDF preflight.

~~~dotenv
PROVIDERS=[{"id":"hosted","label":"OpenAI","base_url":"https://api.openai.com/v1","models":["gpt-6-luna"],"requires_key":true,"supports_reasoning_effort":true,"max_parallel_requests":1}]
~~~

Set both operator prices before using a monetary cap. Request, token and elapsed-time limits apply without prices. See the [client example](frontend-integration.md#using-an-explicit-hosted-provider). A model connection can be reused within one task. A fresh task always creates its own gateway. A disconnected request may already have been accepted and is never retried by the transport.

### Registered models on DNS tunnels

Leave `synthetic_dns` off on a normal network. A trusted tunnel on the service host may resolve the registered HTTPS model domain to addresses in the [IPv4](https://www.iana.org/assignments/iana-ipv4-special-registry/) or [IPv6](https://www.iana.org/assignments/iana-ipv6-special-registry/) benchmarking ranges. Verify the resolver configuration with the operator first. A non-public resolution alone does not establish that a tunnel is in use.

For this deployment only, add `"synthetic_dns":true` to that model's operator profile in `PROVIDERS`. The model must have a registered HTTPS hostname on port 443. The option admits a resolution set wholly within 198.18.0.0/15 and 2001:2::/48. The client still pins the resolved address, authenticates TLS with the original hostname and refuses redirects. Mixed address sets and private LAN routes are rejected. This setting cannot be supplied in a user task. It has no effect on publication downloads.

### PDF engine

Run `uv sync --locked --no-dev --extra pdf --python 3.12` before enabling PDF work. Keep the `--extra pdf` selection on subsequent syncs. Install Bubblewrap from the host distribution, and verify that unprivileged user, mount, PID and network namespaces work under the deployment policy. Do not disable the host security policy or run the service with extra privileges to work around a failed probe. Text translation remains independent.

Prepare BabelDOC assets under a dedicated, operator-owned cache before launching the service. If you already have a verified cache for the locked engine, point `ASSETS_DIR` at it. For an explicitly authorized online preparation on another machine, the locked BabelDOC executable provides `--warmup` and `--generate-offline-assets`. For an offline host, use its `--restore-offline-assets` with a vetted package. See [BabelDOC](https://github.com/funstory-ai/BabelDOC) and [asset notices](third-party-notices.md) before choosing an acquisition method. The service does not download missing models or fonts.

~~~dotenv
PDF_ENABLED=true
ASSETS_DIR=/absolute/path/to/.cache/babeldoc
BWRAP_PATH=/usr/bin/bwrap
~~~

`scisvc doctor --render` must report a ready sandbox and a passed local render. It checks the pinned asset inventory, runs a network-isolation probe, renders one generated page and reopens the file. The job workspace is removed afterward. Missing dependencies, unsupported isolation or a changed asset disable PDF support. A model is still required to translate text in a real document.

### Paper retrieval by ID

Use `confpapers/data/` from a pinned `sdk` checkout with catalog contract 5. The translation API stays at `/v1`. The service reads only the manifest and the locator blocks. For a minimal copy, keep `manifest.json` byte-for-byte and all files with role `locator`, using their unchanged relative paths. The service reads no Python code from this directory. Use the snapshot from the same checkout’s `confpapers/pin.json`. Compare that value with the SHA-256 of the local manifest before enabling retrieval. Recheck both settings when replacing the catalog.

~~~dotenv
CATALOG_DIR=/absolute/path/to/confpapers/data
SNAPSHOT=<trusted-manifest-sha256>
PAPER_PDF_HOST_ALLOWLIST=aclanthology.org,proceedings.mlr.press
~~~

The example permits only those two hosts. Verify permissions before allowing a publisher and any required redirect hosts. Empty host policy disables retrieval. The service accepts only HTTPS links recorded in the pinned locator. A private, loopback or otherwise non-public DNS result is refused for a publisher. Use the local upload path for your own authorized copy. A snapshot mismatch disables direct retrieval without disabling independent text or upload work.

### Identity and recovery

Create one client per user or local application. Record its ID separately from its token. A lost token cannot be recovered from the database. Stop the service before rotating or revoking an identity.

~~~bash
.venv/bin/scisvc rotate-client --client-id "$CLIENT_ID"
~~~

Rotation issues a new token and preserves the same history. Revocation with `scisvc revoke-client --client-id "$CLIENT_ID"` deletes the client, their receipts and their managed uploads and artifacts. It is destructive. Keep tokens out of shared terminals, reports and shell history.

The server records the receipt before it starts dispatch. Cancelling a job closes the local HTTP exchange and releases its concurrency slot before terminal status. If no usage arrived, the request stays unreported and its reserved tokens still count against the rate window. Remote processing may continue independently. On restart it marks unfinished jobs failed, conservatively retains unanswered request usage, removes abandoned intake folders and reconciles persisted results. A missing result never automatically triggers another model call. Client recovery is described in the [HTTP contract](frontend-integration.md).

### Limits and maintenance

| Resource | Default |
|---|---|
| Uploaded PDF | 50 MiB and 120 pages |
| Retained uploads | Three or 150 MiB per client, 1 GiB total |
| Concurrent work | Four admitted jobs, up to two text workers and one active renderer |
| Result space | 200 MiB per task, 1 GiB per client, 10 GiB total |
| Renderer | 2 GiB workspace and 4 GiB sampled process RSS |
| Data directory | 20 GiB plus reserved free space for safe cleanup |
| Time | 1,800 seconds maximum per admitted translation |
| Retention | 24 hours for uploads and results, an additional 48-hour metadata window |

These are application checks. Place the service under system resource controls as well. The layout protocol was exercised under a Linux user cgroup limited to 6 GiB, two CPU equivalents and 128 tasks. Reserve separate resources for a local model, the read-only engine cache and the catalog.

Results expire independently of uploads. Sweeps run at startup, every 30 seconds and on normal shutdown. Reads recheck availability. A download that has already acquired a file can finish after deletion, while new requests stop seeing it. Deletion removes server-managed data, with a minimal operation tombstone retained until the recovery window closes. This does not erase local client copies or provider records.

Stop the service before a filesystem backup. Protect the entire data directory, including SQLite side files, as personal data. Restore it with the same release and compatible configuration into a private location. Never merge stores. Re-run the doctor and check the instance ID before clients reconnect.

## Compose

The included [Compose file](../compose.yaml) builds the text profile. It publishes only the host loopback port. It drops Linux capabilities and uses a read-only root, a private volume and a bounded temporary directory. The optional `.env` file must use container-visible settings. Container loopback refers to that container. Use native deployment when the model runs on the host loopback address.

~~~bash
docker compose config --quiet
docker compose up --build --detach --wait
docker compose exec services scisvc create-client --label reader
docker compose stop
~~~

Keep the named volume when updating. Do not mount a host container socket or grant privileged mode. Do not expose a public tunnel or add arbitrary origins. The host must make the corresponding source available to users when required by the [license](../LICENSE).

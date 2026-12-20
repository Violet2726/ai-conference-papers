# Security and privacy boundary

## Supported deployment boundary

This release supports a personal machine or a trusted lab network. It is not a public multi-tenant service. Client bearer tokens are created and revoked by a local operator through the CLI; there is no public token-issuance flow. Compose binds the API to loopback, uses exact CORS origins, runs as UID 10001, drops Linux capabilities, and mounts a read-only root filesystem with a private data volume. If the API is made reachable beyond the trusted network, operators must provide TLS, authentication enforcement, network egress policy, request-rate controls, and abuse monitoring at a trusted gateway. The app does not claim these public-hosting controls are implemented.

## Tenant and process isolation

SQLite queries and file paths are scoped by client ID; random task and upload IDs are not treated as authorization. On POSIX, the data, task, upload, and intake directories are restricted to mode 0700; Windows uses the inherited user ACL. A browser keeps the Services client token and model API key in tab memory only; it sends them to the user-configured Services endpoint over the browser's authorized connection. The frontend does not persist them or send them to Vercel. The service treats provider keys as write-only request fields and never stores them in the database, environment, command line, artifact path, or API response. Full-task keys stay in service memory while queued, then are sent over the child worker's stdin and released after use. A request that times out or is cancelled may already have been billed; returned usage remains `partial` or `unknown` unless the provider supplied counts.

Each PDF runs in a separate child process with a sanitized environment, bounded wall time, RSS monitoring, per-task workspace/output limits, and process-tree termination. Translation caching is disabled. RPM, TPM, and in-flight reservations for the same model account share the service SQLite file across provider checks, text translations, and child Workers; the table stores only a one-way account fingerprint and short-lived rate reservations, not the API key or a cumulative token ledger. The service is a single ASGI process per data directory; an OS lock rejects another owner. Task admission remains local to that process and is not a distributed queue.

**The child process is not a security sandbox.** It runs as the same OS user as the API, can access the service's mounted data directory, and depends on the security of BabelDOC, PyMuPDF, ONNX, and their native code. Per-client filesystem permissions are logical app checks, not separate OS credentials. This is suitable for a personal deployment or trusted lab clients. Do not treat it as hostile-tenant isolation.

## Network requests and SSRF

The authenticated caller chooses a BYOK endpoint. In self-hosted mode `ALLOW_PRIVATE_PROVIDER_URLS=true` intentionally permits local/lab endpoints such as Ollama. A token holder can therefore ask the server to contact reachable private services. Issue tokens only to trusted callers and keep the default Compose listener local. The HTTP client disables ambient proxy variables and redirects. Private HTTP endpoints are accepted only if DNS resolves to private addresses; public provider HTTP is rejected.

Paper URLs come only from the pinned, manifest-verified main dataset. The downloader accepts HTTPS on port 443, requires an exact hostname in `PAPER_PDF_HOST_ALLOWLIST` (no wildcard subdomains), permits query parameters needed by real publisher links, rejects fragments and credentials, and validates every redirect host and resolved address. DNS is checked before each request hop but the HTTP library performs its own connection-time resolution; this is not a general DNS-pinning proxy. The exact host allowlist, dataset digest, and fixed publisher URLs are the primary source boundary.

The managed execution environment may resolve external HTTPS names through the reserved `198.18.0.0/15` or `2001:2::/48` egress-proxy ranges. Those addresses are accepted only together with the fixed host allowlist and HTTPS checks; loopback, RFC1918, link-local, and other non-public destinations remain rejected for paper sources.

No caller-supplied URL is fetched as a paper. The service does not sign in, bypass paywalls, or follow arbitrary browser links. If an allowed publisher changes its URL or introduces a non-allowlisted redirect, the task fails with a source error and the user can upload a legally obtained PDF.

## Files, PDF parsing, and resources

PDF MIME type, byte count, PDF header, actual parser open, encryption state, and page count are checked. The header check is not treated as proof of a valid PDF. Input admission reserves upload/download capacity before network transfer; total data-directory storage, task workspace, output bytes, page count, task duration, worker RSS, active jobs, and per-client pending sources are bounded. The supplied Compose image places the engine cache under that data volume; a direct development install may use the current user's home cache outside `DATA_DIR`. Docker also supplies hard memory and CPU limits. A local direct Python run does not have the container's hard CPU/cgroup boundary.

Intake files have request ownership and are never removed by periodic cleanup while a download is active. Uploads are leased while copied into a task and remain private/reusable until expiry or user deletion. Artifact downloads hold cleanup leases; delete returns `TASK_IN_USE` while a download is active. Cleanup errors are logged by error type, readiness becomes false, and new PDF admissions stop until cleanup succeeds. Stale intake files are removed after one hour; successful outputs and retained uploads expire after the configured retention period. Per-client translation caches (validated row translations bound to one source document and model configuration, kept so a retry after a worker or service failure does not re-pay for completed rows) hold paper text under `DATA_DIR/translation-cache` with private permissions and expire on the same retention schedule; they are not shared between clients.

The Worker opens PDFs before translation, but native PDF parsing is still an attack surface. Run behind Docker or another OS-level resource boundary for untrusted documents. Do not remove memory, time, page, output, or storage caps to make a document pass.

## Model content and translation quality

Paper and PDF text is untrusted prompt content. The translator instructs the model to treat it as data and has no browser, shell, or external tool access. This reduces direct prompt-injection consequences but cannot guarantee faithful translation. Deterministic checks preserve formulas, markers, numeric values, units, identifiers, and citations, validate structured term/text outputs, reject refusals/truncation/language mismatch, and validate output PDF page coverage. Page-level checks can report possible untranslated text. They cannot prove semantic equivalence; every task is labeled `not_semantically_verified` and needs human review before scientific use.

## Logging, CORS, and errors

Validation errors do not echo request values. Provider exceptions are mapped to static error codes; raw prompts, PDF text, API keys, and provider response bodies are not logged. Uvicorn access logs are disabled. Artifact responses use `Cache-Control: private, no-store` and `nosniff`. CORS origins must be explicit and credentials are disabled. Use HTTPS and a trusted reverse proxy for remote access. Browser access from a public frontend to user LAN services is subject to browser local-network permissions.

## Limits and cost

The client supplies per-task model request, estimated prompt-token, completion-token, per-request output, and optional caller-priced cost budgets. The prompt budget uses a conservative UTF-8 byte estimate because tokenization varies by provider. Cost caps require caller-supplied prices and remain estimates. OpenAI-compatible providers may have different token and `max_tokens` semantics; incompatible request behavior is reported rather than retried indefinitely. Automatic provider retries are disabled to avoid duplicate spend.

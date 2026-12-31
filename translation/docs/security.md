# Personal service boundary

This release targets a single trusted operator, one private host, independent clients and one application process per store. It has no hosted accounts, public relay, shared document cache or anonymous translation endpoint. Do not operate it as a public multi-tenant service.

## What crosses each boundary

| Boundary | Information |
|---|---|
| Browser to service | An explicit task, a client bearer token, optionally a temporary provider key, and the submitted text or authorized PDF. An upload alone performs local preflight. |
| Service to publisher | Only when the ID route is configured and requested. An HTTPS GET for the pinned locator, without client cookies, service tokens or provider credentials. |
| Preflight to renderer | A rebuilt PDF with only selected pages. Two flags carry bibliography context and one flags lost links. No client identity, keys, service database or model URL. |
| Renderer to broker | Bounded messages over a private pipe, one sequence number and an allowed purpose. No arbitrary endpoint, request method, tool calls or file access through the broker. |
| Broker to model | Requested text, instructions and any necessary protected markers, terminology and context. A document can cause several requests. The chosen provider may receive sensitive source text. |
| Local ledger | Client token digests, operation digests, fingerprints, task settings, source IDs and hashes, lifecycle and aggregate usage. Review findings can include a limited number of terms. |
| Private files | Uploaded originals, isolated temporary inputs and generated results. No translation reuse between tasks or clients. |

Only share text and documents you are permitted to process with the selected provider. Published metadata or a working link does not establish permission. A model request that has already left the service cannot be withdrawn. Provider terms, billing and retention apply independently.

## Access controls

- Supply one high-entropy client token per client. The operator CLI shows the value once. Rotate when lost. Stop the service before rotation or revocation.
- Require an exact CORS origin. Loopback HTTP is allowed for a local application. Configure HTTPS for other permitted web origins. CORS is separate from Bearer authentication.
- Keep the provider registry under operator control. Register an exact base and model allowlist. Remote endpoints require HTTPS. An explicitly registered loopback model may use HTTP. The HTTP client disables ambient proxy configuration and redirects and uses a pinned address for the validated destination. Public publisher resolution rejects non-public and mixed address sets. An operator can explicitly register a [DNS tunnel for an HTTPS model](operations.md#registered-models-on-dns-tunnels). This is disabled by default and never applies to a publication source.
- An authenticated client sees only its own jobs, receipts, history and uploads. Unknown and foreign resource IDs are indistinguishable to the caller. History cursors are scoped to the identity and filter. The service does not log request URLs by default.
- Use a dedicated operating-system account, a private local data directory and appropriate filesystem permissions. Do not put private files under the application package or its Python environment. A process started by the same OS user is not protected against that user controlling the host.

## Document processing

The supported PDF path uses Linux user, network, mount and PID namespaces through Bubblewrap. The renderer sees a minimal runtime including read-only system libraries, the service package, the interpreter environment, specifically enumerated read-only engine assets and its own task area. Only preflight receives the original file mount. It enforces page, geometry and text-layer limits, refuses encryption, form and attachment cases, and excludes active actions. A passive initial view can be discarded when rebuilding a selection. Only supported web links and in-range destinations are reconstructed. The worker cannot fetch missing resources or open the provider directly.

Rendered files must be regular files inside the expected output directory. The worker checks page coverage, text, protected content, layout evidence and original-region coverage. A separate sandbox reopens and rasterizes every output. The parent checks page counts against admission, file sizes and digests before making results visible. Downloads recheck SHA-256. Missing or altered files are withdrawn. A partial loss leaves surviving outputs accessible.

These controls reduce exposure. They do not prove a parser is defect-free. The renderer, libraries, font and model supply chains still need trusted sources and maintenance. Use host-level process, memory, disk and CPU limits. Workspace and RSS monitoring are sampled and can miss brief peaks. The PDF service is unsuitable where an independent security assessment or stronger per-user OS isolation is required and has not been provided.

## Usage, cancellation and retention

Before dispatch the service reserves requests, estimated input bytes plus overhead, a bounded completion allowance and any price limit. Token accounting depends on the configured model and the supplied usage data. Unknown or partial provider usage retains a conservative reservation. Rate reservations use a short-lived pseudonymous account digest. The client can always disable a paid provider by leaving it unregistered.

The broker does not resend ambiguous transport failures. An explicit repair of a syntactically invalid or incomplete translation is a separate metered request. It must fit the remaining task budget. Idempotency controls replay of the user's intent, not the number of calls needed to translate a document. A model can charge for a request even if a timeout or cancellation prevents delivery.

Use the original operation key for recovery after an interruption. Presence of an accepted job, usage completeness and availability of the result are independent. Deleting a result prevents new downloads. Downloads already in progress may finish. Removing an upload does not retract a submitted translation. Logical deletion and rotation cannot guarantee physical erasure from SSDs, backups or provider logs.

## Report a problem

Reproduce with public examples or synthetic material. Include the release, request ID, error code, feature and observed state. Redact the request body, identifiers for private work, local paths and provider information. Never send documents, client tokens or model keys in an issue.

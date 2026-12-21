# Frontend integration contract

The running service publishes the full schema at `GET /openapi.json` and an interactive view at `/docs`. `GET /v1/session` verifies a client token and returns its local client label. `GET /v1/translations?limit=20` lists the authenticated client's recent tasks so a browser can restore progress after a reload. `limit` must be 1–50. When capabilities advertise `translations.task_history_cursor`, older tasks page with a keyset cursor: pass the last item's `created_at` and `id` as `before_created_at` and `before_id` (both together, or neither — a half cursor is `422 INVALID_CURSOR`) and repeat until a page returns fewer than `limit` items. Ordering is `created_at` then `id`, both descending, so same-timestamp tasks page without repeats or skips and new tasks never shift older pages. When capabilities advertise `translations.reader_paper_context`, an upload source may carry `reader_paper_id`/`reader_paper_title` (the catalog paper open in the reader when the researcher uploaded the PDF themselves); the association is stored on the task record and returned in `source`, and `GET /v1/translations?paper_id=<id>` filters history to that paper's paper-source and reader-context upload tasks. Clients must not keep their own task-reference store: the service history is the authority.

`GET /healthz` means the process is alive. Use `GET /readyz` before offering translation; it also checks the database, runner, cleanup loop, and installed PDF engine. `GET /v1/capabilities` is public and lists source modes, the pinned paper manifest SHA-256, target language, outputs, limits, and current service readiness. All other routes require `Authorization: Bearer <client-token>`.

The service is for a personal or trusted lab deployment. Public-hosted multi-tenant service is not supported. The static Vercel frontend can call a user's HTTPS Services endpoint or the user's own loopback `localhost:8000` / `127.0.0.1:8000` endpoint. Loopback HTTP is allowed only for those two exact hosts and the Compose port. CORS must allow the exact frontend origin; Chrome may separately require the researcher to grant Local Network Access permission. For HTTPS Services, use a browser-trusted certificate. The default `CORS_ORIGINS` includes the production Vercel origin and the development-branch preview origin (`https://ai-conference-papers-web-git-d-8dd966-violets-projects-1e3f4f5c.vercel.app`); add other exact frontend origins when needed. Never use `*`.

The frontend keeps the Services client token and model API key in tab memory only. It sends the client token in the `Authorization` header and sends model configuration only in authenticated model requests. The frontend does not send these credentials to Vercel, include them in URLs, or save them to browser storage. Each configured endpoint is selected by the researcher; do not connect to an endpoint you do not trust.

## Configure a model and verify it

```javascript
const headers = { Authorization: `Bearer ${clientToken}` };
const capabilities = await fetch(`${servicesUrl}/v1/capabilities`).then(r => r.json());
if (!capabilities.service?.ready) throw new Error("Translation service is not ready");

const provider = {
  protocol: "openai-chat-completions",
  base_url: providerBaseUrl,
  api_key: providerKey,
  model: modelId,
  timeout_seconds: 180,
  max_model_requests: 2000,
  max_requests_per_minute: 6000,
  max_tokens_per_minute: 3000000,
  max_parallel_requests: 8,
  max_prompt_tokens: 2000000,
  max_completion_tokens: 1000000,
  max_output_tokens_per_request: 16384,
  supports_reasoning_effort: false
};

const check = await fetch(`${servicesUrl}/v1/providers/check`, {
  method: "POST",
  headers: { ...headers, "Content-Type": "application/json" },
  body: JSON.stringify({ provider, target_language: "zh-CN" })
});
```

The provider check and title/abstract endpoint make JSON-object requests. The consolidated glossary request and paragraph batches expect top-level JSON arrays; the service parses and validates those arrays without sending the incompatible `response_format: {"type":"json_object"}` option. The provider check rejects invalid JSON, empty/refused/truncated output, lost markers, source-language echo, and output that loses the test's negation, causality, or uncertainty. It confirms the tested request worked; it does not certify full-paper quality. `supports_reasoning_effort` is a caller-declared protocol capability, never inferred from the model name: set it only when the endpoint accepts the OpenAI `reasoning_effort` parameter, and the gateway then sends a task-adaptive value (`medium` for title/abstract, paragraph translation and repair, and glossary rendering review; `low` for glossary selection, split-title fragments, and marker repair; `none` for the provider check). When it is false or omitted, the parameter is not sent at all, which is the safe default for endpoints that reject unknown fields. Services advertises acceptance of the declaration as `translations.reasoning_effort_declaration` in `/v1/capabilities`; clients should send the field only when it is advertised, because a service without it rejects unknown provider fields. `max_cost_usd` is optional and requires caller-supplied input and output prices. Cost is estimated from those prices; it is not a provider invoice.

Keep the model key in memory only. Do not persist it in browser storage or attach it to paper metadata. The service also does not save it. `usage.status` is `complete`, `partial`, or `unknown`; show unknown consumption honestly when a provider times out without returning usage.

## Translate title and abstract

```javascript
const textResponse = await fetch(`${servicesUrl}/v1/translations/text`, {
  method: "POST",
  headers: { ...headers, "Content-Type": "application/json" },
  body: JSON.stringify({
    provider,
    title: paper.title,
    abstract: paper.abstract ?? "",
    target_language: "zh-CN",
    rights_confirmed: true
  })
});
```

The response contains translated `title` and `abstract`, usage, and deterministic checks. It does not claim semantic verification. The title/abstract path is a text request and does not parse a PDF.

## Upload or select a paper

Upload a PDF as a raw body, not multipart:

```javascript
const uploadResponse = await fetch(`${servicesUrl}/v1/uploads`, {
  method: "POST",
  headers: {
    ...headers,
    "Content-Type": "application/pdf",
    "X-Filename": file.name,
    "X-Upload-Idempotency-Key": uploadKey
  },
  body: file
});
const upload = await uploadResponse.json();
```

Create `uploadKey` once for the selected file and reuse it if the upload request times out. The server derives the upload ID from the authenticated client and key, verifies repeated bodies against the stored SHA-256, and rejects a reused key with different PDF bytes. Keep the key in memory with the pending upload.

For a paper-library source, pass both the revision and manifest digest shown in the frontend's `data-version.json`:

```javascript
const source = {
  type: "paper",
  paper_id: paper.id,
  snapshot_ref: frontendDataVersion.revision,
  manifest_sha256: frontendDataVersion.manifest_sha256
};
```

`max_requests_per_minute`, `max_tokens_per_minute`, and `max_parallel_requests` are caller-supplied ceilings for the selected provider account. The quality-first defaults are 6,000 RPM, 3,000,000 TPM, and 8 in-flight requests; adjust them if your account has lower limits or reports rate limiting. `max_parallel_requests` accepts 1–16. Services shares a SQLite reservation gate across provider checks, title/abstract requests, and all PDF Worker processes. Reservations use a one-way account fingerprint; the raw model key is not stored. Per-task request, token, and caller-priced cost reservations remain in one `RequestBudget` ledger. `max_tokens_per_minute` reserves the estimated prompt size plus the request's `max_completion_tokens` cap and rejects an oversized request before it is sent. Task metrics report per-kind calls, reported tokens, latency, queue wait, and unreported failures under `metrics.model_request_profile`.

The frontend and Services identify paper data by the exact `data/manifest.json` SHA-256. Each keeps its own immutable source revision as a retrieval address. Equal manifest digests mean the consumers use the same data content even if their revisions differ. The paper request carries both values; Services rejects a mismatched digest with `PAPER_SNAPSHOT_MISMATCH` (409) instead of silently resolving an ID against different metadata. Override `PAPER_SNAPSHOT_REF` and `PAPER_MANIFEST_SHA256` together; a partial override is rejected at startup. With neither set, the service uses its `data-version.json` pin.

Submit either source through the same route:

```javascript
const taskResponse = await fetch(`${servicesUrl}/v1/translations`, {
  method: "POST",
  headers: { ...headers, "Content-Type": "application/json" },
  body: JSON.stringify({
    source, // { type: "upload", upload_id } or the paper object above
    provider,
    idempotency_key: crypto.randomUUID(),
    source_language: "en",
    target_language: "zh-CN",
    start_page: 1,
    end_page: 3,
    outputs: ["bilingual", "monolingual"],
    rights_confirmed: true
  })
});
```

For network retries, reuse the same `idempotency_key`. A task gets a private working copy of an uploaded PDF; the upload remains reusable until its 24-hour expiry, explicit deletion, or least-recently-used eviction of already-used uploads when the client's or the global retained-upload quota fills (an upload not yet submitted, or leased by a submission, is never evicted; `expires_at` is an upper bound, not a retention guarantee, so handle `UPLOAD_NOT_FOUND`/`UPLOAD_EXPIRED` by re-uploading the same file with a fresh upload idempotency key). A page-range preview can therefore be followed by a full task without uploading the same file again. The client must submit the provider configuration again for each task; the service never persists its API key. A paper-library selection resolves and downloads from the pinned snapshot for each task. Validated row translations are cached per client, source document, language pair, model configuration, and service code revision, so retrying a task after a worker or service failure reuses every row a previous attempt already paid for instead of re-translating the paper from zero (reuse is reported as `translation_cache_loaded`/`translation_cache_hits` in metrics). The consolidated paper glossary is likewise reused for the same page selection; a preview's subset glossary does not guide a full-paper task, whose remaining rows are translated with its own glossary. The glossary is built once per 20-page engine part and merged across parts (one bounded selection request per part plus one bounded review request that checks each chosen Han rendering against the term's own contexts in the paper and may correct or drop it before injection, at most 120 entries total, earlier entries keep their rendering), so terminology from later parts and appendices enters the table instead of only the first 20 pages guiding the whole paper; `metrics.glossary_builds` records how many part builds merged, and `metrics.glossary_review` records how many renderings the review checked, corrected, and dropped. Cache files hold paper text and expire with the artifact retention period; they are never shared between clients. Task metrics record the glossary the task actually used: `metrics.glossary_entries` is the list of `{"src", "tgt"}` entries injected during translation (at most 120, empty when no glossary was built), `metrics.glossary_terms` is its length, and `metrics.glossary_adherence` measures how often validated rows used those renderings, naming the terms rendered in a minority of their recurring rows in `low_adherence_terms` (with `low_adherence_term_count`); together they make a terminology choice auditable after the run.

## Poll, download, cancel, and delete

```javascript
let task = await taskResponse.json();
while (["queued", "running"].includes(task.status)) {
  await new Promise(resolve => setTimeout(resolve, 1500));
  task = await fetch(`${servicesUrl}/v1/translations/${task.id}`, { headers })
    .then(r => r.json());
}

if (task.status === "succeeded") {
  const file = await fetch(
    `${servicesUrl}/v1/translations/${task.id}/artifacts/bilingual`, { headers }
  );
  const pdf = await file.blob();
}
```

Task states are `queued`, `running`, `succeeded`, `failed`, `cancelled`, and `expired`. `succeeded` means the artifacts were produced and passed structural validation; it does not imply that every page passed translation coverage. `outputs` lists the requested PDF kinds; `available_outputs` lists the kinds whose files still exist and can be downloaded now. Availability is per kind: if one output file is lost, the task stays `succeeded` with the surviving kind in `available_outputs`, and downloading the missing kind returns `ARTIFACT_EXPIRED` (410) once and `ARTIFACT_NOT_READY` (409) afterwards. The task expires with `ARTIFACT_MISSING` only when no output file remains. Offer download actions from `available_outputs`, not `outputs`. `pdf_validation_status: "passed"` means the requested PDFs open, have the expected page mapping and layout, preserve the bilingual original region, contain final translated text, embed a CJK font, and expose searchable text. `metrics.translation_coverage_status` expresses content completeness only: `"passed"` means BabelDOC tracking covered every requested page, each translatable paragraph passed deterministic checks, and final PDF Han bigram coverage against the tracked translation met its threshold; `"partial"` means pages may contain untranslated text. Alignment verification is a separate signal: when geometry anchors cannot prove that source and output blocks correspond, the affected output pages are in `metrics.alignment_unverified_pages` (detail records, including unverified block counts and character shares, in `metrics.final_pdf_alignment_unverified`). Only pages whose unverified magnitude is material — at least 2.5% of the page's characters on either side, one unverified source block of at least 40 words, or at least 300 unverified characters — also set the `alignment_unverified` quality flag and appear in `quality_review`; smaller fragments (a heading whose translated box shrank, a formula fragment) stay in metrics as diagnostics and do not ask for review. This is a limit of the checker, not evidence of missing translation, and it does not downgrade coverage to `"partial"`.

`quality_review` is present only on a `succeeded` task and is `null` otherwise — there is no quality verdict on output that does not exist. Render quality from that single object, not by combining flags and metrics in the client: `level` is `"ok"` (no automatic check flagged anything), `"review"`, or `"retained_only"` (the selection contained only content retained by policy, such as references, so a successful task may contain no Chinese). `reasons` lists every reason to look — `possible_untranslated` (retained natural-language pseudocode steps still in English; the only source of that reason), `alignment_unverified`, `identifier_fidelity` (an arXiv number, DOI, or URL present on the source page is missing or deformed on the output page; detail counts in `metrics.identifier_fidelity`), `upstream_fallback_used`, `pdf_links_not_fully_preserved`, `pdf_text_not_fully_searchable` (some pages carry Han text that PDF search cannot find; the task still succeeds when other pages prove the text layer), `pdf_rule_collision` (a retained horizontal rule such as an algorithm-box border strikes through reflowed translated text on the listed pages; every glyph is present, so only geometry sees it), `terminology_inconsistent` (glossary terms whose agreed rendering appears in a minority of their recurring translated rows; the reason carries `terminology_term_count` and the worst terms as `terminology_terms` with `src`, `tgt`, `source_rows`, and `rendered_rows`, and no pages, since the row corpus has no page attribution — a review prompt only, never a failure, because a synonym or pronominalised mention can be faithful), `no_translatable_content` — each with one-based `source_pages` (in the paper) and `output_pages` (in the PDF), already mapped by the service; name the source page first when they differ. The `alignment_unverified` reason additionally carries `unverified_block_count` (unverified source plus output blocks across the listed pages) and `unverified_source_char_share` (the largest share of one listed page's source characters they cover), so clients can word a few blocks differently from a broadly unproven page; both are `null` when the magnitude is unknown, never when it is small. No reason hides another. `quality_status` remains `not_semantically_verified` and requires human review; none of these checks establishes semantic equivalence. `metrics.model_request_profile` separates calls, reported tokens, rate wait, and latency by request kind; link metrics distinguish restored external links, page-mapped links in the bilingual source region, and unresolved links.

Closing the page does not cancel work. Offer a clear cancel action via `POST /v1/translations/{id}/cancel`; queued cancellation removes the queue entry, and running cancellation terminates the isolated Worker process tree. Delete task files with `DELETE /v1/translations/{id}`. Delete a retained upload source with `DELETE /v1/uploads/{id}`.

Errors use `{ "error": { "code": "...", "message": "..." } }`. Common recoverable codes include `PAPER_SNAPSHOT_MISMATCH`, `PAPER_SOURCE_UNAVAILABLE`, `UPLOAD_NOT_FOUND`, `UPLOAD_EXPIRED`, `UPLOAD_IN_PROGRESS`, `UPLOAD_IN_USE`, `UPLOAD_IDEMPOTENCY_MISMATCH`, `UPLOAD_QUOTA_EXCEEDED`, `QUEUE_FULL`, `CLIENT_JOB_LIMIT`, `INPUT_STORAGE_LIMIT`, `PROVIDER_RATE_LIMITED`, `PROVIDER_TIMEOUT`, `MODEL_BUDGET_EXCEEDED`, `TRANSLATION_COVERAGE_FAILED`, `TRANSLATION_TRACKING_MISSING`, `TRANSLATION_TRACKING_INCOMPLETE`, and `TASK_TIMEOUT`. Do not render raw model responses or secrets in error UI.

## Browser and deployment boundary

Compose binds to `127.0.0.1:8000` by default. The service URL resolves in the researcher's browser, so `localhost` means the researcher's computer, not Vercel. CORS, HTTPS and certificate trust, mixed-content policy, and Local Network Access permission are separate checks. Services allows only configured CORS origins; its response cannot grant browser permission. See [Local Network Access guidance](https://developer.chrome.com/docs/modern-web-guidance/guides/security/local-network-access?hl=en).

The Services address is resolved by the user's browser. For `localhost`, that means the user's own computer, not Vercel's server. The browser enforces secure-context, CORS, CSP, certificate-trust, and Local Network Access rules independently. The frontend's CSP permits HTTPS Services endpoints and only the exact loopback HTTP origins above; Services CORS remains an explicit origin list. Translation availability must not block paper search, metadata, or reading.

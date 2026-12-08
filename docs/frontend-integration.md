# Frontend integration contract

The running service publishes the full schema at `GET /openapi.json` and an interactive view at `/docs`.

`GET /healthz` means the process is alive. Use `GET /readyz` before offering translation; it also checks the database, runner, cleanup loop, and installed PDF engine. `GET /v1/capabilities` is public and lists source modes, the pinned paper manifest SHA-256, target language, outputs, limits, and current service readiness. All other routes require `Authorization: Bearer <client-token>`.

The service is for a personal or trusted lab deployment. Do not embed a shared lab token or model API key in a public static bundle. Public-hosted multi-tenant service is not supported. When a public frontend talks to a user-hosted instance, require an authenticated backend/proxy or a separately managed user token, HTTPS, exact CORS origins, firewall rules, and the browser's local-network permission where applicable.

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
  timeout_seconds: 90,
  max_model_requests: 1200,
  max_requests_per_minute: 60,
  max_tokens_per_minute: null,
  max_parallel_requests: 1,
  max_prompt_tokens: 500000,
  max_completion_tokens: 100000,
  max_output_tokens_per_request: 4096
};

const check = await fetch(`${servicesUrl}/v1/providers/check`, {
  method: "POST",
  headers: { ...headers, "Content-Type": "application/json" },
  body: JSON.stringify({ provider, target_language: "zh-CN" })
});
```

The provider check and title/abstract endpoint make JSON-object requests. BabelDOC term extraction and paragraph batches expect top-level JSON arrays; the service parses and validates those arrays without sending the incompatible `response_format: {"type":"json_object"}` option. The provider check rejects invalid JSON, empty/refused/truncated output, lost markers, source-language echo, and output that loses the test's negation, causality, or uncertainty. It confirms the tested request worked; it does not certify full-paper quality. `max_cost_usd` is optional and requires caller-supplied input and output prices. Cost is estimated from those prices; it is not a provider invoice.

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
  headers: { ...headers, "Content-Type": "application/pdf", "X-Filename": file.name },
  body: file
});
const upload = await uploadResponse.json();
```

For a paper-library source, pass both the revision and manifest digest shown in the frontend's `web/data-version.json`:

```javascript
const source = {
  type: "paper",
  paper_id: paper.id,
  snapshot_ref: frontendDataVersion.revision,
  manifest_sha256: frontendDataVersion.manifest_sha256
};
```

`max_requests_per_minute` and `max_parallel_requests` are client-supplied ceilings for the chosen provider; defaults are 60 RPM and one in-flight request. Set them to the actual model account limits. `max_tokens_per_minute` is an optional conservative gate that reserves the estimated prompt size plus the request's `max_tokens` cap. A request that cannot fit that bound is rejected before it is sent. The Worker uses one shared request gateway for term extraction, batches, repairs, and fallback callbacks. Task metrics report per-kind call counts, provider-reported tokens, latency, queue wait, and unreported failures under `metrics.model_request_profile`.

The service resolves the paper against its own immutable main commit and accepts it only when the manifest SHA-256 matches. At this review, frontend revision `f5fbfbe3daa08740befdc80bea181b82a9ece580` and services revision `a54803bba32eff0c5230cb953b3340271b71ea9a` have the same `data/manifest.json` digest (`907c30c2c61aa3df3a669b078ce9e3e7c10ab637587926e617172dab97ab4d8f`) and identical `data/` trees. A manifest change returns `PAPER_SNAPSHOT_MISMATCH` (409) instead of silently resolving the same ID against different metadata.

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

For network retries, reuse the same `idempotency_key`. A task gets a private working copy of an uploaded PDF; the upload remains reusable until its 24-hour expiry or explicit deletion. A page-range preview can therefore be followed by a full task without uploading the same file again. The client must submit the provider configuration again for each task; the service never persists its API key. A paper-library selection resolves and downloads from the pinned snapshot for each task. The preview skips automatic glossary extraction to limit trial requests; a full task translates the selected pages again and reports its own usage. There is no cross-task translation cache.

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

Task states are `queued`, `running`, `succeeded`, `failed`, `cancelled`, and `expired`. `pdf_validation_status: "passed"` means requested output files are readable PDFs with the expected page counts. `metrics.translation_coverage_status: "passed"` means BabelDOC tracking covered every requested page and each translatable paragraph passed deterministic checks. `quality_status` remains `not_semantically_verified` and should be shown as requiring human review; these deterministic checks do not establish semantic equivalence. `metrics.model_request_profile` separates calls, reported tokens, rate wait, and latency by request kind. `quality_flags` can report translated fallback use, untranslated-page suspicion, or `pdf_links_not_fully_preserved`; source link metrics distinguish restored external links from unpreserved internal cross-reference links.

Closing the page does not cancel work. Offer a clear cancel action via `POST /v1/translations/{id}/cancel`; queued cancellation removes the queue entry, and running cancellation terminates the isolated Worker process tree. Delete task files with `DELETE /v1/translations/{id}`. Delete a retained upload source with `DELETE /v1/uploads/{id}`.

Errors use `{ "error": { "code": "...", "message": "..." } }`. Common recoverable codes include `PAPER_SNAPSHOT_MISMATCH`, `PAPER_SOURCE_UNAVAILABLE`, `QUEUE_FULL`, `CLIENT_JOB_LIMIT`, `INPUT_STORAGE_LIMIT`, `PROVIDER_RATE_LIMITED`, `PROVIDER_TIMEOUT`, `MODEL_BUDGET_EXCEEDED`, `TRANSLATION_COVERAGE_FAILED`, `TRANSLATION_TRACKING_MISSING`, `TRANSLATION_TRACKING_INCOMPLETE`, and `TASK_TIMEOUT`. Do not render raw model responses or secrets in error UI.

## Browser and deployment boundary

Compose binds to `127.0.0.1:8000` by default. If a remote frontend connects directly to a user-hosted service, use HTTPS and exact `CORS_ORIGINS`; browsers may also require explicit Local Network Access permission. Chrome restricts these requests to secure contexts and permission prompts: [Local Network Access guidance](https://developer.chrome.com/docs/modern-web-guidance/guides/security/local-network-access?hl=en).

The public frontend cannot reach the user's `localhost`. A LAN service also needs an HTTPS certificate, explicit firewall/routing, and user consent. If that is not suitable for the product flow, use an authenticated backend proxy. Translation availability must not block the existing paper list, search, metadata, or reading experience.

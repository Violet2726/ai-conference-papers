# Calling the personal translation API

[OpenAPI](openapi.json) · [Operations](operations.md) · [Verification](verification.md)

All paths use the configured service origin. The default is `http://127.0.0.1:8000`. Use a loopback address or HTTPS with an explicitly trusted operator. Keep search, notes, citation tools and review files available when the service is absent.

## Discover a session

1. Request `GET /v1/capabilities` without credentials. Require `api_version="1"`, `ready=true` and the specific feature. If disabled, say which feature is unavailable. A server process can be healthy with no providers.
2. Ask the reader to confirm the service origin before accepting a client token. Send `Authorization: Bearer <client token>` to `GET /v1/session`. Show the operator's label, model origin, actual model, limits, prices if known and retention. Never submit a provider URL in a translation request.
3. Store credentials only in memory. Send `X-Provider-Key` only with the translation POST and only for an explicitly selected provider with `requires_key=true`. Do not send it with probes, uploads, downloads, history or cancellation. Keep credentials out of URLs, cookies, logs and public files.
4. Use `credentials: "omit"`, `redirect: "error"`, `referrerPolicy: "no-referrer"` and `cache: "no-store"`. CORS requires an exact configured Origin. The preflight permits GET, POST, DELETE and OPTIONS with Authorization, Content-Type, Idempotency-Key, X-Provider-Key and X-Rights-Confirmed. A browser or system may restrict access to a local service independently of CORS.

For paper-ID retrieval, require `paper_source=true` and compare `snapshot` with the current catalog manifest SHA-256. Disable this path when the snapshots differ. A user can still submit their own explicitly approved text or local document if the respective feature is available.

## Try one local title

Start the service as described in the [README](../README.md). This example contacts an explicitly registered local model without a provider key. It sends one public title. Save the nonsecret receipt key before posting, scoped to the service instance and client ID. The example uses the service environment's HTTPX.

~~~bash
.venv/bin/python - <<'PY'
from getpass import GetPassWarning, getpass
from time import sleep
from uuid import uuid4
from warnings import simplefilter

import httpx

simplefilter("error", GetPassWarning)

with httpx.Client(base_url="http://127.0.0.1:8000", trust_env=False, timeout=30) as c:
    caps = c.get("/v1/capabilities").raise_for_status().json()
    assert caps["summary"] and caps["api_version"] == "1"
    c.headers["Authorization"] = "Bearer " + getpass("Client token: ")
    session = c.get("/v1/session").raise_for_status().json()
    provider = next(p for p in session["providers"] if p["id"] == "local")
    assert provider["origin"] == "http://127.0.0.1:8080" and not provider["requires_key"]
    key = str(uuid4())
    print("Save for recovery", caps["instance_id"], session["client_id"], key, flush=True)
    body = {
        "kind": "summary",
        "source": {"type": "text", "title": "A Bayesian method"},
        "outputs": ["text"],
        "target_language": "zh-CN",
        "provider_id": provider["id"],
        "model": provider["models"][0],
        "limits": {"requests": 2, "input_tokens": 12000, "output_tokens": 4096, "seconds": 120},
        "rights_confirmed": True,
    }
    response = c.post("/v1/translations", json=body, headers={"Idempotency-Key": key})
    task = response.raise_for_status().json()
    path = "/v1/translations/" + task["id"]
    while task["status"] in {"queued", "running", "cancelling"}:
        sleep(1)
        task = c.get(path).raise_for_status().json()
    print(task["status"], task["usage_state"], task["quality"], task["error"])
    if "text" in task["available_outputs"]:
        print(c.get(path + "/artifacts/text").raise_for_status().json()["title"])
PY
~~~

Use the four request budget fields shown above and an optional `max_cost_usd`. The capabilities object also includes service limits that are invalid in a translation request. The service rejects malformed budgets with `INVALID_LIMITS` and invalid page selections with `INVALID_PAGE_RANGE`, both HTTP 422. These errors create no job. A page outside an actual PDF has a separate `PAGE_RANGE_OUT_OF_BOUNDS` error.

An empty abstract is valid. The service does not invent text for it. An optional `reader_paper_id` on a text or upload source links history to a reading context. On an uploaded PDF, add a catalog `snapshot` alongside `reader_paper_id` to request an explicit match. The parser checks the first page against the catalog title before applying the page range. A mismatch returns `PAPER_FILE_MISMATCH` before a model request. Use the full SHA-256 to establish byte identity across runs.

### Using an explicit hosted provider

The previous example runs locally. To test the hosted configuration from [Operations](operations.md#optional-hosted-provider), change the provider selection and POST as follows. Keep the checks for the service identity, rights, limits and operation key. Review the endpoint and payload before each new job. For a noninteractive client, use its own credential store and refuse a prompt when no private input channel exists.

~~~python
provider = next(p for p in session["providers"] if p["id"] == "hosted")
if (provider["origin"], provider["models"], provider["requires_key"]) != (
    "https://api.openai.com",
    ["gpt-6-luna"],
    True,
):
    raise RuntimeError("Review the provider configuration")
# Create the key and body as in the previous example, using this provider.
response = c.post(
    "/v1/translations",
    json=body,
    headers={"Idempotency-Key": key, "X-Provider-Key": getpass("Provider key: ")},
)
~~~

Do not put the provider credential on the HTTP client itself. Look up a lost submission using the original operation key and the service client identity alone. Usage is authoritative only to the extent reported by the provider. A partial response can have a known subtotal and an unknown bill.

## Upload and translate a document

An upload authorizes local storage and preflight. Translation requires a separate explicit decision about pages, model, outputs and budget.

- Send raw PDF bytes to `POST /v1/uploads` with `Content-Type: application/pdf`, a fresh UUID in `Idempotency-Key` and `X-Rights-Confirmed: true`. Omit filenames and multipart framing. The 201 response includes an upload ID, SHA-256, bytes, page count and expiration.
- Use a different operation key for `POST /v1/translations`. Send one UTF-8 JSON object with a bounded Content-Length. Keys must be unique. The following request is illustrative. Use the actual upload ID and registered model.
- `pages` selects a one-based inclusive range of consecutive pages up to the reported page limit. A full-document submission uses `"all"` and a new decision and key. Choose one or both output formats. Each new translation is independent. Progress separates source inspection, parsing, model calls, rendering, verification and publication. Terminal errors may include a stage, HTTP status and bounded attempt count. An interrupted POST is never automatically replayed.

~~~json
{
  "kind": "pdf",
  "source": {"type": "upload", "upload_id": "00000000-0000-4000-8000-000000000001"},
  "pages": {"first": 1, "last": 2},
  "outputs": ["monolingual", "bilingual"],
  "target_language": "zh-CN",
  "provider_id": "local",
  "model": "research",
  "limits": {"requests": 50, "input_tokens": 180000, "output_tokens": 32000, "seconds": 900},
  "rights_confirmed": true
}
~~~

For an approved publisher source, replace only `source` with `{"type":"paper","paper_id":"acl-2023-short.133","snapshot":"<trusted-manifest-sha256>"}` using the exact 64-character lowercase fingerprint shared by the service and reader. A locator cannot guarantee publisher access or grant translation rights.

## Recover and cancel

| Reader action | Request | Behavior |
|---|---|---|
| Submit | POST /v1/translations | 202, task, Location and Retry-After. Acceptance does not imply completion. |
| Recover after losing a response | GET /v1/operations/{key} | Look up the original intent under the same instance and client. A translation returns `task`, an upload returns `upload`. |
| Follow progress | GET /v1/translations/{id} | Poll with backoff. A request in progress may still consume tokens after cancellation. |
| Review history | GET /v1/translations | Optional `paper_id`, `limit` from 1 to 50 and `cursor`. Preserve the owner and filter while paging. |
| Cancel | POST /v1/translations/{id}/cancel | Returns the current state. A completed job stays completed. |
| Download | GET /v1/translations/{id}/artifacts/{kind} | Use a value from `available_outputs`. Check the complete body's SHA-256 against X-Content-SHA256. |
| Remove | DELETE /v1/translations/{id} or /v1/uploads/{id} | 204. Removing one resource does not remove a separate upload or an already admitted task. |

Use one random UUID per intent. A replay with identical normalized content returns the same resource. A different request using that key conflicts. Concurrent matching translations by the same client can share an active job. A new key after completion requests a fresh translation. Resolve a missing response with the original key before any resubmission. A 404 can occur before admission completes. A closed receipt returns 410. Never silently start a fresh intent, switch model or raise a limit.

Task status moves from `queued` to `running` and then to `succeeded` or `failed`. Cancellation can pass through `cancelling` to `cancelled`. A restart marks unfinished jobs `failed` with `WORKER_RESTARTED`. Keep usage and availability separate from task outcome. A previously successful job can have an expired, missing or damaged result.

## Interpret the report

`usage_state` is `known`, `partial` or `unknown`. Unknown spending must be shown explicitly. An estimate uses operator-supplied prices and complete provider counters. It is not a bill. `max_cost_usd` requires both registered prices and is enforced on estimated reservations and reported usage.

`quality.level` is `checked`, `review` or `retained_only`. No result is semantically certified. Show `semantic_review="not_performed"` accordingly. Map one-based source and output pages through `page_mapping`. A `claim_direction` finding identifies potentially changed numbers, units, negation, direction, bounds, paired measurements, significance or uncertainty in a field or on a page. A `result_assignment` finding asks the reader to check which method or condition owns each reported score. Preserved values and their order alone cannot establish that assignment. Other findings cover alignment, untranslated material, links, terminology, text search and rule collisions. Show every reason and keep unfamiliar reasons visible. Quality is absent if no result is available.

`terminology_incomplete` means part of the optional glossary was unavailable or invalid. Suggest comparing important terms with the source. A paper can also have a separate finding about the use of the available terms.

`terminology_inconsistent` compares validated rows with a suggested spelling. A name or a word with several meanings can legitimately differ. Show the literal counts and link to the supplied pages. They identify occurrences with an exact source and translation pair in the PDF tracking records. One pair can recur on multiple pages, and a merged row can have no confirmed location. Never infer missing pages from the counts.

A checked report has no findings. When supplied, `coverage.checked_pages` must then equal the length of `page_mapping`, and `verified` must equal `required` if both counts are present. A review may cover fewer pages or units. An absent count is unknown. Do not attribute findings without page evidence to the current page.

Each listed term has at least one source row, and its literal matches cannot exceed that count. The list can be shorter than the reported number of terms. An offline edition can retain just the counts and page locations.

Errors use `application/problem+json` and a matching X-Request-ID. Handle 401 by reconnecting, 403 by checking the registered model or origin, 409 by checking the key or snapshot, 410 by reviewing retention, 413 by reducing input, 422 by correcting fields, 429 by waiting, and 503 by hiding unavailable features. A failure after admission appears inside the task. Check usage before offering another operation.

### Reading review notices

Show downloads for all available outputs of a successful task, including `review`. Review reasons refer to the source and output pages listed in each reason. Empty page lists indicate that the issue has no reliable location. A term or an identifier can span a line break, so let the reader compare the original. A service response cannot certify scientific accuracy.

`coverage.required` counts distinct tracked rows needing translation on known pages. A cross-column or cross-page fragment counts only when its full source text identifies one occurrence on one page and the page records do not already cover it. Group numbers never identify pages. A warning can still concern an unlocated fragment.

`coverage.verified` excludes unresolved rows and rows without sufficient translated text in **either** requested PDF. Visible Han character pairs are checked within each row and consumed once per artifact. One long paragraph cannot make a missing neighbour appear verified. The service weights this evidence by source word count and requires a verified majority in each artifact for delivery with localized gaps. Missing pages or visible layout tags stop delivery. Read the reasons alongside the counts. These checks cannot certify meaning.

A `pdf_figure_overlay` note identifies verified text in a preserved illustration, including framed model outputs. Other blocks on that page may need review.

A `pdf_template_preserved` note identifies pages where a documented template or a set of marked examples remained in the source language. Read the surrounding text for parameter definitions. A labelled template inside its own panel can retain the original response choices even without a caption. An `incomplete_clause` reason identifies a possible gap near a URL, an inserted ellipsis or an empty emphasis span inside prose. Check the words as well as the typography. A qualifier may have moved outside its original formatting. An `alignment_unverified` reason indicates that source and output geometry could not be paired confidently. Neither code establishes a missing translation. Terminology frequencies count literal matches against the suggested rendering in rows where the phrase stands on its own. Preserve page navigation for local checks.

A selected range contains only the requested pages. Internal links pointing outside that range are intentionally omitted. Link warnings refer to destinations that could not be safely retained inside the selection or its rendered outputs. Review either PDF against the source before relying on a link.

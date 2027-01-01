# AI Conference Papers · Paper translation service

[Search papers](https://ai-conference-papers-web.vercel.app/) · [SDK and catalog](../README.md) · [Web source](../web/README.md)

[中文](README.md) · [HTTP contract](docs/frontend-integration.md) · [Operations](docs/operations.md) · [Privacy](docs/security.md) · [Verification](docs/verification.md)

Translate English titles, abstracts and selected PDF pages into Simplified Chinese on a personal installation. Choose any valid contiguous page range or translate a whole paper. Search, citation exports and public review files work independently of this service.

The code is free under the [GNU AGPL v3](LICENSE). A local OpenAI-compatible model can run without a hosted API key. No provider is enabled by default. A remote provider may charge for requests and retain submitted material. **Automated checks do not certify semantic accuracy.** Verify important claims against the source.

## Cloud reader

Sign in by email and select **Translate → Cloud** on the website without a local service. The one-shot `scisvc.cloud` entry point reuses the same manager, model gateway, preflight, isolated rendering and quality checks. It opens no HTTP listener. See [the execution contract](docs/cloud.md) and [cloud operations](../cloud/README.md) for deployment and retention.

## Try the service without a model

Enter `translation/` in an existing checkout. To retrieve only the translation code, use a sparse checkout.

~~~sh
git clone --filter=blob:none --sparse --single-branch --depth 1 --branch dev/monorepo https://github.com/Violet2726/ai-conference-papers.git papers
cd papers
git sparse-checkout set translation
cd translation
~~~

From `translation/`, use Python 3.12 on Linux or WSL and [uv](https://docs.astral.sh/uv/getting-started/installation/). Initial dependency installation uses a package index or a populated local cache.

~~~bash
uv sync --locked --no-dev --python 3.12
.venv/bin/python -m scripts.http_acceptance
.venv/bin/python -m scripts.recovery_acceptance
~~~

The first exercise starts the real API and a fixed-response provider on loopback. It verifies submission, receipts, history, download and deletion. The second drops a client connection and restarts the test server after a model dispatch. Both use temporary identities and public test data. Fixed responses measure protocol behavior only.

## Register a local model

Copy `.env.example` to an untracked `.env`. Set `PROVIDERS` to the local server you already run. Replace the address and model name with those advertised by your server. Leave PDF support disabled for a text-only deployment.

~~~dotenv
PROVIDERS=[{"id":"local","label":"Local model","base_url":"http://127.0.0.1:8080/v1","models":["research"],"requires_key":false}]
~~~

~~~bash
.venv/bin/scisvc doctor
.venv/bin/scisvc create-client --label researcher
.venv/bin/scisvc serve
~~~

Save the client token when it is shown. Use an independent identity per client. Read capabilities at `http://127.0.0.1:8000/v1/capabilities`, then request `/v1/session` with the client token. A model is contacted only when a translation is explicitly submitted. The [HTTP guide](docs/frontend-integration.md) includes an example.

The portable reader uses `http://127.0.0.1:8765`. Enter the service address `http://127.0.0.1:8000` and your client token in the reader. For a different site, configure its exact `CORS_ORIGINS` value and restart the service.

## Use a hosted model

If authorized, [register an HTTPS provider](docs/operations.md#optional-hosted-provider) and confirm the material and budget before each submission. Supply a temporary model credential only for the [translation POST](docs/frontend-integration.md#using-an-explicit-hosted-provider). The provider may charge. No local language model is required for this configuration.

## Add documents

Use a native Linux environment with unprivileged user namespaces, Bubblewrap and the verified BabelDOC asset set. Follow [operations](docs/operations.md) before running the render check.

~~~bash
uv sync --locked --no-dev --extra pdf --python 3.12
.venv/bin/scisvc doctor --render
~~~

The check creates one temporary page and renders it without model calls. Preflight and rendering use isolated processes. The renderer receives only the selected pages. Choose monolingual or side-by-side PDF output, or both. Scans without a text layer, encrypted documents, forms and embedded attachments are unsupported. Missing isolation or assets disable PDF jobs while leaving text available. Retrieval by paper ID additionally requires a pinned read-only catalog and an explicit publisher host list.

## Reading a result

The bilingual document places the source on the left and the translation on the right. Check the one-based page map and any review reasons before using a claim. Figures, code, equations and references may stay in the source language. Dense measurement grids and examples with colored highlights or boxed tokens can retain their wording and positions so readers can verify the evidence. In a printed contents list, titles with verifiable section labels and page numbers are translated one row at a time. The engine matches citation links to the visible text after reflow. A wrapped citation can have several clickable regions. When the prose moves across a page break, a new, unambiguous reference in the adjacent margin can keep the same destination. Review links whose new positions could not be verified.

The worker checks each translation layer independently. It can translate a sentence around a fixed matrix as one unit and verify the two fragments separately. It flags altered separators between matching operands or indices, unattached accents and code listings whose token sequence could not be verified. The original stays intact. A separate rendering copy can protect commas when a font has an explicit character map, contains index lists and uses commas only in notation. Each output must restore that map before verification. Check the cited page in the original before relying on a formula.

When a table has clear rules and column boundaries, its long answers are translated as complete cells. The engine keeps templates and their experimental examples intact when a caption defines the same fields or a separate shaded box contains several labelled substitution fields. Labelled examples can also retain the exact words marked with underlines and strikethroughs. Captions and nearby prose are translated. A sentence can span multiple text boxes. Each formula must return to the box that owns its glyphs. The service can request one targeted correction for an unfinished clause at a link. Compare flagged fragments with the source.

Terminology counts measure literal matches. A longer expression owns its span. A shorter term is assessed separately when it also appears outside that expression. A consistent translation in a heading and in all matching passages can establish an alternative rendering within the document. For a multiplicative bound, verify which value is the baseline and whether the translation describes the final level or the change.

Embedded experimental outputs and hidden text in illustrations may remain in the source language. A figure retention note applies to regions verified in each requested output. The caption and surrounding text are translated and checked separately.

For a single opposed trend in aligned sentences, the same model can review the verb once. Only a verified replacement verb can change, with the rest of the sentence held fixed. Ambiguous claims still need human review.

A result marked `review` is available to download. For local gaps in the translation, suspected changes to values, or text absent after rendering, each requested PDF must show a verifiable majority of the source prose. The service weights rows by English words and measures visible Chinese text. Missing pages, damaged files, leaked markup and insufficient evidence of a translated majority prevent delivery. Counts of verified rows do not measure semantic accuracy. A selection with no translatable prose is marked `retained_only`.

## Storage and recovery

One service process owns each private data directory. Uploads and results expire after 24 hours by default. Operation receipts allow additional recovery time. After a disconnect, check the original operation key before taking further action. Interrupted tasks are never dispatched automatically after restart. Cancellation and deletion cannot undo material already sent to a provider.

[OpenAPI](docs/openapi.json) · [Deployment and cleanup](docs/operations.md) · [Security boundary](docs/security.md) · [Third-party notices](docs/third-party-notices.md)

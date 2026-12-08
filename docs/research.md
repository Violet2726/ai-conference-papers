# Academic PDF translation: research and decision

Research and validation cut-off: 2026-12-08.

## Decision

Use a FastAPI modular monolith with SQLite, private local files, and a new worker process per PDF task. BabelDOC performs layout-aware PDF parsing and PDF reconstruction; the service owns its public API, BYOK provider handling, credentials, ownership checks, task lifecycle, source resolution, rate and resource limits, retention and frontend contract. No paper database, crawler, second UI, Redis, queue broker or public translation cache is introduced.

The branch pins BabelDOC 0.8.1. This release supports Python 3.11–3.14 and has a Windows x64 wheel. That exact wheel installed successfully on the current Windows/Python 3.12 environment, and the engine processed a real 39-page ICML paper in parse-only mode. [BabelDOC 0.8.1 release](https://github.com/funstory-ai/BabelDOC/releases/tag/v0.8.1) · [PyPI files and metadata](https://pypi.org/project/BabelDOC/0.8.1/)

BabelDOC uses a document intermediate representation, layout detection, paragraph/formula handling, a translator interface, font/subset operations and PDF output reconstruction. This directly fits the layout-preserving PDF path. Its own research describes separating visual layout metadata from semantic text, formula placeholders, context and terminology operations. [BabelDOC paper, ACL 2026 demo](https://aclanthology.org/2026.acl-demo.25/)

## Integration boundary and maintenance risk

PDFMathTranslate-next 2.10.2 documents a single-file `do_translate_async_stream` API with real progress and result events. It currently pins BabelDOC to `>=0.7.1,<0.8.0`; its package also brings a web UI and many provider SDKs that this service does not need. [Python API](https://github.com/PDFMathTranslate-next/PDFMathTranslate-next/blob/main/docs/en/advanced/API/python.md) · [current dependency declarations](https://github.com/PDFMathTranslate-next/PDFMathTranslate-next/blob/main/pyproject.toml)

BabelDOC's own README recommends calling through PDFMathTranslate-next and calls direct BabelDOC APIs internal/unsupported. This branch directly uses BabelDOC 0.8.1's `TranslationConfig` and async event API to avoid the wrapper's unrelated UI/provider dependencies and to control API-key handling, retry policy and cache behavior. That is an explicit upstream API maintenance risk, mitigated by an exact version pin, one adapter in `worker.py`, a checked lockfile and a real parser smoke. An engine update is not automatic; rerun the acceptance procedure before changing the pin.

The upstream OpenAI translator retries rate limits up to 100 times. The service's adapter overrides the request method, disables SDK retries and makes no retry after an uncertain request result. Each task runs in a separate process, uses QPS 1 and no shared translation-text cache. A provider key is sent over stdin to that process and dropped on task completion; it is never in a command line, database or log.

BabelDOC lists current limitations: author/reference parsing may merge sections, line objects and drop caps are unsupported, and very large pages can be skipped. It describes table-text translation as experimental. This service leaves that option off and reports engine errors rather than treating an incomplete output as success. [BabelDOC known issues](https://github.com/funstory-ai/BabelDOC/blob/main/README.md)

## Alternatives assessed

| Candidate | Strengths | Why it is not the first PDF output engine |
|---|---|---|
| Docling | MIT code; structured DoclingDocument output; layout, table and OCR pipelines. | Built primarily for document understanding/export to Markdown/JSON. Preserving the source PDF geometry and producing a bilingual replacement would still require another renderer. Its downloaded models have separate licenses. [Code license](https://github.com/docling-project/docling/blob/main/packages/docling/pyproject.toml) · [model notices](https://github.com/docling-project/docling.rs/blob/master/docs/MODELS_NOTICE.md) |
| MinerU | Broad complex-PDF extraction to Markdown/JSON; current 4.x has multiple accuracy/resource tiers. | Extraction output does not directly satisfy faithful layout-preserving translation. Its current MinerU Open Source License is Apache-2.0 with additional attribution and scale terms for online services. [Repository](https://github.com/opendatalab/MinerU) · [license](https://github.com/opendatalab/MinerU/blob/master/LICENSE.md) |
| GROBID | Scholarly metadata, sections, references and TEI XML; Apache-2.0 source. | Not a PDF typesetting/translation engine; Linux/Java deployment and a separate GPL `pdfalto` binary are extra runtime. [Repository](https://github.com/grobidOrg/grobid) · [pdfalto FAQ](https://github.com/grobidOrg/grobid/blob/master/doc/Frequently-asked-questions.md) |
| Official HTML/LaTeX | Best semantic structure when publishers/authors provide a complete source with clear access rights. | Current main snapshot exposes a stable ID and PDF URL, not a source archive field. This service does not copy data or add a second crawler; all sources enter the same PDF path for now. |

This was a code/document/permission assessment, not a side-by-side accuracy benchmark of all extractors. Only BabelDOC was installed and run on the selected real paper because the alternatives emit different outputs and are not substitutes for a reconstructed PDF. Results and gaps are in [acceptance](acceptance.md).

## Licensing and paper rights

The services code is AGPL-3.0-only because the selected engine and PyMuPDF AGPL build are part of this application. The ONNX model has its own Apache-2.0 model card; fonts and CMaps have distinct licenses. Full notes are in [third-party notices](third-party-notices.md). This choice does not change or relicense the existing `main` branch.

The acceptance paper, “Do Bayesian Neural Networks Actually Behave Like Bayesian Models?”, is a published ICML 2025 paper under CC BY according to its Oxford author repository record. The pinned main record resolves to the same paper. Private use still does not permit bypassing publisher restrictions; each source request requires rights confirmation. [Author repository rights](https://ora.ox.ac.uk/objects/uuid%3Ab264b0b8-26f5-44f9-bb2b-48f5226d47a2) · [PMLR publication agreement](https://proceedings.mlr.press/pmlr-license-agreement.html)

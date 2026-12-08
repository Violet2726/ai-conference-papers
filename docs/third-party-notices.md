# Third-party code, model and font notices

This independent branch is licensed under AGPL-3.0-only. It integrates BabelDOC and PyMuPDF under AGPL-compatible terms. Keeping this branch separate or using an HTTP API does not remove the AGPL source obligations for a deployed network service. Public hosted service is not supported in this release; any network deployment must make the complete corresponding `services` source available as required by AGPL.

## Runtime code and model

| Component | Version/source | License and use |
|---|---|---|
| BabelDOC | 0.8.1, pinned in `uv.lock` | AGPL-3.0. Used for PDF parsing, layout-aware translation, typesetting and PDF generation. [License](https://github.com/funstory-ai/BabelDOC/blob/main/LICENSE) |
| PyMuPDF / MuPDF | 1.28.2, BabelDOC dependency | Dual licensed AGPL-3.0 or Artifex commercial. This branch selects the AGPL option. [License terms](https://pymupdf.io/licensing) |
| DocLayout-YOLO DocStructBench ONNX | downloaded by BabelDOC; file SHA-256 is embedded in the locked engine | The exact ONNX model card declares Apache-2.0; the upstream training-code repo is AGPL-3.0 and is a separate work. [Model card](https://huggingface.co/wybxc/DocLayout-YOLO-DocStructBench-onnx) · [training code](https://github.com/opendatalab/DocLayout-YOLO) |
| OpenAI Python client | pinned by `uv.lock` | Apache-2.0. Used only for OpenAI-compatible Chat Completions transport. [License](https://github.com/openai/openai-python/blob/main/LICENSE) |
| psutil | version in `uv.lock` | BSD-3-Clause. Used to enforce worker RSS limits and terminate descendant processes. [License](https://github.com/giampaolo/psutil/blob/master/LICENSE) |
| FastAPI / Pydantic / HTTPX / Uvicorn / pypdf | versions in `uv.lock` | MIT, BSD, or Apache-family permissive licenses; individual notices are in their installed distribution metadata. |
| Peewee | 4.5.3, BabelDOC dependency | Package metadata omits the license; upstream source license is MIT. [License](https://github.com/coleifer/peewee/blob/master/LICENSE) |
| socksio | 1.0.0, HTTPX SOCKS extra | PyPI classifier and project notice indicate MIT; license metadata is not consistently populated. [PyPI](https://pypi.org/project/socksio/) |

The lock includes transitive numerical/runtime packages such as NumPy, SciPy, scikit-learn, ONNX Runtime and OpenCV; their license files and notices travel with the wheels. Refresh this review whenever `uv.lock` or the engine changes.

## Fonts and CMap assets downloaded by BabelDOC

BabelDOC fetches these public runtime assets, verifies their SHA-3 digests, and stores them under the service cache. They are not vendored into this branch or committed to Git. Their separate terms still apply, including to embedded/subset fonts in output PDFs.

- Go Noto Universal: Unlicense.
- Source Han TrueType and Noto Serif/Sans: SIL Open Font License 1.1.
- LXGW WenKai GB/TC and Fontworks Klee: OFL-1.1.
- MaruBuri: BabelDOC-Assets labels this simply “License”; its linked font upstream identifies the Naver fonts license, allowing commercial use and redistribution with the license notice, but prohibits selling the font files on their own. Preserve that notice if redistributing the font or a product bundling it. [BabelDOC asset list](https://github.com/funstory-ai/BabelDOC-Assets/blob/main/README.md) · [MaruBuri license text](https://github.com/fonts-archive/MaruBuri/blob/main/README.md)
- Adobe CMap resources: BSD-3-Clause, including Adobe's copyright/redistribution notice. [Adobe license](https://github.com/adobe-type-tools/cmap-resources/blob/master/LICENSE.md)

## Paper and model-service rights

The source sample used in parse-only and structural PDF acceptance is an ICML 2025 article whose Oxford repository record states CC BY. Its use here does not change the paper's rights or give this project ownership. [Article rights record](https://ora.ox.ac.uk/objects/uuid%3Ab264b0b8-26f5-44f9-bb2b-48f5226d47a2)

Users must confirm that they have the right to translate each source. User uploads and generated PDFs remain private by default. The BYOK caller is also responsible for the chosen model provider's terms, data retention and cost. The `main` dataset remains under its own existing license boundary and is referenced by commit/hash rather than copied into this branch.

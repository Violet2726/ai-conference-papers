# Third-party components and rights

The service code uses the [GNU Affero General Public License v3](../LICENSE). Users interacting with a modified network service must be offered the corresponding source as specified by section 13. Provide the actual deployed revision, build files and applicable notices. The separate SDK has its own license. A code license does not relicense paper text, downloaded resources or model outputs.

## Runtime

- The base install uses FastAPI, Pydantic, Pydantic Settings, HTTPX and Uvicorn. Distribution versions and hashes are in [uv.lock](../uv.lock). Installed packages include their own license files.
- The PDF extra uses [BabelDOC](https://github.com/funstory-ai/BabelDOC/blob/main/LICENSE) 0.8.1 and [PyMuPDF](https://pymupdf.io/licensing) 1.28.2 under their AGPL terms. The application uses the open source option. Other engine dependencies include OpenCV, ONNX Runtime and psutil. BabelDOC also pulls in a Python model client. The service makes its own bounded HTTPX requests to the operator's registered endpoint.
- [Bubblewrap](https://github.com/containers/bubblewrap) is supplied separately by the operating system. Do not distribute a locally extracted executable as part of this project.
- ReportLab is a test-fixture dependency. It is not required by the running API. Developer tools and tests use their respective licenses.

## Assets and local models

No external fonts, CMaps, model weights or inference binaries are included in the service package. The operator prepares a compatible, read-only BabelDOC cache. The approved inventory is obtained from the locked engine and checked against SHA3-256 digests. Verify the license and origin of each resource before use or redistribution, including when embedding subsets in output files.

- The [DocLayout-YOLO DocStructBench ONNX card](https://huggingface.co/wybxc/DocLayout-YOLO-DocStructBench-onnx) lists Apache-2.0. The [training project](https://github.com/opendatalab/DocLayout-YOLO) is separate.
- The [BabelDOC asset list](https://github.com/funstory-ai/BabelDOC-Assets/blob/main/README.md) links the individual font families. Source Han, Noto Sans and Serif, LXGW WenKai and Klee are listed under the SIL Open Font License. Go Noto Universal uses the Unlicense. Read the separate [MaruBuri terms](https://github.com/fonts-archive/MaruBuri/blob/main/README.md) and [Adobe CMap notices](https://github.com/adobe-type-tools/cmap-resources/blob/master/LICENSE.md).
- The optional local experiment uses [llama.cpp](https://github.com/ggml-org/llama.cpp) and a separately downloaded [Qwen3-4B-Instruct-2507 quantization](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF). See the [upstream Qwen model card](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507) for the Apache-2.0 model license. These components are optional and never downloaded by the API.

## Test material

[The two fixed-response specimens](../tests/fixtures/reference_papers.json) identify the papers, authors, sources and terms. The Chinese strings are adapted test material and have not been independently reviewed. The ACL Findings paper is a separate service specimen and does not change the main-conference catalog scope.

The layout check expects the original [ICML 2025 PMLR article](https://proceedings.mlr.press/v267/pituk25a.html) and [ACL 2023 short paper](https://aclanthology.org/2023.acl-short.133/) obtained separately. No publisher PDFs accompany the code. Consult [PMLR publication terms](https://proceedings.mlr.press/pmlr-license-agreement.html), [ACL Anthology copyright information](https://aclanthology.org/faq/#copyright) and the actual notices on each paper. Preserve attribution and note modifications when reusing content under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

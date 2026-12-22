# Reproducing the service checks

Use a fresh checkout, a new disposable environment and Python 3.12. Commands run from the source root. Test identities are generated in memory. Test scripts create their own temporary data directories, listen on loopback, and do not read the operator's configured provider list. Do not use credentials or a running production data directory.

## Text and recovery

~~~bash
uv sync --locked --python 3.12 --no-dev
.venv/bin/scisvc doctor
.venv/bin/scisvc openapi | cmp - docs/openapi.json
.venv/bin/python -m scripts.http_acceptance
.venv/bin/python -m scripts.recovery_acceptance
~~~

The first HTTP test starts Uvicorn, exercises a CORS preflight, reads capabilities, authenticates a temporary client, translates a public sample using fixed responses, replays the operation, checks the artifact digest and deletes the result. The recovery test discards the response to a submission, restarts its own test instance during another job, and checks that recovery never causes another model request. No model quality can be inferred from these tests.

## Engine and fixtures

~~~bash
uv sync --locked --python 3.12 --extra pdf --group fixtures
.venv/bin/ruff check src scripts tests
.venv/bin/ruff format --check src scripts tests
.venv/bin/python -m pytest -q -m 'not engine'
~~~

For engine tests use a local Linux environment with working unprivileged namespaces. Prepare the cache and binary in [Operations](operations.md). Export SCISVC_TEST_ASSETS and SCISVC_TEST_BWRAP with absolute paths to the cache and Bubblewrap. A skipped engine test is not a pass.

~~~bash
export SCISVC_TEST_ASSETS=/absolute/path/to/babeldoc
export SCISVC_TEST_BWRAP=/usr/bin/bwrap
.venv/bin/python -m pytest -q
.venv/bin/python -m scripts.http_acceptance --pdf \
  --assets "$SCISVC_TEST_ASSETS" --bwrap "$SCISVC_TEST_BWRAP"
~~~

## Optional local experiments

[Public layout inputs](../scripts/layout_acceptance.py) are identified by their digest and original publication. Obtain them separately under the [applicable terms](third-party-notices.md). The layout experiment does not translate. It exercises range extraction, processing and separate checks of the resulting files. Use a new output directory each time.

~~~bash
.venv/bin/python -m scripts.layout_acceptance --sources "$SOURCES" --output "$OUT/layout" \
  --assets "$SCISVC_TEST_ASSETS" --bwrap "$SCISVC_TEST_BWRAP"
~~~

An optional inference check runs a pinned local CPU model on the two public text fixtures, or a selected page of a pinned PDF. It refuses to run outside a loopback-only network namespace. It verifies the [weights](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/tree/a06e946bb6b655725eafa393f4a9745d460374c9) and [llama.cpp executable](https://github.com/ggml-org/llama.cpp/releases/tag/b13595) against the digests in [local_inference.py](../scripts/local_inference.py). Obtain these independently, set SERVER and WEIGHTS to their absolute paths and use a private output directory. Use the Ubuntu x64 CPU release, Qwen3-4B-Instruct-2507-Q4_K_M.gguf, six CPU threads and a context of 8192. Run only where unprivileged namespaces are supported.

~~~bash
unshare --user --map-root-user --net -- bash -ec 'ip link set lo up; exec "$@"' runner \
  .venv/bin/python -m scripts.local_inference --server "$SERVER" --weights "$WEIGHTS" \
  --output "$OUT/inference"
~~~

For the separately sourced PDF add `--document "$SOURCES/icml-2025-x5RQnF7Vw9.pdf" --page 1 --assets "$SCISVC_TEST_ASSETS" --bwrap "$SCISVC_TEST_BWRAP"` and choose a different output path. Read the per-case status, error, usage, quality and digest in measurements.json. A finished experiment may contain a failed translation. The sample size is too small for a general quality conclusion. Independent human review is still needed.

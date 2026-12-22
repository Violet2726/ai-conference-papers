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

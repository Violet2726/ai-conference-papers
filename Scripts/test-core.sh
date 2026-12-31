#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
sdk=${1:?provide the pinned sdk checkout}
python3 Scripts/catalog.py "$sdk"
venv=.builds/venv
dependency='snowballstemmer==3.2.1 --hash=sha256:694eb9753e14fb8ad77297fe440605711166191bdffe332027a36c58b5085d78'
if command -v uv >/dev/null; then
  if [[ ! -x "$venv/bin/python" ]]; then uv venv --python "$(command -v python3)" "$venv"; fi
  echo "$dependency" | uv pip install --quiet --python "$venv/bin/python" --require-hashes -r -
else
  if [[ ! -x "$venv/bin/python" ]]; then python3 -m venv "$venv"; fi
  echo "$dependency" | "$venv/bin/python" -m pip install --disable-pip-version-check --quiet --require-hashes -r -
fi
"$venv/bin/python" Scripts/oracle.py "$sdk"
flags=(-c release)
if [[ $(uname) == Linux && -e "$HOME/.local/include/sqlite3.h" ]]; then
  flags+=(-Xcc "-I$HOME/.local/include" -Xlinker "-L$HOME/.local/lib")
fi
swift test "${flags[@]}"

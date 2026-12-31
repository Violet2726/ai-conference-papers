#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
sdk=${1:?provide the pinned sdk checkout}
python3 Scripts/catalog.py "$sdk"
venv=.builds/venv
if command -v uv >/dev/null; then
  if [[ ! -x "$venv/bin/python" ]]; then uv venv --python "$(command -v python3)" "$venv"; fi
  uv pip install --quiet --python "$venv/bin/python" --require-hashes -r Scripts/requirements.txt
else
  if [[ ! -x "$venv/bin/python" ]]; then python3 -m venv "$venv"; fi
  "$venv/bin/python" -m pip install --disable-pip-version-check --quiet --require-hashes -r Scripts/requirements.txt
fi
"$venv/bin/python" Scripts/oracle.py "$sdk"
flags=(-c release)
if [[ $(uname) == Linux && -e "$HOME/.local/include/sqlite3.h" ]]; then
  flags+=(-Xcc "-I$HOME/.local/include" -Xlinker "-L$HOME/.local/lib")
fi
swift test "${flags[@]}"

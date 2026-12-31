#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .builds
Scripts/build-core.sh host
# Use the same locked Python environment as the compiler and agent.
(
  cd ..
  uv sync --locked --no-install-project --python 3.12
  uv run --no-sync maturin develop --locked --release
)
../.venv/bin/python Scripts/oracle.py "$@"
flags=(-c release -Xlinker "-L$PWD/.builds/native/host")
if [[ $(uname) == Linux && -e "$HOME/.local/include/sqlite3.h" ]]; then
  flags+=(-Xcc "-I$HOME/.local/include" -Xlinker "-L$HOME/.local/lib")
fi
swift test "${flags[@]}"

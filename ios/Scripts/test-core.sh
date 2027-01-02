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
  uv run --no-sync python -m ios.Scripts.oracle "$@"
)
# The external archive is not a SwiftPM input. A distinct link search path
# prevents an incremental host run from testing an older embedded core.
native=$(mktemp -d "$PWD/.builds/native/link.XXXXXXXX")
trap 'rm -f "$native/libconfpapers_core.a"; rmdir "$native"' EXIT
cp .builds/native/host/libconfpapers_core.a "$native/"
flags=(-c release -Xlinker "-L$native")
if [[ $(uname) == Linux && -e "$HOME/.local/include/sqlite3.h" ]]; then
  flags+=(-Xcc "-I$HOME/.local/include" -Xlinker "-L$HOME/.local/lib")
fi
swift test "${flags[@]}"

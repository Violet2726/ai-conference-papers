#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
sdk=${1:?provide the pinned sdk checkout}
python3 Scripts/catalog.py "$sdk"
python3 -m venv .builds/oracle
.builds/oracle/bin/python -m pip install --disable-pip-version-check --quiet snowballstemmer==3.2.1
.builds/oracle/bin/python Scripts/oracle.py "$sdk"
flags=()
if [[ $(uname) == Linux && -e "$HOME/.local/include/sqlite3.h" ]]; then
  flags=(-Xcc "-I$HOME/.local/include" -Xlinker "-L$HOME/.local/lib")
fi
swift test -c release "${flags[@]}"

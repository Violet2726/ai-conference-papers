#!/usr/bin/env bash
set -euo pipefail
: "$ACP_TEST_DATABASE_URL"
cd "$(dirname "$0")/.."
frontend="$(cd ../web && pwd)"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
flags=(-I Sources/CPlatform -L "$PWD/.builds/native/host")
if [[ $(uname) == Linux ]]; then flags+=(-lcrypto); fi
if [[ $(uname) == Linux && -e "$HOME/.local/include/sqlite3.h" ]]; then
  flags+=(-Xcc "-I$HOME/.local/include" -L "$HOME/.local/lib")
fi
swiftc -swift-version 6 -parse-as-library -whole-module-optimization "${flags[@]}" Sources/PapersCore/*.swift \
  Tests/Interop/*.swift -o "$work/Exchange"
# Serve only verified build files on a dynamically assigned loopback port.
python3 -I -B - "$frontend" "$work" <<'PY'
import os
import subprocess
import sys
import threading
from pathlib import Path

web, work = map(Path, sys.argv[1:])
sys.path.insert(0, str(web / "tools"))
from serve import HOST, Handler, LocalServer, Site

Handler.site = Site()
with LocalServer((HOST, 0), Handler) as server:
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        subprocess.run([work / "Exchange", work, "website", str(server.server_port)],
                       env={"PATH": os.environ["PATH"], "no_proxy": HOST}, check=True)
    finally:
        server.shutdown()
        thread.join()
PY
node Tests/Interop/exchange.mjs "$work"

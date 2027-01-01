#!/usr/bin/env bash
set -euo pipefail
if (( $# == 0 )); then
  : "$ACP_TEST_DATABASE_URL"
elif [[ $# != 2 || "$1" != "--publication" || -z "$2" ]]; then
  echo "usage: $0 [--publication https://preview-host]" >&2
  exit 2
fi
cd "$(dirname "$0")/.."
Scripts/build-core.sh host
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
# Use a fresh catalog and isolate the public client from account and database credentials.
python3 -I -B - "$frontend" "$work" "${2:-}" <<'PY'
import os
import subprocess
import sys
import threading
from pathlib import Path

web, work = map(Path, sys.argv[1:3])
if site := sys.argv[3]:
    allow = {"PATH", "HTTPS_PROXY", "https_proxy", "NO_PROXY", "no_proxy", "SSL_CERT_FILE", "SSL_CERT_DIR"}
    os.execve(work / "Exchange", [work / "Exchange", work, "website", site],
              {key: value for key, value in os.environ.items() if key in allow})

# Serve only verified build files on a dynamically assigned loopback port.
sys.path.insert(0, str(web / "tools"))
from serve import HOST, Handler, LocalServer, Site

Handler.site = Site()
with LocalServer((HOST, 0), Handler) as server:
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        subprocess.run([work / "Exchange", work, "website", f"http://{HOST}:{server.server_port}/"],
                       env={"PATH": os.environ["PATH"], "no_proxy": HOST}, check=True)
    finally:
        server.shutdown()
        thread.join()
PY
if (( $# == 0 )); then
  env -i PATH="$PATH" node Tests/Interop/math.mjs | env -i PATH="$PATH" "$work/Exchange" "$work" math
  node Tests/Interop/exchange.mjs "$work"
fi

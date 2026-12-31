#!/usr/bin/env bash
set -euo pipefail
frontend=$(cd "$1" && pwd)
: "$ACP_TEST_DATABASE_URL"
cd "$(dirname "$0")/.."
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
flags=(-I Sources/CPlatform)
if [[ $(uname) == Linux ]]; then flags+=(-lcrypto); fi
if [[ $(uname) == Linux && -e "$HOME/.local/include/sqlite3.h" ]]; then
  flags+=(-Xcc "-I$HOME/.local/include" -L "$HOME/.local/lib")
fi
swiftc -swift-version 6 -parse-as-library -whole-module-optimization "${flags[@]}" Sources/PapersCore/*.swift \
  Tests/Interop/Exchange.swift -o "$work/Exchange"
node Tests/Interop/exchange.mjs "$work" "$frontend"

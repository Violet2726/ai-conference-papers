#!/usr/bin/env bash
# A standalone, reproducible worker module. The web build needs neither
# rustup nor a JavaScript runtime bridge when serving this file.
set -euo pipefail
cd "$(dirname "$0")/../core"
export CARGO_TARGET_WASM32_UNKNOWN_UNKNOWN_RUSTFLAGS="--remap-path-prefix=$(pwd)=/src --remap-path-prefix=$HOME/.cargo=/cargo -C link-arg=--strip-all"
cargo build --release --locked --target wasm32-unknown-unknown

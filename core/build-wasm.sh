#!/usr/bin/env bash
# Ship a standalone worker module. Only the build needs Rust.
set -euo pipefail
cd "$(dirname "$0")"
# Vercel's Linux Node build image does not guarantee a Rust installation.
# Bootstrap in the build sandbox only, never on a developer's machine.
if ! command -v rustup >/dev/null && [[ "${VERCEL:-}" == 1 && "$(uname -sm)" == "Linux x86_64" ]]; then
  dir=$(mktemp -d)
  init="$dir/rustup-init"
  trap 'rm "$init"; rmdir "$dir"' EXIT
  curl -fsSL --retry 3 https://static.rust-lang.org/rustup/archive/1.29.4/x86_64-unknown-linux-gnu/rustup-init -o "$init"
  echo "dd881cd289f588cae10e098b675fe77e2dc66cba7246a2ef2381f33a0f363c13  $init" | sha256sum -c -
  chmod +x "$init"
  "$init" -y --no-modify-path --profile minimal --default-toolchain none
  export PATH="$HOME/.cargo/bin:$PATH"
fi
if ! rustup target list --installed | grep -Fxq wasm32-unknown-unknown; then
  rustup target add wasm32-unknown-unknown
fi
export CARGO_TARGET_WASM32_UNKNOWN_UNKNOWN_RUSTFLAGS="--remap-path-prefix=$(pwd)=/src --remap-path-prefix=$HOME/.cargo=/cargo -C link-arg=--strip-all"
cargo build --release --locked --target wasm32-unknown-unknown

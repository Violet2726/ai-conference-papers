#!/usr/bin/env bash
# Every target is compiled against the same pinned sources and lockfile.
set -euo pipefail
cd "$(dirname "$0")/.."
root="$PWD"
cd ..
case "$1" in
  host) target="$(rustc -vV | sed -n 's/^host: //p')" ;;
  device) target=aarch64-apple-ios ;;
  simulator)
    case "$(uname -m)" in
      x86_64) target=x86_64-apple-ios ;;
      arm64) target=aarch64-apple-ios-sim ;;
      *) exit 64 ;;
    esac ;;
  *) exit 64 ;;
esac
if [[ "$1" != host ]]; then
  export IPHONEOS_DEPLOYMENT_TARGET=26.0
  rustup target add "$target"
fi
out="$root/.builds/native/$1"
mkdir -p "$out"
cargo rustc --manifest-path core/Cargo.toml --locked --release --lib --target "$target" \
  --crate-type staticlib --target-dir "$PWD/core/target"
cp "core/target/$target/release/libconfpapers_core.a" "$out/"
if [[ "$1" != host ]]; then
  python3 "$root/Scripts/math_package.py"
  cp paperdata/release/manifest.json "$root/App/CatalogSeed.json"
fi

#!/usr/bin/env bash
# macOS only. No dependency resolution or changes in the app or SDK trees.
set -euo pipefail
cd "$(dirname "$0")/../.."
out="$1"
mkdir "$out"
node_modules/.bin/prettier --check tools/math/study.ts
node_modules/.bin/tsc --ignoreConfig --module ESNext --target ES2023 --moduleResolution Bundler \
  --allowImportingTsExtensions --noEmit --skipLibCheck --strict --noUncheckedIndexedAccess \
  --types node,vite/client tools/math/study.ts
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
build() {
  local repo="$1" rev="${2:-}" name="${1##*/}"
  # SwiftPM uses the directory basename as the package identity. Keep the
  # probe distinct from its dependency even with identical product names.
  local pkg="$work/$name/Probe" source="$work/vendor/$name"
  mkdir -p "$pkg/Sources/Probe"
  if [[ "$name" == SwiftMath ]]; then
    python3 ios/Scripts/math_package.py "$source"
    rev=$(cat "$source/.papers-managed")
    cp ios/App/FormulaLayout.swift "$pkg/Sources/Probe/"
  else
    git init -q "$source"
    git -C "$source" fetch -q --depth=1 "https://github.com/$repo.git" "$rev"
    git -C "$source" checkout -q --detach "$rev"
    test "$(git -C "$source" rev-parse HEAD)" = "$rev"
  fi
  printf '%s %s\n' "$repo" "$rev" >> "$out/revisions.txt"
  cp tools/math/main.swift "$pkg/Sources/Probe/Runner.swift"
  cat >"$pkg/Package.swift" <<SWIFT
// swift-tools-version: 5.9
import PackageDescription
let package = Package(
    name: "Probe",
    platforms: [.macOS(.v14)],
    dependencies: [.package(path: "../../vendor/$name")],
    targets: [.executableTarget(name: "Probe", dependencies: [.product(name: "$name", package: "$name")])]
)
SWIFT
  swift build -c release --package-path "$pkg"
  du -sk "$pkg"/.build/release/*.bundle "$pkg/.build/release/Probe" | sed "s|$work/||g" >> "$out/sizes.tsv"
}
build mgriebling/SwiftMath
build kostub/iosMath b2b19a892c54c5fd2b6cd87ee60d3339d5587550
node tools/math/study.ts "$out" "$work/SwiftMath" "$work/iosMath"

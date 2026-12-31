#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
: "${GITHUB_RUN_NUMBER:=1}"
: "${GITHUB_SHA:=$(git rev-parse HEAD)}"
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode_26.3.app/Contents/Developer}"
xcodebuild -version
xcrun --sdk iphoneos --show-sdk-version
out="$PWD/.builds"
mkdir -p "$out"
common=(-project Papers.xcodeproj -scheme Papers -derivedDataPath "$out/DerivedData" "CURRENT_PROJECT_VERSION=$GITHUB_RUN_NUMBER")
case "$1" in
  device)
    xcodebuild "${common[@]}" -configuration Release -destination 'generic/platform=iOS' \
      CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO ARCHS=arm64 -quiet build
    product="$out/DerivedData/Build/Products/Release-iphoneos/Papers.app"
    test "$(xcrun lipo -archs "$product/Papers")" = arm64
    xcrun vtool -show-build "$product/Papers" | tee "$out/platform.txt"
    grep -Eq 'platform +IOS$' "$out/platform.txt"
    grep -Eq 'minos +26\.0$' "$out/platform.txt"
    python3 Scripts/package.py "$product" "$out/delivery" "$GITHUB_SHA" "$GITHUB_RUN_NUMBER"
    ;;
  simulator)
    udid="$(xcrun simctl create Papers17 com.apple.CoreSimulator.SimDeviceType.iPhone-17 com.apple.CoreSimulator.SimRuntime.iOS-26-2)"
    trap 'xcrun simctl delete "$udid"' EXIT
    xcrun simctl boot "$udid"
    xcrun simctl bootstatus "$udid" -b
    xcodebuild "${common[@]}" -configuration Debug -destination "platform=iOS Simulator,id=$udid" \
      -resultBundlePath "$out/Tests.xcresult" -parallel-testing-enabled NO -quiet test
    ;;
  *) echo 'Expected device or simulator' >&2; exit 64 ;;
esac

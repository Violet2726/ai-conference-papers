#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
: "${GITHUB_RUN_NUMBER:=1}"
: "${GITHUB_SHA:=$(git rev-parse HEAD)}"
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode_26.6.app/Contents/Developer}"
xcodebuild -version
xcrun --sdk iphoneos --show-sdk-version
out="$PWD/.builds"
mkdir -p "$out"
common=(-project Papers.xcodeproj -scheme Papers -derivedDataPath "$out/DerivedData")
version="CURRENT_PROJECT_VERSION=$GITHUB_RUN_NUMBER"
case "$1" in
  device)
    xcodebuild "${common[@]}" "$version" -configuration Release -destination 'generic/platform=iOS' \
      CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO ARCHS=arm64 -quiet build
    product="$out/DerivedData/Build/Products/Release-iphoneos/Papers.app"
    test "$(xcrun lipo -archs "$product/Papers")" = arm64
    xcrun vtool -show-build "$product/Papers" | tee "$out/platform.txt"
    grep -Eq 'platform +IOS$' "$out/platform.txt"
    grep -Eq 'minos +26\.0$' "$out/platform.txt"
    python3 Scripts/package.py "$product" "$out/delivery" "$GITHUB_SHA" "$GITHUB_RUN_NUMBER"
    ;;
  simulator)
    udid="$(xcrun simctl create Papers17 com.apple.CoreSimulator.SimDeviceType.iPhone-17 com.apple.CoreSimulator.SimRuntime.iOS-26-5)"
    trap 'xcrun simctl delete "$udid"' EXIT
    xcrun simctl boot "$udid"
    destination=(-configuration Debug -destination "platform=iOS Simulator,id=$udid")
    xcodebuild "${common[@]}" "${destination[@]}" "$version" -quiet build-for-testing
    xcrun simctl bootstatus "$udid" -b
    python3 - "$udid" "$out/Preview.mp4" xcodebuild "${common[@]}" "${destination[@]}" "$version" \
      -resultBundlePath "$out/Tests.xcresult" -parallel-testing-enabled NO \
      -test-timeouts-enabled YES -default-test-execution-time-allowance 300 -quiet test-without-building <<'PY'
import signal
import subprocess
import sys
from pathlib import Path

# Keep simctl in the foreground process group so it can finalize the
# capture on SIGINT, and bound its cleanup even if the recorder stalls.
device, recording, *tests = sys.argv[1:]
video = subprocess.Popen(["xcrun", "simctl", "io", device, "recordVideo", "--codec=h264", "--force", recording])
try:
    result = subprocess.run(tests)
finally:
    video.send_signal(signal.SIGINT)
    try:
        video.wait(timeout=15)
    except subprocess.TimeoutExpired:
        video.kill()
        video.wait()
        Path(recording).unlink(missing_ok=True)
        print("Screen recorder stalled. Inspect the XCTest attachments.")
sys.exit(result.returncode)
PY
    xcodebuild "${common[@]}" "${destination[@]}" "CURRENT_PROJECT_VERSION=$((GITHUB_RUN_NUMBER + 1))" -quiet build
    python3 Scripts/check-update.py "$udid" "$out/DerivedData/Build/Products/Debug-iphonesimulator/Papers.app" "$GITHUB_RUN_NUMBER"
    ;;
  *) echo 'Expected device or simulator' >&2; exit 64 ;;
esac

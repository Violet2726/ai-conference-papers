#!/usr/bin/env bash
# A separate iPhone with the accepted version's actual core and app.
# The candidate is the same simulator product tested on a clean installation.
set -euo pipefail
phase='Previously accepted build selection'
cd "$(dirname "$0")/.."
source Scripts/acceptance.sh
out="$PWD/.builds"
old="$out/previous"
version=$(jq -er .build Scripts/baseline.json)
test "$(git -C "$old" rev-parse HEAD)" = "$(jq -er .commit Scripts/baseline.json)"
test "$version" -lt "$GITHUB_RUN_NUMBER"
test -d "$out/reader"
product="$out/Candidate/Papers.app"
test -f "$product/Papers"

cd "$old/ios"
phase='Shared catalog and installation checks in the previous UI test runner'
# These two flows exercise identical controls. Keep the historical app,
# core, PDF and library scenarios intact.
python3 - "$out/../UITests/PapersUITests.swift" <<'PY'
import sys
from pathlib import Path

def scenario(text, name):
    header = "    func " + name + "() throws {"
    before, body = text.split(header)
    steps, after = body.split("\n    }", 1)
    return before + header, steps, "\n    }" + after

driver = Path("UITests/PapersUITests.swift")
current, previous = Path(sys.argv[1]).read_text(), driver.read_text()
for name in ("testCatalogDownload", "testVerifyLocalInstallation"):
    before, _, after = scenario(previous, name)
    previous = before + scenario(current, name)[1] + after
driver.write_text(previous)
PY
git diff --exit-code HEAD -- App Sources Papers.xcodeproj ../core
phase='Previous core, simulator and application build'
Scripts/build-core.sh simulator
created=$(xcrun simctl create PapersUpgrade com.apple.CoreSimulator.SimDeviceType.iPhone-17 com.apple.CoreSimulator.SimRuntime.iOS-26-5)
udid="$created"
timings=true
xcrun simctl boot "$udid"
settings=(-project Papers.xcodeproj -scheme Papers -derivedDataPath "$out/PriorDerivedData"
          "LIBRARY_SEARCH_PATHS=\$(inherited) \"$PWD/.builds/native/simulator\""
          -configuration Release -destination "platform=iOS Simulator,id=$udid"
          "ARCHS=$(uname -m)" ONLY_ACTIVE_ARCH=YES "CURRENT_PROJECT_VERSION=$version" -quiet)
xcodebuild "${settings[@]}" build-for-testing
phase='Previous application installation and catalog preparation'
xcrun simctl bootstatus "$udid" -b
xcrun simctl install "$udid" "$out/PriorDerivedData/Build/Products/Release-iphonesimulator/Papers.app"
data=$(xcrun simctl get_app_container "$udid" io.github.violet2726.papers data)
cd "$out/.."
python3 Scripts/warm-simulator.py "$data"
cd "$old/ios"
phase='Previous application UI tests'
xcodebuild "${settings[@]}" -parallel-testing-enabled NO -resultBundlePath "$out/Previous.xcresult" \
  -only-testing:PapersUITests/PapersUITests/testCatalogDownload \
  -only-testing:PapersUITests/PapersUITests/testPublishedPDFAndOfflineResume \
  -only-testing:PapersUITests/PapersUITests/testSaveAndRelaunchOffline \
  -only-testing:PapersUITests/PapersUITests/testVerifyLocalInstallation \
  -test-timeouts-enabled YES -default-test-execution-time-allowance 900 test-without-building
cd "$out/.."
phase='Historical library and candidate verification'
python3 Scripts/check-update.py "$udid" "$product" "$version" --previous

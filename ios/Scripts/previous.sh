#!/usr/bin/env bash
# A separate iPhone and the accepted version's actual core, app and UI tests.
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
phase='Previous core, simulator and application build'
Scripts/build-core.sh simulator
created=$(xcrun simctl create PapersUpgrade com.apple.CoreSimulator.SimDeviceType.iPhone-17 com.apple.CoreSimulator.SimRuntime.iOS-26-5)
udid="$created"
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

#!/usr/bin/env bash
set -euo pipefail
phase='Apple SDK selection'
cd "$(dirname "$0")/.."
source Scripts/acceptance.sh
: "${GITHUB_RUN_NUMBER:=1}"
: "${GITHUB_SHA:=$(git rev-parse HEAD)}"
export GITHUB_SHA
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode_26.6.app/Contents/Developer}"
xcodebuild -version
xcrun --sdk iphoneos --show-sdk-version
out="$PWD/.builds"
mkdir -p "$out"
phase='Native core build'
time Scripts/build-core.sh "$1"
common=(-project Papers.xcodeproj -scheme Papers -derivedDataPath "$out/DerivedData"
        "LIBRARY_SEARCH_PATHS=\$(inherited) \"$out/native/$1\"")
version="CURRENT_PROJECT_VERSION=$GITHUB_RUN_NUMBER"
case "$1" in
  device)
    phase='Device build'
    time xcodebuild "${common[@]}" "$version" -configuration Release -destination 'generic/platform=iOS' \
      CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO ARCHS=arm64 -quiet build
    phase='Device architecture and platform checks'
    product="$out/DerivedData/Build/Products/Release-iphoneos/Papers.app"
    test "$(xcrun lipo -archs "$product/Papers")" = arm64
    xcrun vtool -show-build "$product/Papers" | tee "$out/platform.txt"
    grep -Eq 'platform +IOS$' "$out/platform.txt"
    grep -Eq 'minos +26\.0$' "$out/platform.txt"
    phase='Unsigned package verification'
    python3 Scripts/package.py "$product" "$out/delivery" "$GITHUB_SHA" "$GITHUB_RUN_NUMBER"
    ;;
  simulator)
    phase='Simulator creation'
    created="$(xcrun simctl create Papers17 com.apple.CoreSimulator.SimDeviceType.iPhone-17 com.apple.CoreSimulator.SimRuntime.iOS-26-5)"
    udid="$created"
    timings=true
    xcrun simctl boot "$udid"
    # Release normally requests both simulator slices. The Rust archive and
    # this simulator run on the host architecture, independently of iphoneos.
    phase='Simulator build and platform checks'
    arch="$(uname -m)"
    xcrun lipo "$out/native/simulator/libconfpapers_core.a" -verify_arch "$arch"
    destination=(-configuration Release -destination "platform=iOS Simulator,id=$udid" "ARCHS=$arch" ONLY_ACTIVE_ARCH=YES)
    time xcodebuild "${common[@]}" "${destination[@]}" "$version" -quiet build-for-testing
    product="$out/DerivedData/Build/Products/Release-iphonesimulator/Papers.app"
    test "$(xcrun lipo -archs "$product/Papers")" = "$arch"
    xcrun vtool -show-build "$product/Papers" | tee "$out/simulator.txt"
    grep -Eq 'platform +IOSSIMULATOR$' "$out/simulator.txt"
    phase='Installation and offline catalog preparation'
    xcrun simctl bootstatus "$udid" -b
    xcrun simctl install "$udid" "$product"
    data="$(xcrun simctl get_app_container "$udid" io.github.violet2726.papers data)"
    python3 Scripts/warm-simulator.py "$data"
    tests=(-parallel-testing-enabled NO)
    if [[ -d "$out/reader" ]]; then
      phase='Reader PDF preparation'
      ../.venv/bin/python Scripts/reader-editions.py "$out/reader" "$data"
    else
      tests+=("-skip-testing:PapersUITests/PapersUITests/testTranslatedEditions"
              "-skip-testing:PapersUITests/PapersUITests/testFullTranslation")
    fi
    phase='Native UI tests'
    time xcodebuild "${common[@]}" "${destination[@]}" "$version" \
      "${tests[@]}" -resultBundlePath "$out/Tests.xcresult" \
      -test-timeouts-enabled YES -default-test-execution-time-allowance 900 -quiet test-without-building
    phase='Candidate preservation and upgrade build'
    # Preserve the actual candidate for the historical upgrade. The next
    # command rebuilds in place with a different CFBundleVersion.
    if [[ -d "$out/reader" ]]; then
      mkdir -p "$out/Candidate"
      ditto "$product" "$out/Candidate/Papers.app"
    fi
    xcodebuild "${common[@]}" "${destination[@]}" "CURRENT_PROJECT_VERSION=$((GITHUB_RUN_NUMBER + 1))" -quiet build
    phase='In-place upgrade verification'
    python3 Scripts/check-update.py "$udid" "$product" "$GITHUB_RUN_NUMBER"
    ;;
  *) echo 'Expected device or simulator' >&2; exit 64 ;;
esac

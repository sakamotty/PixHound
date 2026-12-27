#!/bin/bash
set -euo pipefail
task_root="$(cd -- "$(dirname -- "$0")/.." && pwd)"
task_cache="/private/tmp/ImageCollector-public-live-check/cache"
task_bundle="test.imagecollector.public.live"
task_action="test"
task_browser_runtime=""
task_windowless=0
task_launcher_name="launch-manual-auth.sh"
task_seed_json='{"count": 1, "maximumCandidates": 12, "pageImages": 0, "siblingPages": 0, "openPreview": false}'
# Prepare an isolated app for a human-operated real-site authentication check, without XCTest automation.
if [[ "${1:-}" == "--prepare-manual-auth" ]]; then
  shift
  task_bundle="test.imagecollector.public.manual-auth"
  task_action="build-for-testing"
  task_cache="/private/tmp/ImageCollector-public-manual-auth-check/cache"
  task_seed_json='{"count": 1, "maximumCandidates": 12, "pageImages": 0, "siblingPages": 0, "openPreview": false, "parentDirectory": "/private/tmp/ImageCollector-public-manual-auth-check/images"}'
fi
if [[ "${1:-}" == "--prepare-windowless" ]]; then
  shift
  task_bundle="test.imagecollector.public.windowless"
  task_action="build-for-testing"
  task_cache="/private/tmp/ImageCollector-public-windowless-check/cache"
  task_seed_json='{"count": 1, "maximumCandidates": 12, "pageImages": 0, "siblingPages": 0, "openPreview": false, "parentDirectory": "/private/tmp/ImageCollector-public-windowless-check/images"}'
  task_windowless=1
  task_launcher_name="launch-windowless.sh"
fi
task_default_derived="${TMPDIR:-/tmp}/ImageCollector-Public-LiveUIBuild"
if [[ "$task_action" == "build-for-testing" ]]; then
  task_default_derived="${TMPDIR:-/tmp}/ImageCollector-Public-ManualAuthBuild"
fi
if [[ "$task_windowless" == 1 ]]; then
  task_default_derived="${TMPDIR:-/tmp}/ImageCollector-Public-WindowlessBuild"
fi
task_derived="${IMAGE_COLLECTOR_UI_DERIVED_DATA:-$task_default_derived}"
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p -- "$task_cache"
# The test app embeds its own Python, so the cache needs no runtime.
# Seed only the isolated test domain. Keep number entry independent of the user's IME.
task_seed="$(printf '%s' "$task_seed_json" | xxd -p | tr -d '\n')"
/usr/bin/defaults write "$task_bundle" searchConfiguration -data "$task_seed"
xcodebuild -project "$task_root/PixHound.xcodeproj" -scheme ImageCollectorUITests \
  -derivedDataPath "$task_derived" -destination "platform=macOS,arch=$(uname -m)" \
  -parallel-testing-enabled NO ONLY_ACTIVE_ARCH=YES \
  -skip-testing:ImageCollectorUITests/LiveSearchTests/testDeterministicDuplicateReview \
  "$@" -configuration Debug APP_BUNDLE_IDENTIFIER="$task_bundle" 'APP_DISPLAY_NAME=Image Collector Test' \
  APP_CACHE_DIRECTORY="$task_cache" "$task_action"
if [[ "$task_action" == "build-for-testing" ]]; then
  # The launcher checks identity/cache; Finder also uses the embedded browser by default.
  task_app="$task_derived/Build/Products/Debug/Image Collector Test.app"
  if [[ "$task_windowless" == 1 ]]; then
    task_browser_runtime="$task_app/Contents/Frameworks/Browser.app/Contents/MacOS/Electron"
  fi
  task_launcher="$task_derived/$task_launcher_name"
  /bin/bash "$task_root/scripts/write-manual-auth-launcher.sh" "$task_launcher" "$task_app" "$task_bundle" "$task_cache" "$task_browser_runtime"
  printf 'Launch the isolated browser check: %q\n' "$task_launcher"
fi

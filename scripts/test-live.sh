#!/bin/bash
set -euo pipefail
task_root="$(cd -- "$(dirname -- "$0")/.." && pwd)"
task_cache="/private/tmp/ImageCollector-public-live-check/cache"
task_bundle="test.imagecollector.public.live"
task_action="test"
task_seed_json='{"count": 1, "maximumCandidates": 12, "pageImages": 0, "siblingPages": 0, "openPreview": false}'
# Prepare an isolated app for a human-operated real-site authentication check, without XCTest automation.
if [[ "${1:-}" == "--prepare-manual-auth" ]]; then
  shift
  task_bundle="test.imagecollector.public.manual-auth"
  task_action="build-for-testing"
  task_cache="/private/tmp/ImageCollector-public-manual-auth-check/cache"
  task_seed_json='{"count": 1, "maximumCandidates": 12, "pageImages": 0, "siblingPages": 0, "openPreview": false, "parentDirectory": "/private/tmp/ImageCollector-public-manual-auth-check/images"}'
fi
task_derived="${IMAGE_COLLECTOR_UI_DERIVED_DATA:-${TMPDIR:-/tmp}/ImageCollector-Public-LiveUIBuild}"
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
  APP_BUNDLE_IDENTIFIER="$task_bundle" 'APP_DISPLAY_NAME=Image Collector Test' \
  -skip-testing:ImageCollectorUITests/LiveSearchTests/testDeterministicDuplicateReview \
  "$@" "$task_action"

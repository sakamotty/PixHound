#!/bin/bash
set -euo pipefail
task_root="$(cd -- "$(dirname -- "$0")/.." && pwd)"
task_cache="/private/tmp/ImageCollector-public-live-check/cache"
task_derived="${IMAGE_COLLECTOR_UI_DERIVED_DATA:-${TMPDIR:-/tmp}/ImageCollector-Public-LiveUIBuild}"
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p -- "$task_cache"
# The test app embeds its own Python, so the cache needs no runtime.
# Seed only the isolated test domain. Keep number entry independent of the user's IME.
task_seed="$(printf '%s' '{"count": 1, "maximumCandidates": 12, "pageImages": 0, "siblingPages": 0, "openPreview": false}' | xxd -p | tr -d '\n')"
/usr/bin/defaults write test.imagecollector.public.live searchConfiguration -data "$task_seed"
xcodebuild -project "$task_root/PixHound.xcodeproj" -scheme ImageCollectorUITests \
  -derivedDataPath "$task_derived" -destination "platform=macOS,arch=$(uname -m)" \
  -parallel-testing-enabled NO ONLY_ACTIVE_ARCH=YES \
  APP_BUNDLE_IDENTIFIER=test.imagecollector.public.live 'APP_DISPLAY_NAME=Image Collector Test' \
  -skip-testing:ImageCollectorUITests/LiveSearchTests/testDeterministicDuplicateReview \
  "$@" test

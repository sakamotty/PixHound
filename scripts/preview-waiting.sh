#!/bin/bash
# Build an isolated app showing the production waiting view with test events.
set -euo pipefail
task_root="$(cd -- "$(dirname -- "$0")/.." && pwd)"
task_work="$(mktemp -d /private/tmp/ImageCollector-waiting-preview.XXXXXX)"
task_source="$task_work/source"
task_derived="$task_work/build"
task_name="$(sed -n 's/^APP_DISPLAY_NAME = //p' "$task_root/Configuration/Branding.xcconfig") Preview"
task_runtime="${IMAGE_COLLECTOR_RUNTIME_WORK:-$task_root/.build/python-runtime}"
task_python="${IMAGE_COLLECTOR_TEST_PYTHON:-$task_root/build/${task_name% Preview}.app/Contents/Resources/Python/bin/python3}"
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"
mkdir -p -- "$task_source"
# Copy only source/build inputs, never caches, profiles, user images or the git directory.
for task_input in ImageCollector Configuration PixHound.xcodeproj scripts Tests LICENSE; do
  ditto "$task_root/$task_input" "$task_source/$task_input"
done
cp "$task_root/Tests/WaitingPreviewApp.swift" "$task_source/ImageCollector/ImageCollectorApp.swift"
cat "$task_root/Tests/WaitingPreviewModel.swift" >> "$task_source/ImageCollector/SearchModel.swift"
"$task_python" -B "$task_root/Tests/waiting_preview_states.py" \
  --engine "$task_root/ImageCollector/Resources/Engine" --output "$task_source/ImageCollector/Resources/Engine"
"$DEVELOPER_DIR/usr/bin/xcodebuild" -project "$task_source/PixHound.xcodeproj" -scheme ImageCollector \
  -configuration Release -derivedDataPath "$task_derived" ARCHS="$(uname -m)" ONLY_ACTIVE_ARCH=NO \
  APP_BUNDLE_IDENTIFIER=test.imagecollector.waiting-preview "APP_DISPLAY_NAME=$task_name" \
  "IMAGE_COLLECTOR_RUNTIME_WORK=$task_runtime" build
printf '\nPreview app: %s\n' "$task_derived/Build/Products/Release/$task_name.app"

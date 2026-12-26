#!/bin/bash
set -euo pipefail
task_root="$(cd -- "$(dirname -- "$0")/.." && pwd)"
task_name="$(sed -n 's/^APP_DISPLAY_NAME = //p' "$task_root/Configuration/Branding.xcconfig")"
# By default, test with the Python embedded in the app that scripts/build.sh made.
task_python="${IMAGE_COLLECTOR_TEST_PYTHON:-$task_root/build/${task_name}.app/Contents/Resources/Python/bin/python3}"
if [[ ! -x "$task_python" ]]; then
  printf 'Python for the tests not found: %s\nRun ./scripts/build.sh first, or set IMAGE_COLLECTOR_TEST_PYTHON.\n' "$task_python" >&2
  exit 1
fi
task_build="${IMAGE_COLLECTOR_TEST_BUILD:-${TMPDIR:-/tmp}/ImageCollector-Public-tests}"
mkdir -p -- "$task_build"
export PYTHONDONTWRITEBYTECODE=1
"$task_python" -B -m unittest discover -s "$task_root/ImageCollector/Resources/Engine/upstream" -p 'test_person_images.py' -q
"$task_python" -B -m unittest discover -s "$task_root/Tests" -p 'test_*.py' -q
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"
xcrun swiftc "$task_root/ImageCollector/Localization.swift" "$task_root/ImageCollector/Configuration.swift" "$task_root/ImageCollector/EngineEvent.swift" "$task_root/Tests/ConfigurationChecks.swift" -o "$task_build/configuration-checks"
"$task_build/configuration-checks"
xcrun swiftc "$task_root/ImageCollector/AppIdentity.swift" "$task_root/ImageCollector/EngineProcess.swift" "$task_root/Tests/ProcessChecks.swift" -o "$task_build/process-checks"
"$task_build/process-checks"
xcrun swiftc "$task_root/ImageCollector/Localization.swift" "$task_root/ImageCollector/AppIdentity.swift" "$task_root/Tests/LocalizationChecks.swift" -o "$task_build/localization-checks"
"$task_build/localization-checks" "$task_root/ImageCollector/Resources/ja.lproj/Localizable.strings" "$task_root/ImageCollector/Resources/en.lproj/Localizable.strings"
xcrun swiftc "$task_root/ImageCollector/Localization.swift" "$task_root/ImageCollector/AppIdentity.swift" "$task_root/ImageCollector/Configuration.swift" "$task_root/ImageCollector/EngineEvent.swift" "$task_root/ImageCollector/EngineProcess.swift" "$task_root/ImageCollector/SearchModel.swift" "$task_root/Tests/DestinationFlowChecks.swift" -o "$task_build/destination-flow-checks"
"$task_build/destination-flow-checks"

xcrun swiftc "$task_root/ImageCollector/WindowFramePersistence.swift" "$task_root/Tests/WindowFrameChecks.swift" -o "$task_build/window-frame-checks"
"$task_build/window-frame-checks"

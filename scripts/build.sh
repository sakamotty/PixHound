#!/bin/bash
set -euo pipefail
task_root="$(cd -- "$(dirname -- "$0")/.." && pwd)"
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"
task_name="$(sed -n 's/^APP_DISPLAY_NAME = //p' "$task_root/Configuration/Branding.xcconfig")"
task_derived="${IMAGE_COLLECTOR_DERIVED_DATA:-${task_root}/.build}"
# The embedded Python is per architecture: build arm64 or x86_64 (default: this Mac's).
task_arch="${1:-${IMAGE_COLLECTOR_ARCH:-$(uname -m)}}"
case "$task_arch" in arm64|x86_64) ;; *) echo "usage: $0 [arm64|x86_64]" >&2; exit 2 ;; esac
xcodebuild -project "$task_root/PixHound.xcodeproj" -scheme ImageCollector -configuration Release -derivedDataPath "$task_derived" \
  ARCHS="$task_arch" ONLY_ACTIVE_ARCH=NO build
mkdir -p -- "$task_root/build"
rm -rf -- "$task_root/build/${task_name}.app"
ditto "$task_derived/Build/Products/Release/${task_name}.app" "$task_root/build/${task_name}.app"
xattr -cr "$task_root/build/${task_name}.app"
codesign --verify --deep --strict "$task_root/build/${task_name}.app"
# The app is distributed: it must not carry this Mac's user name or folders (debug info records them).
task_leaks="$(find "$task_root/build/${task_name}.app" -type f -exec grep -laF -e "$HOME/" -e "$task_root/" {} + || true)"
if [[ -n "$task_leaks" ]]; then
  printf 'Local paths found in the built app:\n%s\n' "$task_leaks" >&2
  exit 1
fi
if [[ "$task_arch" == "$(uname -m)" ]]; then
  "$task_root/build/${task_name}.app/Contents/Resources/Python/bin/python3" -E -s -B -c 'import PIL.Image, greenlet, playwright.sync_api'
fi
echo "$task_root/build/${task_name}.app"

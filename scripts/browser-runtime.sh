#!/bin/bash
# Development prototype only. Never install a browser at application launch.
set -euo pipefail
task_root="$(cd -- "$(dirname -- "$0")/.." && pwd)"
source "$task_root/scripts/browser-runtime.env"
task_arch="${1:-$(uname -m)}"
case "$task_arch" in arm64) task_archive_arch=arm64 ;; x86_64) task_archive_arch=x64 ;; *) exit 2 ;; esac
task_work="${IMAGE_COLLECTOR_BROWSER_RUNTIME_WORK:-$task_root/.build/browser-runtime}"
task_archive="electron-v${BROWSER_RUNTIME_VERSION}-darwin-${task_archive_arch}.zip"
task_hash_name="BROWSER_RUNTIME_SHA256_$task_arch"
task_expected="${!task_hash_name}"
mkdir -p -- "$task_work"
task_work="$(cd -- "$task_work" && pwd)"
if [[ ! -f "$task_work/$task_archive" ]]; then
  task_download="$(mktemp "$task_work/download.XXXXXX")"
  trap 'rm -f -- "$task_download"' EXIT
  curl --fail --location --silent --show-error \
    "https://github.com/electron/electron/releases/download/v${BROWSER_RUNTIME_VERSION}/${task_archive}" \
    -o "$task_download"
  if [[ "$(shasum -a 256 "$task_download" | cut -d' ' -f1)" != "$task_expected" ]]; then
    printf '%s\n' 'Browser runtime checksum mismatch' >&2
    exit 1
  fi
  mv -- "$task_download" "$task_work/$task_archive"
  trap - EXIT
fi
task_actual="$(shasum -a 256 "$task_work/$task_archive" | cut -d' ' -f1)"
if [[ "$task_actual" != "$task_expected" ]]; then
  rm -f -- "$task_work/$task_archive"
  printf '%s\n' 'Browser runtime checksum mismatch' >&2
  exit 1
fi
task_stage="$task_work/$task_arch"
if [[ ! -x "$task_stage/Electron.app/Contents/MacOS/Electron" || ! -f "$task_stage/.stamp" || "$(cat "$task_stage/.stamp")" != "$task_expected" ]]; then
  task_temporary="$(mktemp -d "$task_work/stage.XXXXXX")"
  trap 'rm -rf -- "$task_temporary"' EXIT
  ditto -xk "$task_work/$task_archive" "$task_temporary"
  printf '%s\n' "$task_expected" > "$task_temporary/.stamp"
  rm -rf -- "$task_stage"
  mv -- "$task_temporary" "$task_stage"
  trap - EXIT
fi
printf '%s\n' "$task_stage/Electron.app/Contents/MacOS/Electron"

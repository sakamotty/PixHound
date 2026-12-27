#!/bin/bash
# Fetch a pinned browser for builds, or embed it during Xcode's build. Never run at app launch.
set -euo pipefail
task_root="$(cd -- "$(dirname -- "$0")/.." && pwd)"
source "$task_root/scripts/browser-runtime.env"
task_work="${IMAGE_COLLECTOR_BROWSER_RUNTIME_WORK:-$task_root/.build/browser-runtime}"
mkdir -p -- "$task_work"
task_work="$(cd -- "$task_work" && pwd)"
if [[ -z "${IMAGE_COLLECTOR_BROWSER_BUILD_LOCKED:-}" ]]; then
  IMAGE_COLLECTOR_BROWSER_BUILD_LOCKED=1 exec /usr/bin/lockf -k "$task_work/.lock" "$0" "$@"
fi
prepare() (
  local arch="$1" archive_arch expected hash_name archive actual stage temporary="" download=""
  trap '[[ -z "$download" ]] || rm -f -- "$download"; [[ -z "$temporary" ]] || rm -rf -- "$temporary"' EXIT
  case "$arch" in arm64) archive_arch=arm64 ;; x86_64) archive_arch=x64 ;; *) return 2 ;; esac
  hash_name="BROWSER_RUNTIME_SHA256_$arch"; expected="${!hash_name}"
  archive="electron-v${BROWSER_RUNTIME_VERSION}-darwin-${archive_arch}.zip"
  if [[ ! -f "$task_work/$archive" ]]; then
    download="$(mktemp "$task_work/download.XXXXXX")"
    curl --fail --location --silent --show-error \
      "https://github.com/electron/electron/releases/download/v${BROWSER_RUNTIME_VERSION}/${archive}" -o "$download"
    if [[ "$(shasum -a 256 "$download" | cut -d' ' -f1)" != "$expected" ]]; then
      rm -f -- "$download"
      printf '%s\n' 'Browser runtime checksum mismatch' >&2; return 1
    fi
    mv -- "$download" "$task_work/$archive"
    download=""
  fi
  actual="$(shasum -a 256 "$task_work/$archive" | cut -d' ' -f1)"
  if [[ "$actual" != "$expected" ]]; then
    rm -f -- "$task_work/$archive"
    printf '%s\n' 'Browser runtime checksum mismatch' >&2; return 1
  fi
  stage="$task_work/$arch"
  if [[ ! -x "$stage/Electron.app/Contents/MacOS/Electron" || ! -f "$stage/.stamp" || "$(cat "$stage/.stamp")" != "$expected" ]]; then
    temporary="$(mktemp -d "$task_work/stage.XXXXXX")"
    ditto -xk "$task_work/$archive" "$temporary"
    printf '%s\n' "$expected" > "$temporary/.stamp"
    rm -rf -- "$stage"
    mv -- "$temporary" "$stage"
  fi
  printf '%s\n' "$stage/Electron.app/Contents/MacOS/Electron"
)
if [[ "${1:-}" == embed ]]; then
  read -r -a task_archs <<< "${ARCHS:-}"
  [[ "${#task_archs[@]}" -eq 1 ]] || { printf '%s\n' 'Build one browser architecture at a time.' >&2; exit 2; }
  task_executable="$(prepare "${task_archs[0]}")"
  task_python="$("$task_root/scripts/python-runtime.sh" host)"
  "$task_python" -I -B "$task_root/scripts/embed-browser.py" "$task_executable" "${task_archs[0]}"
else
  prepare "${1:-$(uname -m)}"
fi

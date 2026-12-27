#!/bin/bash
# Generate a launcher that refuses a replaced test app, including reused derived-data paths.
set -euo pipefail
[[ "$#" -eq 4 || "$#" -eq 5 ]] || exit 2
task_launcher="$1"
task_app="$2"
task_bundle="$3"
task_cache="$4"
task_runtime="${5:-}"
{
  printf '#!/bin/bash\nset -euo pipefail\n'
  printf 'task_app=%q\ntask_bundle=%q\ntask_cache=%q\n' "$task_app" "$task_bundle" "$task_cache"
  printf 'task_runtime=%q\n' "$task_runtime"
  cat <<'LAUNCHER'
task_info="$task_app/Contents/Info.plist"
if [[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$task_info")" != "$task_bundle" ||
      "$(/usr/libexec/PlistBuddy -c 'Print :ImageCollectorCacheDirectory' "$task_info")" != "$task_cache" ]]; then
  printf '%s\n' 'The test app changed. Prepare the isolated test app again.' >&2
  exit 1
fi
task_executable="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$task_info")"
if [[ -n "$task_runtime" ]]; then
  [[ -x "$task_runtime" ]] || { printf '%s\n' 'The prototype browser runtime is missing.' >&2; exit 1; }
  exec /usr/bin/env IMAGE_COLLECTOR_CACHE="$task_cache" IMAGE_COLLECTOR_WINDOWLESS_BROWSER=1 \
    IMAGE_COLLECTOR_BROWSER_EXECUTABLE="$task_runtime" "$task_app/Contents/MacOS/$task_executable"
fi
exec /usr/bin/env IMAGE_COLLECTOR_CACHE="$task_cache" IMAGE_COLLECTOR_HIDDEN_BROWSER=1 \
  "$task_app/Contents/MacOS/$task_executable"
LAUNCHER
} > "$task_launcher"
chmod +x "$task_launcher"

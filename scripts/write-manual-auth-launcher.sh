#!/bin/bash
# Generate a launcher that refuses a replaced test app, including reused derived-data paths.
set -euo pipefail
[[ "$#" -eq 4 ]] || exit 2
task_launcher="$1"
task_app="$2"
task_bundle="$3"
task_cache="$4"
{
  printf '#!/bin/bash\nset -euo pipefail\n'
  printf 'task_app=%q\ntask_bundle=%q\ntask_cache=%q\n' "$task_app" "$task_bundle" "$task_cache"
  cat <<'LAUNCHER'
task_info="$task_app/Contents/Info.plist"
if [[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$task_info")" != "$task_bundle" ||
      "$(/usr/libexec/PlistBuddy -c 'Print :ImageCollectorCacheDirectory' "$task_info")" != "$task_cache" ]]; then
  printf '%s\n' 'The test app changed. Run scripts/test-live.sh --prepare-manual-auth again.' >&2
  exit 1
fi
task_executable="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$task_info")"
exec /usr/bin/env IMAGE_COLLECTOR_CACHE="$task_cache" IMAGE_COLLECTOR_HIDDEN_BROWSER=1 \
  "$task_app/Contents/MacOS/$task_executable"
LAUNCHER
} > "$task_launcher"
chmod +x "$task_launcher"

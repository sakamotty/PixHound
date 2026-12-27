#!/bin/bash
set -euo pipefail
task_root="$(cd -- "$(dirname -- "$0")" && pwd)"
: "${IMAGE_COLLECTOR_BROWSER_EXECUTABLE:?windowless browser runtime is missing}"
unset ELECTRON_RUN_AS_NODE NODE_OPTIONS
task_browser_resources="$(dirname -- "$IMAGE_COLLECTOR_BROWSER_EXECUTABLE")/../Resources"
if [[ -f "$task_browser_resources/app/package.json" ]]; then
  exec "$IMAGE_COLLECTOR_BROWSER_EXECUTABLE" "$@"
fi
exec "$IMAGE_COLLECTOR_BROWSER_EXECUTABLE" "$task_root/windowless_host.js" "$@"

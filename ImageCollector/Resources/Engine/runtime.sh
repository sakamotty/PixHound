#!/bin/bash
set -euo pipefail

task_engine="$(cd -- "$(dirname -- "$0")" && pwd)"
task_cache="${IMAGE_COLLECTOR_CACHE:-${HOME}/Library/Caches/PixHound-Public}"
mkdir -p -- "$task_cache"

# Development and tests may run the engine with another Python that already has its packages.
task_python="${IMAGE_COLLECTOR_PYTHON:-}"
if [[ -n "$task_python" ]]; then
  exec "$task_python" -u "$task_engine/bootstrap.py" --cache "$task_cache" "$@"
fi

# The app embeds its own Python with Pillow and Playwright, built by scripts/python-runtime.sh.
task_python="$task_engine/../Python/bin/python3"
if [[ ! -x "$task_python" ]]; then
  printf '%s\n' '{"event":"error","message_key":"runtime.python_missing"}' >&2
  exit 2
fi
# Ignore the user's Python environment variables and site-packages, and never write into the app.
exec "$task_python" -E -s -B -u "$task_engine/bootstrap.py" --cache "$task_cache" "$@"

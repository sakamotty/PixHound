#!/bin/bash
set -euo pipefail

# Playwright supplies its defaults before our arguments. Chrome otherwise uses
# only the last --disable-features switch, so merge every value before exec.
image_collector_chrome_arguments() {
  local task_disabled_features=""
  local task_argument task_value
  task_chrome_args=()
  for task_argument in "$@"; do
    case "$task_argument" in
      --disable-features=*)
        task_value="${task_argument#--disable-features=}"
        if [[ -n "$task_value" ]]; then
          task_disabled_features="${task_disabled_features:+${task_disabled_features},}${task_value}"
        fi
        ;;
      *) task_chrome_args+=("$task_argument") ;;
    esac
  done
  case ",${task_disabled_features}," in
    *,MacAppCodeSignClone,*) ;;
    *) task_disabled_features="${task_disabled_features:+${task_disabled_features},}MacAppCodeSignClone" ;;
  esac
  task_chrome_args+=("--disable-features=${task_disabled_features}")
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  image_collector_chrome_arguments "$@"
  exec "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" "${task_chrome_args[@]}"
fi

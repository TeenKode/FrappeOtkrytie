#!/usr/bin/env bash
# CI orchestrator. Both lanes use the same runner's local Docker daemon; neither
# exports an image. The independent inventory is read-only and mounts no site.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
upstream=${1:?pinned official frappe_docker checkout}
: "${RUNNER_TEMP:?private CI scratch directory}"
mode=${SERIAL_REFERENCE:-false}
case "$mode" in true|false) ;; *) echo 'Invalid serial_reference' >&2; exit 2;; esac

timed() {
  local name=$1 start=$SECONDS status=0
  shift
  "$@" || status=$?
  local msg="Phase $name: $((SECONDS-start))s, exit=$status"
  printf '%s\n' "$msg"
  if [[ -n ${GITHUB_STEP_SUMMARY:-} ]]; then printf '%s\n\n' "$msg" >>"$GITHUB_STEP_SUMMARY"; fi
  return "$status"
}
inventory() { timed inventory bash "$root/scripts/inventory.sh" otkrytie:smoke "$RUNNER_TEMP/runtime-inventory"; }
clean() { timed clean-site bash "$root/scripts/smoke.sh" "$upstream" otkrytie:smoke; }
baseline() { timed baseline bash "$root/scripts/build_image.sh" "$upstream" otkrytie:baseline --baseline; }

if [[ $mode == true ]]; then
  inventory
  clean
  baseline
else
  # Wait for inventory before starting the second export: it avoids stacking the
  # two largest temporary disk users. The separate synthetic site may keep running.
  clean & clean_pid=$!
  lane_status=0
  (inventory && baseline) || lane_status=$?
  clean_status=0
  wait "$clean_pid" || clean_status=$?
  if (( clean_status || lane_status )); then
    printf 'Mandatory gates failed: clean-site=%d, inventory/baseline=%d\n' "$clean_status" "$lane_status" >&2
    exit 1
  fi
fi
printf 'Combined gates (%s): %ss elapsed\n' "$([[ $mode == true ]] && echo sequential || echo parallel)" "$SECONDS"

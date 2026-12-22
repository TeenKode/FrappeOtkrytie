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
inventory() {
  timed inventory bash "$root/scripts/inventory.sh" otkrytie:smoke "$RUNNER_TEMP/runtime-inventory" || return "$?"
  # Keep valid inventory available for diagnosing a separate clean-site/baseline
  # failure. Do not archive partial input if the inventory itself did not pass.
  if [[ -n ${GITHUB_OUTPUT:-} ]]; then printf 'inventory_ok=true\n' >>"$GITHUB_OUTPUT"; fi
}
clean() { timed clean-site bash "$root/scripts/smoke.sh" "$upstream" otkrytie:smoke; }
baseline() { timed baseline bash "$root/scripts/build_image.sh" "$upstream" otkrytie:baseline --baseline; }

# Give each lane its own process group. Forward cancellation to all its children
# (bench, browser, docker compose) and wait for the scripts' EXIT cleanup traps.
set -m
pids=()
stop_lanes() {
  local status=$1 pid
  trap '' INT TERM
  for pid in "${pids[@]}"; do kill -TERM -- "-$pid" 2>/dev/null || :; done
  for pid in "${pids[@]}"; do wait "$pid" 2>/dev/null || :; done
  exit "$status"
}
trap 'stop_lanes 130' INT
trap 'stop_lanes 143' TERM
lane() {
  # Unlike a default TERM action, a caught trap is deferred while bash waits
  # for its foreground program (including that program's EXIT cleanup).
  set +m
  trap 'exit 130' INT
  trap 'exit 143' TERM
  "$@"
}
serial_lane() { inventory && clean && baseline; }
inventory_lane() { inventory && baseline; }
if [[ $mode == true ]]; then
  (lane serial_lane) & pids+=("$!")
else
  # Do not run the two largest temporary disk users (Syft and baseline export)
  # together. The independent clean site may continue while the baseline builds.
  (lane clean) & pids+=("$!")
  (lane inventory_lane) & pids+=("$!")
fi
status=0
for i in "${!pids[@]}"; do
  wait "${pids[i]}" || status=$?
  unset 'pids[i]'
done
result="Combined gates ($([[ $mode == true ]] && echo sequential || echo parallel)): ${SECONDS}s elapsed, exit=$status"
printf '%s\n' "$result"
if [[ -n ${GITHUB_STEP_SUMMARY:-} ]]; then printf '%s\n\n' "$result" >>"$GITHUB_STEP_SUMMARY"; fi
exit "$status"

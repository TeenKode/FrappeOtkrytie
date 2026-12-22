#!/usr/bin/env bash
# CI orchestrator. Both lanes use the same runner's local Docker daemon; neither
# exports an image. The independent inventory is read-only and mounts no site.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
upstream=${1:?pinned official frappe_docker checkout}
: "${RUNNER_TEMP:?private CI scratch directory}"
image=${2:-otkrytie:smoke}
case ${3-} in
  '') reuse_baseline=false ;;
  --reuse-baseline) reuse_baseline=true ;;
  *) echo 'Unknown foundation build mode' >&2; exit 2 ;;
esac
[[ $image =~ ^[a-z0-9][a-z0-9_-]*:[A-Za-z0-9_][A-Za-z0-9_.-]*$ ]] || exit 2
if [[ $reuse_baseline == true ]]; then
  base_id=$(docker image inspect -f '{{.Id}}' otkrytie:baseline)
  [[ $base_id =~ ^sha256:[0-9a-f]{64}$ ]]
  test "$(docker image inspect -f '{{ index .Config.Labels "io.teenkode.otkrytie.base-image-id" }}' "$image")" = "$base_id"
  wheel_hash=$(docker image inspect -f '{{ index .Config.Labels "io.teenkode.otkrytie.wheel-sha256" }}' "$image")
  [[ $wheel_hash =~ ^[0-9a-f]{64}$ ]]
  printf 'Foundation candidate: %s (base=%s, wheel=%s)\n' "$image" "$base_id" "$wheel_hash"
fi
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
  timed inventory bash "$root/scripts/inventory.sh" "$image" "$RUNNER_TEMP/runtime-inventory" || return "$?"
  # Keep valid inventory available for diagnosing a separate clean-site/baseline
  # failure. Do not archive partial input if the inventory itself did not pass.
  if [[ -n ${GITHUB_OUTPUT:-} ]]; then printf 'inventory_ok=true\n' >>"$GITHUB_OUTPUT"; fi
}
clean() { timed clean-site bash "$root/scripts/smoke.sh" "$upstream" "$image"; }
baseline() {
  # The normal workflow has already built and pinned the base of the candidate.
  if [[ $reuse_baseline == false ]]; then
    timed baseline bash "$root/scripts/build_image.sh" "$upstream" otkrytie:baseline --baseline
  fi
}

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
  # In two-image reference mode, keep Syft and baseline export serial so they
  # cannot contend directly. Normal runs only share the clean site and Syft.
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

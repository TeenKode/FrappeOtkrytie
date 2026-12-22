#!/usr/bin/env bash
# Standalone; build a local candidate only. Optional runner cache remains local.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
upstream=${1:?path to the pinned official frappe_docker checkout}
image=${2:-otkrytie:smoke}
opts=()
if [[ ${3-} == "--baseline" ]]; then opts=(--baseline); elif [[ -n ${3-} ]]; then exit 2; fi
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
platform=linux/amd64
python3 "$root/scripts/prepare_build.py" "$upstream" "$work/ctx" --platform "$platform" "${opts[@]}"
tag=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["apps"]["frappe"]["tag"])' "$root/deploy/stack.lock.json")
revision=$(git -C "$root" rev-parse HEAD)
key=$(cat "$work/ctx/bench-key")
build=(docker buildx build --platform "$platform" --load --tag "$image" \
  --label "org.opencontainers.image.source=https://github.com/TeenKode/FrappeOtkrytie" \
  --label "org.opencontainers.image.revision=$revision" \
  --build-arg "CACHE_BUST=$key" \
  --build-arg "FRAPPE_BRANCH=$tag" \
  --build-context "school=$work/ctx/school" \
  --secret "id=apps_json,src=$work/ctx/apps.json" \
  -f "$work/ctx/docker/images/layered/Containerfile" "$work/ctx/docker")
# Upstream bench init is very verbose. Retain the error tail on CI rather than
# letting repeated Yarn progress hide the eventual acceptance result.
if [[ ${GITHUB_ACTIONS:-false} == true ]]; then
  started=$SECONDS
  if ! "${build[@]}" --progress=plain >"$work/build.log" 2>&1; then
    tail -n 200 "$work/build.log" >&2
    exit 1
  fi
  python3 "$root/scripts/build_metrics.py" "$work/build.log" "$image" "$key" "$((SECONDS-started))"
else
  "${build[@]}"
fi

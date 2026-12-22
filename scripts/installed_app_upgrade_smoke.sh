#!/usr/bin/env bash
# Test the immutable published package against the exact reviewed successor.
# Only disposable CI images, site, data and Docker volumes are used.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
upstream=$(cd "${1:?pinned frappe_docker checkout}" && pwd)
baseline=${2:?verified original four-app image}
candidate=${3:?verified app overlay}
candidate_version=$(PYTHONPATH="$root/scripts" python3 -c 'from build_app_package import version; print(version())')
plan=$(python3 "$root/scripts/installed_release_plan.py" "$candidate_version")
plan_value() {
  python3 -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1" <<< "$plan"
}
prior_version=$(plan_value previous_version)
prior_release=$(plan_value tag)
published=$(plan_value source_revision)
prior_wheel=$(plan_value wheel)
prior_sha=$(plan_value wheel_sha256)
work=$(mktemp -d)
prior_tag="otkrytie:upgrade-${prior_version##*.}-$(python3 -c 'import secrets; print(secrets.token_hex(8))')"
cleanup() {
  if test -e "$work/prior-created"; then docker image rm --no-prune "$prior_tag" >/dev/null || true; fi
  rm -rf -- "$work"
}
trap cleanup EXIT
if docker image inspect "$prior_tag" >/dev/null 2>&1; then exit 1; fi
curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --retry 2 --max-time 120 \
  "https://github.com/TeenKode/FrappeOtkrytie/releases/download/$prior_release/$prior_wheel" -o "$work/$prior_wheel"
printf '%s  %s\n' "$prior_sha" "$prior_wheel" | (cd "$work"; sha256sum --check --strict)
git init -q "$work/source"
git -C "$work/source" fetch --no-tags --depth=1 https://github.com/TeenKode/FrappeOtkrytie.git "$published"
git -C "$work/source" checkout --detach --quiet FETCH_HEAD
test "$(git -C "$work/source" rev-parse HEAD)" = "$published"
original=$(docker image inspect -f '{{.Id}}' "$baseline")
touch "$work/prior-created"
bash "$work/source/scripts/build_app_overlay.sh" "$original" "$work/$prior_wheel" "$prior_sha" "$prior_tag"
test "$(docker image inspect -f '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$prior_tag")" = "$published"
test "$(docker image inspect -f '{{ index .Config.Labels "io.teenkode.otkrytie.wheel-sha256" }}' "$prior_tag")" = "$prior_sha"
bash "$root/scripts/upgrade_smoke.sh" "$upstream" "$baseline" "$candidate" --app-overlay "$prior_tag"

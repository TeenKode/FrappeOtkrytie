#!/usr/bin/env bash
# Test the immutable official dev1 package against this exact dev2 candidate.
# Only disposable CI images, site, data and Docker volumes are used.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
upstream=$(cd "${1:?pinned frappe_docker checkout}" && pwd)
baseline=${2:?verified original four-app image}
candidate=${3:?verified dev2 overlay}
published=465ec7a97960112ea3d84f97c14aa71040831543
prior_wheel=otkrytie-0.1.0.dev1-py3-none-any.whl
prior_sha=b4dc1cfa98c94fc95c54cad8b5295fb06dfae9d2d5f9b27a2df10d18c10c01d5
test "$(PYTHONPATH="$root/scripts" python3 -c 'from build_app_package import version; print(version())')" = 0.1.0.dev2
work=$(mktemp -d)
prior_tag="otkrytie:upgrade-dev1-$(python3 -c 'import secrets; print(secrets.token_hex(8))')"
cleanup() {
  if test -e "$work/prior-created"; then docker image rm --no-prune "$prior_tag" >/dev/null || true; fi
  rm -rf -- "$work"
}
trap cleanup EXIT
if docker image inspect "$prior_tag" >/dev/null 2>&1; then exit 1; fi
curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --retry 2 --max-time 120 \
  "https://github.com/TeenKode/FrappeOtkrytie/releases/download/app-v0.1.0-dev.1/$prior_wheel" -o "$work/$prior_wheel"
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

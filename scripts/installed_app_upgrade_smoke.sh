#!/usr/bin/env bash
# Test the immutable published package against the exact reviewed successor.
# Only disposable CI images, sites, data and Docker volumes are used.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
upstream=$(cd "${1:?pinned frappe_docker checkout}" && pwd)
baseline=${2:?verified original four-app image}
candidate=${3:?verified app overlay}
candidate_version=$(PYTHONPATH="$root/scripts" python3 -c 'from build_app_package import version; print(version())')
work=$(mktemp -d)
created=()
cleanup() {
  for tag in "${created[@]}"; do docker image rm --no-prune "$tag" >/dev/null || true; done
  rm -rf -- "$work"
}
trap cleanup EXIT
original=$(docker image inspect -f '{{.Id}}' "$baseline")
nonce=$(python3 -c 'import secrets; print(secrets.token_hex(8))')
build_predecessor() {
  local next_version=$1 destination=$2 plan prior_release published prior_wheel prior_sha dir
  local archive archive_sha
  plan=$(python3 "$root/scripts/release_route_matrix.py" previous "$next_version")
  plan_value() {
    python3 -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1" <<< "$plan"
  }
  prior_release=$(plan_value tag)
  published=$(plan_value source_revision)
  prior_wheel=$(plan_value wheel)
  prior_sha=$(plan_value wheel_sha256)
  dir="$work/$next_version"
  mkdir "$dir"
  if docker image inspect "$destination" >/dev/null 2>&1; then return 1; fi
  if [[ $next_version == "$candidate_version" && -n ${MATRIX_PRIOR:-} ]]; then
    cp "$MATRIX_PRIOR" "$dir/$prior_wheel"
  else
    curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --retry 2 --max-time 120 \
      "https://github.com/TeenKode/FrappeOtkrytie/releases/download/$prior_release/$prior_wheel" -o "$dir/$prior_wheel"
  fi
  printf '%s  %s\n' "$prior_sha" "$prior_wheel" | (cd "$dir"; sha256sum --check --strict)
  # The newer predecessor fixtures also pin the public sdist. The wheel alone feeds
  # Docker; the exact pinned Git revision supplies its original build recipe.
  if jq -e 'has("source_archive")' <<< "$plan" >/dev/null; then
    archive=$(plan_value source_archive)
    archive_sha=$(plan_value source_archive_sha256)
    curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --retry 2 --max-time 120 \
      "https://github.com/TeenKode/FrappeOtkrytie/releases/download/$prior_release/$archive" -o "$dir/$archive"
    printf '%s  %s\n' "$archive_sha" "$archive" | (cd "$dir"; sha256sum --check --strict)
  fi
  # For the dev8 predecessor, verify the exact published manifest as well.
  if jq -e 'has("checksum_manifest_sha256")' <<< "$plan" >/dev/null; then
    curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --retry 2 --max-time 120 \
      "https://github.com/TeenKode/FrappeOtkrytie/releases/download/$prior_release/SHA256SUMS" -o "$dir/SHA256SUMS"
    printf '%s  %s\n' "$(plan_value checksum_manifest_sha256)" SHA256SUMS | (cd "$dir"; sha256sum --check --strict)
    (cd "$dir"; sha256sum --check --strict SHA256SUMS)
  fi
  git init -q "$dir/source"
  git -C "$dir/source" fetch --no-tags --depth=1 https://github.com/TeenKode/FrappeOtkrytie.git "$published"
  git -C "$dir/source" checkout --detach --quiet FETCH_HEAD
  test "$(git -C "$dir/source" rev-parse HEAD)" = "$published"
  created+=("$destination")
  bash "$dir/source/scripts/build_app_overlay.sh" "$original" "$dir/$prior_wheel" "$prior_sha" "$destination"
  test "$(docker image inspect -f '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$destination")" = "$published"
  test "$(docker image inspect -f '{{ index .Config.Labels "io.teenkode.otkrytie.wheel-sha256" }}' "$destination")" = "$prior_sha"
}

prior_tag="otkrytie:installed-predecessor-$nonce"
build_predecessor "$candidate_version" "$prior_tag"
cli_tag=""
last=$(python3 "$root/scripts/release_route_matrix.py" previous "$candidate_version" | jq -er .source_revision)
if [[ $candidate_version != 0.1.0.dev2 ]] && ! git -C "$root" diff --quiet "$last" HEAD -- \
  scripts/app_update.py scripts/app_update_backup.py scripts/app_release_guard.py scripts/app_update_release.py \
  scripts/app_update_health.py scripts/app_update_locale.py scripts/managed_update.py scripts/update_cli_smoke.sh; then
  # One-hop public CLI canary only when the updater changed; never use an unpublished target.
  # It starts from dev1 and can follow only actual published releases.
  cli_tag="otkrytie:published-dev1-cli-$nonce"
  build_predecessor 0.1.0.dev2 "$cli_tag"
fi
bash "$root/scripts/upgrade_smoke.sh" "$upstream" "$baseline" "$candidate" --app-overlay "$prior_tag" "$cli_tag"

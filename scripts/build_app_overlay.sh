#!/usr/bin/env bash
# Extend an existing local frappe_docker image. No upstream rebuild or push.
set -euo pipefail
umask 077
root=$(cd "$(dirname "$0")/.." && pwd)
old=${1:?Existing local sha256 image ID required}
wheel=${2:?Verified pure app wheel required}
digest=${3:?Independent SHA-256 from app release required}
output=${4:?New local image tag required}
[[ $old =~ ^sha256:[0-9a-f]{64}$ && $digest =~ ^[0-9a-f]{64}$ ]]
[[ $output =~ ^[a-z0-9][a-z0-9_-]*:[A-Za-z0-9_][A-Za-z0-9_.-]*$ ]]
[[ -f $wheel && ! -L $wheel ]]
wheel=$(realpath -e -- "$wheel")
version=$(PYTHONPATH="$root/scripts" python3 -c 'from build_app_package import version; print(version())')
expected="otkrytie-$version-py3-none-any.whl"
test "${wheel##*/}" = "$expected"
test "$(sha256sum "$wheel" | cut -d' ' -f1)" = "$digest"
test "$(docker image inspect -f '{{.Id}} {{.Os}}/{{.Architecture}}' "$old")" = "$old linux/amd64"
if docker image inspect "$output" >/dev/null 2>&1; then
  echo 'Choose a new local overlay tag; existing images are not overwritten.' >&2
  exit 1
fi
test "$(docker buildx inspect default | awk '$1=="Driver:" { print $2; exit }')" = docker
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/input"
cp "$root/deploy/app-only/Containerfile" "$work/Containerfile"
cp "$root/deploy/app-only/install-wheel.sh" "$work/input/install-wheel.sh"
cp "$wheel" "$work/input/$expected"
chmod 0755 "$work" "$work/input"
chmod 0444 "$work/input/install-wheel.sh" "$work/input/$expected"
printf '%s  %s\n' "$digest" "$expected" > "$work/input/SHA256SUMS"
chmod 0444 "$work/input/SHA256SUMS"
docker run --rm --network none --entrypoint bench "$old" version --format json > "$work/before.json"
base="otkrytie-overlay-base:sha-${old#sha256:}"
docker image tag "$old" "$base"
revision=$(git -C "$root" rev-parse HEAD)
docker buildx build --builder default --platform linux/amd64 --load --pull=false --network none \
  --build-arg "BASE_IMAGE=$base" --label "org.opencontainers.image.revision=$revision" \
  --label "org.opencontainers.image.source=https://github.com/TeenKode/FrappeOtkrytie" \
  --label "io.teenkode.otkrytie.base-image-id=$old" --label "io.teenkode.otkrytie.wheel-sha256=$digest" \
  --tag "$output" -f "$work/Containerfile" "$work"
docker image inspect -f '{{json .RootFS.Layers}}' "$old" "$output" > "$work/layers.jsonl"
docker run --rm --network none --entrypoint bench "$output" version --format json > "$work/after.json"
python3 "$root/scripts/verify_app_overlay.py" "$work/before.json" "$work/after.json" "$work/layers.jsonl" "$version"
docker image inspect -f 'Local overlay: {{.Id}}' "$output"

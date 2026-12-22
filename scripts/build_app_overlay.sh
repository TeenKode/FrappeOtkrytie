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
# Refuse an environment override that could refer to a different daemon.
if [[ -n ${DOCKER_HOST:-} ]]; then
  echo 'Select your local Docker context explicitly; DOCKER_HOST overrides are unsupported.' >&2
  exit 1
fi
context=$(docker context show)
[[ $context =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,100}$ ]]
d=(docker --context "$context")
endpoint=$("${d[@]}" context inspect "$context" -f '{{.Endpoints.docker.Host}}')
[[ $endpoint =~ ^unix://(/var/run/docker[.]sock|/run/user/[0-9]+/docker[.]sock)$ ]]
test -S "${endpoint#unix://}"
inspected=$("${d[@]}" buildx inspect "$context")
test "$(awk '$1=="Driver:" { print $2 }' <<< "$inspected")" = docker
builder_endpoint=$(awk '$1=="Endpoint:" { print $2 }' <<< "$inspected")
[[ $builder_endpoint == "$context" || $builder_endpoint == "$endpoint" ]]
test "$("${d[@]}" image inspect -f '{{.Id}} {{.Os}}/{{.Architecture}}' "$old")" = "$old linux/amd64"
# Require a separate retained tag so removing our temporary alias cannot remove
# the last name of the operator's immutable four-app base.
"${d[@]}" image inspect -f '{{json .RepoTags}}' "$old" |
  python3 -c 'import json,sys; t=json.load(sys.stdin); assert t, "Retain a separate local tag for the original base image."'
if "${d[@]}" image inspect "$output" >/dev/null 2>&1; then
  echo 'Choose a new local overlay tag; existing images are not overwritten.' >&2
  exit 1
fi
work=$(mktemp -d)
base=''
cleanup() {
  if [[ -n $base && $("${d[@]}" image inspect -f '{{.Id}}' "$base" 2>/dev/null || :) == "$old" ]]; then
    "${d[@]}" image rm --no-prune "$base" >/dev/null || true
  fi
  rm -rf -- "$work"
}
trap cleanup EXIT
mkdir "$work/input"
cp "$root/deploy/app-only/Containerfile" "$work/Containerfile"
cp "$root/deploy/app-only/install-wheel.sh" "$work/input/install-wheel.sh"
cp "$wheel" "$work/input/$expected"
chmod 0755 "$work" "$work/input"
chmod 0444 "$work/input/install-wheel.sh" "$work/input/$expected"
printf '%s  %s\n' "$digest" "$expected" > "$work/input/SHA256SUMS"
chmod 0444 "$work/input/SHA256SUMS"
# Allow a disposable invocation of the inherited entrypoint, not the live
# project's mounts. Reject images without the official image-baked assets layout.
"${d[@]}" run --rm --network none "$old" sh -ec '
  test "$PWD" = /home/frappe/frappe-bench
  test -L sites/assets
  test "$(readlink sites/assets)" = "$PWD/assets"
  test -d assets
  test ! -e assets/locale/ru/LC_MESSAGES/otkrytie.mo
'
"${d[@]}" run --rm --network none --entrypoint bench "$old" version --format json > "$work/before.json"
# Explicit loopback registry namespace: if BuildKit cannot resolve this
# locally it must fail, not fall through to a Docker Hub image name.
nonce=$(python3 -c 'import secrets; print(secrets.token_hex(16))')
alias="localhost:1/otkrytie-overlay-base:${old#sha256:}-$nonce"
if "${d[@]}" image inspect "$alias" >/dev/null 2>&1; then exit 1; fi
"${d[@]}" image tag "$old" "$alias"
base=$alias
test "$("${d[@]}" image inspect -f '{{.Id}}' "$base")" = "$old"
revision=$(git -C "$root" rev-parse HEAD)
"${d[@]}" buildx build --builder "$context" --platform linux/amd64 --load --pull=false --network none \
  --build-arg "BASE_IMAGE=$base" --label "org.opencontainers.image.revision=$revision" \
  --label "org.opencontainers.image.source=https://github.com/TeenKode/FrappeOtkrytie" \
  --label "io.teenkode.otkrytie.base-image-id=$old" --label "io.teenkode.otkrytie.wheel-sha256=$digest" \
  --tag "$output" -f "$work/Containerfile" "$work"
"${d[@]}" image inspect -f '{{json .RootFS.Layers}}' "$old" "$output" > "$work/layers.jsonl"
"${d[@]}" run --rm --network none --entrypoint bench "$output" version --format json > "$work/after.json"
"${d[@]}" run --rm --network none --entrypoint test "$output" -s /home/frappe/frappe-bench/assets/locale/ru/LC_MESSAGES/otkrytie.mo
python3 "$root/scripts/verify_app_overlay.py" "$work/before.json" "$work/after.json" "$work/layers.jsonl" "$version"
"${d[@]}" image inspect -f 'Local overlay: {{.Id}}' "$output"

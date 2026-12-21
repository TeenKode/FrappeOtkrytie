#!/usr/bin/env bash
# Invoked only by the guarded tagged workflow. Never publishes :latest.
set -euo pipefail
tag=${PREVIEW_TAG:?}
[[ $tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+-dev\.[1-9][0-9]*$ ]]
image=ghcr.io/teenkode/frappeotkrytie
dest="$image:$tag"
# Source review must pertain to this exact image, not merely the same Git revision.
test "${VERIFIED_IMAGE_ID:?}" = "${OTKRYTIE_APPROVED_IMAGE_ID:?Missing exact binary review}"
test "$(docker image inspect -f '{{.Id}}' otkrytie:release)" = "$VERIFIED_IMAGE_ID"
test "$(docker image inspect -f '{{ index .Config.Labels "org.opencontainers.image.revision" }}' otkrytie:release)" = "${GITHUB_SHA:?}"
work=$(mktemp -d)
export DOCKER_CONFIG="$work/auth"
mkdir -m 700 "$DOCKER_CONFIG"
trap 'rm -rf -- "$work"' EXIT
printf '%s' "${GHCR_TOKEN:?}" | docker login ghcr.io -u "${GITHUB_ACTOR:?}" --password-stdin
unset GHCR_TOKEN
if docker buildx imagetools inspect "$dest" >"$work/existing" 2>&1; then
  echo "Will not overwrite existing preview tag: $dest" >&2
  exit 1
fi
if ! grep -Ei 'manifest unknown|not found' "$work/existing"; then
  echo "Cannot establish preview-tag absence in GHCR; refusing to push." >&2
  exit 1
fi
docker tag otkrytie:release "$dest"
docker push --platform linux/amd64 "$dest" | tee "$work/push"
digest=$(grep -Eo 'digest: sha256:[0-9a-f]{64}' "$work/push" | tail -1 | awk '{print $2}')
[[ $digest =~ ^sha256:[0-9a-f]{64}$ ]]
test "$(docker buildx imagetools inspect --raw "$image@$digest" | jq -er .config.digest)" = "$VERIFIED_IMAGE_ID"
echo "Pushed verified preview: $image@$digest"
docker logout ghcr.io
printf 'preview-image=%s@%s\n' "$image" "$digest" >> "${GITHUB_OUTPUT:?}"

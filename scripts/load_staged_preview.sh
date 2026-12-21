#!/usr/bin/env bash
# The release workflow downloads only a privately staged, independently approved exact archive.
set -euo pipefail
umask 077
[[ "${STAGED_IMAGE_URL:?missing private staged artifact location}" == https://* ]]
[[ "${STAGED_IMAGE_SHA256:?missing approved archive digest}" =~ ^[0-9a-f]{64}$ ]]
[[ "${APPROVED_IMAGE_ID:?missing approved image ID}" =~ ^sha256:[0-9a-f]{64}$ ]]
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
# The URL itself can carry short-lived authorization. Never pass verbose/reporting flags or print it.
# curl's redirect policy is also HTTPS only and does not use --location-trusted.
if ! curl --fail --silent --location --proto '=https' --proto-redir '=https' \
  --retry 2 --connect-timeout 20 --max-time 1200 --max-filesize 8589934592 \
  --output "$work/image.tar.gz" -- "$STAGED_IMAGE_URL"; then
  echo "Could not retrieve the private, approved staging archive." >&2
  exit 1
fi
printf '%s  %s\n' "$STAGED_IMAGE_SHA256" "$work/image.tar.gz" | sha256sum -c -
docker load -i "$work/image.tar.gz"
test "$(docker image inspect -f '{{.Id}}' otkrytie:release)" = "$APPROVED_IMAGE_ID"
test "$(docker image inspect -f '{{.Os}}/{{.Architecture}}' otkrytie:release)" = linux/amd64
test "$(docker image inspect -f '{{ index .Config.Labels "org.opencontainers.image.revision" }}' otkrytie:release)" = "${GITHUB_SHA:?}"
test "$(docker image inspect -f '{{ index .Config.Labels "org.opencontainers.image.source" }}' otkrytie:release)" = "https://github.com/TeenKode/FrappeOtkrytie"

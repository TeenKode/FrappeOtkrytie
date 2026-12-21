#!/usr/bin/env bash
# Prepare a private archive for distribution review; never uploads anywhere.
set -euo pipefail
umask 077
root=$(cd "$(dirname "$0")/.." && pwd)
upstream=$(cd "${1:?pinned frappe_docker checkout}" && pwd)
out=${2:?new private destination directory}
test -z "$(git -C "$root" status --porcelain --untracked-files=no)"
mkdir -m 700 -- "$out"
# Keep process, output and Docker archive private. The Docker context never contains a site or secrets.
work=$(mktemp -d "$out/.staging.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
bash "$root/scripts/build_image.sh" "$upstream" otkrytie:release
bash "$root/scripts/smoke.sh" "$upstream" otkrytie:release
bash "$root/scripts/build_image.sh" "$upstream" otkrytie:baseline --baseline
bash "$root/scripts/upgrade_smoke.sh" "$upstream" otkrytie:baseline otkrytie:release
docker image inspect --format '{{.Id}}' otkrytie:release >"$work/IMAGE_ID"
git -C "$root" rev-parse HEAD >"$work/REVISION"
docker save otkrytie:release | gzip -n >"$work/otkrytie-preview.tar.gz"
(cd "$work" && sha256sum otkrytie-preview.tar.gz >SHA256SUMS)
mv "$work/"* "$out/"
printf 'Private staging complete: %s\n' "$out"

#!/usr/bin/env bash
# Inventory an already-built image without running a site or mounting user data.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
image=${1:?existing local image tag}
out=${2:?new output directory for metadata only}
mkdir -p -- "$out"
test -z "$(ls -A -- "$out")"
umask 077
sid=$(docker image inspect -f '{{.Id}}' "$image")
revision=$(docker image inspect -f '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$image")
test "$revision" = "$(git -C "$root" rev-parse HEAD)"
printf 'image_config_id=%s\nrevision=%s\n' "$sid" "$revision" >"$out/identity.txt"
cp "$root/deploy/stack.lock.json" "$out/stack.lock.json"
docker run --rm --network none --entrypoint dpkg-query "$image" \
  -W -f '${binary:Package}\t${Version}\t${source:Package}\t${source:Version}\n' \
  >"$out/debian-binary-source.tsv"
docker run --rm --network none --entrypoint sh "$image" -c \
  'cd /usr/share/doc && find . -maxdepth 2 -type f -name copyright -print0 | tar --null -T - -czf -' \
  >"$out/debian-copyright.tar.gz"
test -s "$out/debian-binary-source.tsv"
test "$(tar tf "$out/debian-copyright.tar.gz" | wc -l)" -gt 10
python3 "$root/scripts/inventory_sources.py" "$out/debian-binary-source.tsv" >"$out/debian-source-index.tsv"
SYFT_CHECK_FOR_APP_UPDATE=false "${SYFT:-syft}" scan "docker:$image" \
  -o "spdx-json=$out/runtime.spdx.json"
test "$(jq -er '.packages | length' "$out/runtime.spdx.json")" -gt 10
# Inspect the sealed image; no site directories, secrets, or application entry point.
docker run --rm -i --network none --read-only --entrypoint python3 "$image" \
  -B - "$sid" "$revision" <"$root/scripts/native_files.py" >"$out/native-files.json"
bash "$root/scripts/vendor_qt_audit.sh" "$image" "$out/vendor-qt"
python3 "$root/scripts/source_scope.py" "$out" --out "$out/source-scope" --receipts "$root/deploy/source-receipts.json"
# Report drift against reviewed Debian descriptors without downloading sources in CI.
python3 "$root/scripts/debian_sources.py" plan "$out" >"$out/source-scope/debian-plan.json"
test "$(docker image inspect -f '{{.Id}}' "$image")" = "$sid"
printf 'Runtime components: %s; Debian binary rows: %s\n' \
  "$(jq -er '.packages | length' "$out/runtime.spdx.json")" \
  "$(wc -l <"$out/debian-binary-source.tsv")"

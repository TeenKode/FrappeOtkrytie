#!/usr/bin/env bash
# Check only concrete packaged binary evidence from the already-built candidate. Never runs printing.
set -euo pipefail
image=${1:?locked tested Docker image}
out=${2:?new directory for vendor evidence}
mkdir -- "$out"
cid=$(docker create --network none --read-only --entrypoint /bin/true "$image")
work=$(mktemp -d)
cleanup() { docker rm -v "$cid" >/dev/null 2>&1 || true; rm -rf -- "$work"; }
trap cleanup EXIT
readelf=$(command -v readelf)
docker cp "$cid:/usr/local/bin/wkhtmltopdf" "$work/wkhtmltopdf"
docker cp "$cid:/usr/local/lib/libwkhtmltox.so.0.12.6" "$work/libwkhtmltox.so.0.12.6"
(
  cd "$work"
  sha256sum wkhtmltopdf libwkhtmltox.so.0.12.6
) >"$out/native-sha256.txt"
"$readelf" --dynamic --wide "$work/wkhtmltopdf" >"$out/wkhtmltopdf-needed.txt"
"$readelf" --dynamic --wide "$work/libwkhtmltox.so.0.12.6" >"$out/libwkhtmltox-needed.txt"
UPSTREAM_REFERENCE=1:0.12.6.1-3.bookworm
vendor=$(docker run --rm --network none --read-only --entrypoint dpkg-query "$image" -W -f '${Version}' wkhtmltox)
{
  echo "status=review-required"
  echo "installed_vendor_version=$vendor"
  if [[ "$vendor" == "$UPSTREAM_REFERENCE" ]] && grep -Fxq \
    'eafc8a76b3e9912d20fb358f3296362fde76030fcaeec1cefcef30bc0db81e4b  wkhtmltopdf' "$out/native-sha256.txt"; then
    echo 'vendor_executable_sha256_matched=true'
  else
    echo 'vendor_executable_sha256_matched=false'
  fi
  if [[ "$vendor" == "$UPSTREAM_REFERENCE" ]] && grep -Fxq \
    '6701725cffb185f407f440e6ee1352a3cb11ee2dd135a2810bc6bf1643a06a80  libwkhtmltox.so.0.12.6' "$out/native-sha256.txt"; then
    echo 'vendor_library_sha256_matched=true'
  else
    echo 'vendor_library_sha256_matched=false'
  fi
  if grep -Fiq 'libQt' "$out/"*needed.txt; then
    echo 'dynamic_qt_dependency_observed=true'
  else
    echo 'dynamic_qt_dependency_observed=false'
  fi
  echo 'packaging_ref=62d53ca8f746455432bfc238d7d767505269eb7b'
  echo 'historical_candidate_source_ref=c61ecdeed13b8e001f77c4a2b4050d0c732e9e72'
  echo 'candidate_qt_gitlink=c8a847338fac96fed89f40116d88468440891099'
  echo 'historical_build_log_available=false'
  echo 'relinking_materials_reviewed=false'
} >"$out/vendor-review.txt"

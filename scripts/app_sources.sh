#!/usr/bin/env bash
# Build-source subset: only addressed first-party source and five official upstream repos.
# Does NOT cover Debian, pip, npm, Chromium, or other binary contents.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
out=${1:?new output directory outside checkout}
mkdir -- "$out"
git -C "$root" archive --format=tar HEAD -- . ':(exclude)deploy/distribution.json' |
  gzip -n >"$out/FrappeOtkrytie.tar.gz"
for repo in frappe erpnext education hrms frappe_docker; do
  rev=$(jq -er --arg app "$repo" 'if $app == "frappe_docker" then .frappe_docker else .apps[$app].commit end' "$root/deploy/stack.lock.json")
  [[ $rev =~ ^[0-9a-f]{40}$ ]]
  curl -fSL --proto '=https' --proto-redir '=https' --retry 2 \
    --connect-timeout 15 --max-time 120 \
    --output "$out/$repo-$rev.tar.gz" "https://codeload.github.com/frappe/$repo/tar.gz/$rev"
  gzip -t "$out/$repo-$rev.tar.gz"
  top=$(tar tf "$out/$repo-$rev.tar.gz" | sed -n '1p')
  test "$top" = "$repo-$rev/"
done
(cd "$out" && sha256sum -- *.tar.gz >SHA256SUMS)
echo 'Source subset exported. It is not complete corresponding source for the image.'

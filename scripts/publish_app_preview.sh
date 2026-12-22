#!/usr/bin/env bash
# Privileged final step. No Docker/Packages credentials, no overwrites or deletions.
set -euo pipefail
umask 077
test "${GITHUB_ACTIONS:-}" = true
test "${GITHUB_REPOSITORY:-}" = TeenKode/FrappeOtkrytie
test "${GITHUB_EVENT_NAME:-}" = push
test "${GITHUB_REF:-}" = refs/heads/main
: "${GH_TOKEN:?ephemeral repository contents token}"
repo="$GITHUB_REPOSITORY"
record=${1:?approved manifest required}
directory=${2:?verified packages required}
root=$(cd "$(dirname "$0")/.." && pwd)
python3 "$root/scripts/app_release_guard.py" payloads "$record" "$directory"
tag=$(jq -er .tag "$record")
source=$(jq -er .source_revision "$record")
version=$(jq -er .version "$record")
test "$(git -C "$root" rev-parse HEAD)" = "$GITHUB_SHA"
git -C "$root" merge-base --is-ancestor "$source" "$GITHUB_SHA"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
auth=("Authorization: Bearer $GH_TOKEN")
api="https://api.github.com/repos/$repo"
# List all authenticated releases, including drafts. Any API error is fatal.
releases=$(gh api --paginate "repos/$repo/releases?per_page=100" --jq '.[].tag_name')
if grep -Fxq "$tag" <<< "$releases"; then
  echo 'Release already exists (possibly a draft); refusing to overwrite it.' >&2
  exit 1
fi
status=$(curl -sS --proto '=https' --max-time 20 -H "${auth[0]}" -o "$work/tag.json" -w '%{http_code}' "$api/git/ref/tags/$tag")
test "$status" = 404
# Atomic creation: refusing a preexisting ref even if one appears after the
# read-only guard. If any later check fails, leave the new tag/draft for review.
gh api --method POST "repos/$repo/git/refs" -f "ref=refs/tags/$tag" -f "sha=$source" > "$work/new-tag.json"
jq -e --arg r "refs/tags/$tag" --arg s "$source" '.ref == $r and .object.type == "commit" and .object.sha == $s' "$work/new-tag.json" >/dev/null
notes="Предварительная поставка только приложения otkrytie. Wheel, соответствующий исходный архив и SHA-256. Без образа Frappe и без публикации в GHCR. [Установка на существующий официальный стек](https://github.com/$repo/blob/$source/docs/APP_ONLY.md)."
gh api --method POST "repos/$repo/releases" -f "tag_name=$tag" -f "target_commitish=$source" \
  -F draft=true -F prerelease=true -f make_latest=false \
  -f "name=Otkrytie app preview $version" -f "body=$notes" > "$work/draft.json"
id=$(jq -er --arg t "$tag" 'select(.tag_name==$t and .draft==true and .prerelease==true) | .id' "$work/draft.json")
[[ $id =~ ^[0-9]+$ ]]
mkdir "$work/draft-download" "$work/anonymous"
files=("otkrytie-$version-py3-none-any.whl" "otkrytie-$version.tar.gz" "SHA256SUMS")
for file in "${files[@]}"; do
  curl -fsS --proto '=https' --max-time 45 -H "${auth[0]}" -H 'Content-Type: application/octet-stream' \
    --data-binary "@$directory/$file" "https://uploads.github.com/repos/$repo/releases/$id/assets?name=$file" > "$work/upload.json"
  asset=$(jq -er --arg f "$file" 'select(.name==$f and .state=="uploaded") | .id' "$work/upload.json")
  [[ $asset =~ ^[0-9]+$ ]]
  printf '%s\t%s\n' "$file" "$asset" >> "$work/uploaded-ids.tsv"
  curl -fsSL --proto '=https' --proto-redir '=https' --max-time 45 -H "${auth[0]}" \
    -H 'Accept: application/octet-stream' "$api/releases/assets/$asset" -o "$work/draft-download/$file"
done
python3 "$root/scripts/app_release_guard.py" payloads "$record" "$work/draft-download"
tag_object=$(gh api "repos/$repo/git/ref/tags/$tag" --jq .object.sha)
test "$tag_object" = "$source"
# Read the actual full draft listing, not only the responses to our uploads.
gh api --paginate "repos/$repo/releases/$id/assets?per_page=100" | jq -s '.' > "$work/draft-assets.json"
python3 "$root/scripts/app_release_guard.py" assets "$record" "$directory" "$work/uploaded-ids.tsv" "$work/draft-assets.json"
gh api --method PATCH "repos/$repo/releases/$id" -F draft=false -F prerelease=true -f make_latest=false > "$work/published.json"
jq -e --arg t "$tag" --argjson id "$id" '.id==$id and .tag_name==$t and .draft==false and .prerelease==true' "$work/published.json" >/dev/null
for file in "${files[@]}"; do
  # Clean anonymous HTTPS reads: do not send the publishing token.
  for attempt in {1..8}; do
    if curl -q -fsSL --proto '=https' --proto-redir '=https' --max-time 20 \
      "https://github.com/$repo/releases/download/$tag/$file" -o "$work/anonymous/$file"; then break; fi
    if [[ $attempt == 8 ]]; then exit 1; fi
    sleep 3
  done
done
python3 "$root/scripts/app_release_guard.py" payloads "$record" "$work/anonymous"
# The independent anonymous payload checks above establish public download
# access. Use the existing repository token only for the full API enumeration
# of the published assets: shared runner IPs can receive an anonymous HTTP 403.
# Do not follow redirects with this token; it's sent only to api.github.com.
# A small page size exercises pagination for the ordinary three-file release.
public_pages=()
for page in {1..4}; do
  path="$work/public-assets-$page.json"
  curl -q -fsS --proto '=https' --retry 2 --retry-all-errors --max-time 20 -H "${auth[0]}" \
    "$api/releases/$id/assets?per_page=2&page=$page" -o "$path"
  entries=$(jq -er 'if type=="array" then length else error("Expected release asset array") end' "$path")
  public_pages+=("$path")
  if (( entries < 2 )); then break; fi
  if (( page == 4 )); then echo "Unexpected excess public assets" >&2; exit 1; fi
done
jq -s '.' "${public_pages[@]}" > "$work/public-assets.json"
python3 "$root/scripts/app_release_guard.py" assets "$record" "$work/anonymous" "$work/uploaded-ids.tsv" "$work/public-assets.json"
printf 'Verified public app-only preview: https://github.com/%s/releases/tag/%s\n' "$repo" "$tag"

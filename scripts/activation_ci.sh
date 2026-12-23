#!/usr/bin/env bash
# Read-only PR evidence; does not publish or upload an artifact.
set -euo pipefail
repo=TeenKode/FrappeOtkrytie
test "$GITHUB_REPOSITORY" = "$repo"
test "$GITHUB_EVENT_NAME" = pull_request
test "$ACTIVATION_HEAD" = "$(git rev-parse HEAD)"
# Verify the event's exact base against the current remote ref, not branch names supplied by a PR.
test "$(git ls-remote --refs origin refs/heads/main | cut -f1)" = "$ACTIVATION_BASE"
a=deploy/app-only/release-approved.json
python3 scripts/activation_ci.py git "$ACTIVATION_BASE" "$ACTIVATION_HEAD"
python3 scripts/app_release_guard.py validate "$a"
work=$(mktemp -d); trap 'rm -rf -- "$work"' EXIT
tested=$(jq -er .audited_head "$a"); source=$(jq -er .source_revision "$a")
run=$(jq -er .workflow_run_id "$a"); attempt=$(jq -er .workflow_attempt "$a"); artifact=$(jq -er .artifact_id "$a"); tag=$(jq -er .tag "$a")
gh api --paginate --slurp "repos/$repo/commits/$tested/pulls?per_page=100" > "$work/prs"
python3 scripts/activation_ci.py pr "$a" "$work/prs"
gh api --paginate "repos/$repo/releases?per_page=100" --jq '.[].tag_name' > "$work/release-tags"
if grep -Fxq "$tag" "$work/release-tags"; then echo 'Target release already exists (possibly a draft)' >&2; exit 1; fi
target_ref=$(git ls-remote --refs origin "refs/tags/$tag")
test -z "$target_ref"
gh api "repos/$repo/actions/runs/$run" > "$work/run"
gh api "repos/$repo/actions/runs/$run/attempts/$attempt/jobs?per_page=100" > "$work/jobs"
gh api "repos/$repo/actions/artifacts/$artifact" > "$work/artifact"
python3 scripts/activation_ci.py actions "$a" "$work/run" "$work/jobs" "$work/artifact"
gh api "repos/$repo/actions/artifacts/$artifact/zip" > "$work/checked.zip"
unset GH_TOKEN
git worktree add --detach "$work/source" "$source"
trap 'git worktree remove --force "$work/source"; rm -rf -- "$work"' EXIT
python3.12 -m venv "$work/venv"
"$work/venv/bin/pip" install --only-binary=:all: --require-hashes -r deploy/app-only/release-build-requirements.txt
(cd "$work/source"; "$work/venv/bin/python" scripts/build_app_package.py "$work/rebuilt")
python3 scripts/app_release_guard.py compare "$a" "$work/rebuilt" "$work/checked.zip"

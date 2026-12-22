#!/usr/bin/env bash
# Only the disposable restored dev1 fixture from upgrade_smoke.sh. No live addresses.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
upstream=$1 pins=$2 project=$3 site=$4 base=$5 old=$6
[[ $project =~ ^otkrytie-upgrade-[a-f0-9]{16}-rollback$ && $site == rollback-smoke.localhost ]]
w=$(mktemp -d)
chmod 700 "$w"
trap 'rm -rf -- "$w"' EXIT
export CUSTOM_IMAGE=${old%:*} CUSTOM_TAG=${old##*:}
base_id=$(docker image inspect -f '{{.Id}}' "$base")
original="otkrytie-four-apps-original:sha-${base_id#sha256:}"
if docker image inspect "$original" >/dev/null 2>&1; then
  test "$(docker image inspect -f '{{.Id}}' "$original")" = "$base_id"
else docker image tag "$base_id" "$original"; fi
# Pins from this older fixture contain a site header for the other bench.
cat >"$w/app.override.yml" <<EOF
x-app: &app
  image: $old
  pull_policy: never
services:
  configurator: *app
  backend: *app
  frontend:
    <<: *app
    environment:
      FRAPPE_SITE_NAME_HEADER: $site
  websocket: *app
  queue-long:
    <<: *app
    restart: unless-stopped
  queue-short: *app
  scheduler: *app
  cron:
    init: true  # model a cron daemon which handles TERM, not sleep as PID 1
    image: $base
    command: ["sleep","infinity"]
    pull_policy: never
EOF
files=("$upstream/compose.yaml" "$upstream/overrides/compose.mariadb.yaml" "$upstream/overrides/compose.redis.yaml" "$pins")
c=(docker compose --env-file /dev/null -p "$project")
flags=()
for f in "${files[@]}"; do c+=(-f "$f"); flags+=(--compose "$f"); done
c+=(-f "$w/app.override.yml")
# Empty regular file for the long-lived CLI configuration (no /dev/null).
touch "$w/empty.env"
c=(docker compose --env-file "$w/empty.env" -p "$project")
for f in "${files[@]}"; do c+=(-f "$f"); done
c+=(-f "$w/app.override.yml")
"${c[@]}" up -d --no-deps --force-recreate backend frontend websocket queue-short queue-long scheduler cron
"${c[@]}" stop queue-long  # deliberately remains off
old_queue=$("${c[@]}" ps -a -q queue-long)
test -n "$old_queue"
"${c[@]}" exec -T backend bench --site "$site" set-maintenance-mode off
before=$("${c[@]}" exec -T backend env/bin/python - "$site" updated < "$root/scripts/upgrade_fixture.py" | sed -n 's/^OTKRYTIE_FIXTURE //p')
test -n "$before"
infra=$("${c[@]}" ps -q db redis-cache redis-queue)
cli=("$root/scripts/otkrytie-update" --state-dir "$w/state")
mkdir -m 700 "$w/backup" "$w/bin"
# CI's disposable directory isn't physically off-host. Substitute ONLY findmnt's
# device metadata; real backup, image archive, DB and attachment restore still run.
printf '%s\n' '#!/bin/sh' 'echo '"'"'{"filesystems":[{"target":"/ci","fstype":"nfs4"}]}'"'"'' >"$w/bin/findmnt"
chmod +x "$w/bin/findmnt"
export PATH="$w/bin:$PATH"
"${cli[@]}" init --project "$project" --site "$site" "${flags[@]}" --override "$w/app.override.yml" --env-file "$w/empty.env" --backup-dir "$w/backup"
"${cli[@]}" apply --tag app-v0.1.0-dev.2
ids=$("${c[@]}" ps -q)
"${cli[@]}" apply --tag app-v0.1.0-dev.2
test "$ids" = "$("${c[@]}" ps -q)"
test "$infra" = "$("${c[@]}" ps -q db redis-cache redis-queue)"
test -z "$("${c[@]}" ps --status running -q queue-long)"
test "$old_queue" = "$("${c[@]}" ps -a -q queue-long)"
test -n "$("${c[@]}" ps --status running -q cron)"
after=$("${c[@]}" exec -T backend env/bin/python - "$site" updated < "$root/scripts/upgrade_fixture.py" | sed -n 's/^OTKRYTIE_FIXTURE //p')
test "$before" = "$after"
echo "Installed updater entry point: real dev1 -> published dev2, isolated restore, stopped service preserved, second run no-op."
# The caller owns this isolated project's teardown. Drop just the fixture-only
# cron first, since it is not present in its original Compose definition.
"${c[@]}" rm --stop --force -v cron

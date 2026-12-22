#!/usr/bin/env bash
# Synthetic adoption or installed app upgrade; repeat migrate and restore on a second bench.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
upstream=$(cd "${1:?pinned frappe_docker checkout}" && pwd)
previous=${2:-otkrytie:baseline}
candidate=${3:-otkrytie:smoke}
mode=${4-}
installed_overlay=${5-}
[[ -z $mode || $mode == --app-overlay ]]
[[ -z $installed_overlay || $mode == --app-overlay ]]
restore_image=$previous
installed_state=old
app_version=$(PYTHONPATH="$root/scripts" python3 -c 'from build_app_package import version; print(version())')
lock_value() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["images"][sys.argv[2]])' "$root/deploy/stack.lock.json" "$1"; }
expected=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["frappe_docker"])' "$root/deploy/stack.lock.json")
test "$(git -C "$upstream" rev-parse HEAD)" = "$expected"
revision=$(git -C "$root" rev-parse HEAD)
for image in "$previous" "$candidate"; do
  test "$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$image")" = "$revision"
done
test "$previous" != "$candidate"
if [[ -n $installed_overlay ]]; then
  plan=$(python3 "$root/scripts/installed_release_plan.py" "$app_version")
  plan_value() {
    python3 -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1" <<< "$plan"
  }
  installed_version=$(plan_value previous_version)
  expected_source=$(plan_value source_revision)
  expected_wheel=$(plan_value wheel_sha256)
  test "$(docker image inspect -f '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$installed_overlay")" = "$expected_source"
  test "$(docker image inspect -f '{{ index .Config.Labels "io.teenkode.otkrytie.wheel-sha256" }}' "$installed_overlay")" = "$expected_wheel"
  test "$installed_overlay" != "$candidate"
  base_id=$(docker image inspect -f '{{.Id}}' "$previous")
  for image in "$installed_overlay" "$candidate"; do
    test "$(docker image inspect -f '{{ index .Config.Labels "io.teenkode.otkrytie.base-image-id" }}' "$image")" = "$base_id"
  done
  restore_image=$installed_overlay
  installed_state=updated
fi
work=$(mktemp -d)
project=otkrytie-upgrade-$(python3 -c 'import secrets;print(secrets.token_hex(8))')
export COMPOSE_PARALLEL_LIMIT=1 ERPNEXT_VERSION=unused PULL_POLICY=never
export DB_PASSWORD=$(python3 -c 'import secrets;print(secrets.token_hex(24))')
admin=$(python3 -c 'import secrets;print(secrets.token_hex(24))')
db_site_password=$(python3 -c 'import secrets;print(secrets.token_hex(24))')
if [[ ${GITHUB_ACTIONS:-false} == true ]]; then
  printf '::add-mask::%s\n' "$DB_PASSWORD" "$admin" "$db_site_password"
fi
site=existing-smoke.localhost
restore=rollback-smoke.localhost
cat >"$work/pins.yaml" <<EOF
services:
  db:
    image: $(lock_value mariadb)
  redis-cache:
    image: $(lock_value redis)
  redis-queue:
    image: $(lock_value redis)
EOF
if [[ $mode == --app-overlay ]]; then
  cat >> "$work/pins.yaml" <<'EOF'
  frontend:
    ports:
      - "127.0.0.1::8080"
    environment:
      FRAPPE_SITE_NAME_HEADER: existing-smoke.localhost
EOF
fi
compose() {
  docker compose --env-file /dev/null -p "$1" -f "$upstream/compose.yaml" \
    -f "$upstream/overrides/compose.mariadb.yaml" -f "$upstream/overrides/compose.redis.yaml" \
    -f "$work/pins.yaml" "${@:2}"
}
dc() { compose "$project" "$@"; }
rc() { compose "$project-rollback" "$@"; }
use_image() { export CUSTOM_IMAGE=${1%:*} CUSTOM_TAG=${1##*:}; }
cleanup() {
  dc down -v --remove-orphans || true
  rc down -v --remove-orphans || true
  rm -rf -- "$work"
}
trap cleanup EXIT
bench() { dc exec -T backend bench --site "$site" "$@"; }
assert_runtime_version() {
  local compose_fn=$1 version=$2
  "$compose_fn" exec -T backend env/bin/python -c '
from importlib.metadata import version
import sys
import otkrytie
assert otkrytie.__version__ == version("otkrytie") == sys.argv[1]
print(f"Active app runtime and distribution version: {sys.argv[1]}")
' "$version"
}
fixture() {
  dc exec -T backend env/bin/python - "$site" "$1" <"$root/scripts/upgrade_fixture.py" |
    sed -n 's/^OTKRYTIE_FIXTURE //p'
}
apps=(backend frontend websocket queue-short queue-long scheduler)
use_image "$previous"
docker run --rm --network none --entrypoint bash "$previous" -c 'test ! -d apps/otkrytie'
dc up -d db redis-cache redis-queue
dc run --rm configurator
dc run --no-deps --rm backend bench new-site "$site" --db-root-password "$DB_PASSWORD" --db-password "$db_site_password" --admin-password "$admin" --mariadb-user-host-login-scope='%'
dc run --no-deps --rm backend bench --site "$site" install-app erpnext education hrms
ARGS='[{"language":"English","country":"United States","currency":"USD","timezone":"UTC","company_name":"Synthetic Upgrade School","company_abbr":"SUS","chart_of_accounts":"Standard","fy_start_date":"2026-01-01","fy_end_date":"2026-12-31","enable_telemetry":0}]'
dc run --no-deps --rm backend bench --site "$site" execute frappe.desk.page.setup_wizard.setup_wizard.setup_complete --args "$ARGS"
dc up -d
before=$(fixture seed)
[[ -n $before ]]
if [[ $mode == --app-overlay ]]; then
  dc exec -T backend bench version --format json > "$work/live-before.json"
  dc exec -T backend test ! -e sites/assets/locale/ru/LC_MESSAGES/otkrytie.mo
fi
db_container=$(dc ps -q db)
site_volume=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/home/frappe/frappe-bench/sites"}}{{.Name}}{{end}}{{end}}' "$(dc ps -q backend)")
[[ -n $db_container && -n $site_volume ]]
bench set-maintenance-mode on
dc stop queue-short queue-long scheduler
if [[ -n $installed_overlay ]]; then
  # Establish the old app registration on this disposable site before taking
  # the upgrade backup. The candidate path below must never install it again.
  dc stop "${apps[@]}"
  use_image "$installed_overlay"
  dc run --rm --no-deps configurator
  dc up -d --no-deps --force-recreate backend
  bench install-app otkrytie
  bench migrate
  assert_runtime_version dc "$installed_version"
  test "$(fixture updated)" = "$before"
  old_mo=$(dc exec -T backend sha256sum sites/assets/locale/ru/LC_MESSAGES/otkrytie.mo | cut -d' ' -f1)
  test -n "$old_mo"
fi
# Frappe's backup retention treats directories within private/backups as expired files.
backup="sites/$site/private/otkrytie-upgrade-backup"
dc exec -T backend mkdir -m 700 "$backup"
# Frappe hides the exception detail without verbose. These are disposable, masked CI credentials.
bench backup --with-files --ignore-backup-conf --verbose --backup-path "/home/frappe/frappe-bench/$backup"
mkdir "$work/backup"
dc cp "backend:/home/frappe/frappe-bench/$backup/." "$work/backup"
read_archive() {
  local paths
  mapfile -t paths < <(find "$work/backup" -maxdepth 1 -type f -name "$1" -printf '%f\n')
  if [[ ${#paths[@]} != 1 || ! -s "$work/backup/${paths[0]}" ]]; then
    echo "Expected exactly one nonempty backup archive: $1" >&2
    return 1
  fi
  printf '%s' "${paths[0]}"
}
sql=$(read_archive '*-database.sql.gz')
public=$(read_archive "*-${site//./_}-files.tar*")
# Frappe public and private archives have distinct suffixes; check file integrity as well.
private=$(read_archive '*-private-files.tar*')
gzip -t "$work/backup/$sql"
tar tf "$work/backup/$public" >/dev/null
tar tf "$work/backup/$private" >/dev/null
chmod a+rX "$work/backup" "$work/backup/"*
echo "Before-upgrade database and attachment backup verified"
use_image "$candidate"
if [[ $mode == --app-overlay ]]; then
  dc config --format json | python3 -c '
import json, sys
expected = sys.argv[1]
services = json.load(sys.stdin)["services"]
for name in sys.argv[2:]:
    service = services[name]
    if service["image"] != expected or service.get("pull_policy") != "never":
        raise SystemExit(f"{name}: not configured to use the exact local overlay")
' "$candidate" configurator "${apps[@]}"
fi
dc stop "${apps[@]}"
dc run --rm --no-deps configurator
dc up -d --no-deps --force-recreate backend
if [[ $mode == --app-overlay ]]; then
  running=$(dc ps --status running -q frontend websocket queue-short queue-long scheduler)
  test -z "$running"
fi
test "$(dc ps -q db)" = "$db_container"
test "$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/home/frappe/frappe-bench/sites"}}{{.Name}}{{end}}{{end}}' "$(dc ps -q backend)")" = "$site_volume"
test "$(fixture "$installed_state")" = "$before"
if [[ $mode == --app-overlay ]]; then
  dc exec -T backend grep -Fx otkrytie sites/apps.txt
  image_mo=$(docker run --rm --network none --entrypoint sha256sum "$candidate"     /home/frappe/frappe-bench/assets/locale/ru/LC_MESSAGES/otkrytie.mo | cut -d' ' -f1)
  test "$(dc exec -T backend readlink sites/assets)" = /home/frappe/frappe-bench/assets
  test "$(dc exec -T backend sha256sum sites/assets/locale/ru/LC_MESSAGES/otkrytie.mo | cut -d' ' -f1)" = "$image_mo"
  dc exec -T backend bench version --format json > "$work/live-after.json"
  docker image inspect -f '{{json .RootFS.Layers}}' "$previous" "$candidate" > "$work/overlay-layers.jsonl"
  python3 "$root/scripts/verify_app_overlay.py" "$work/live-before.json" "$work/live-after.json" "$work/overlay-layers.jsonl" "$app_version"
fi
if [[ -n $installed_overlay ]]; then
  assert_runtime_version dc "$app_version"
  test "$old_mo" != "$image_mo"
  echo "Installed $installed_version site opened on $app_version with the same database and with fresh baked locale; no install-app."
else
  bench install-app otkrytie
fi
for i in 1 2; do
  bench migrate
  bench execute otkrytie.checks.verify_site
  test "$(fixture updated)" = "$before"
done
if [[ $mode == --app-overlay ]]; then
  running=$(dc ps --status running -q frontend websocket queue-short queue-long scheduler)
  test -z "$running"
  candidate_backend=$(dc ps -q backend)
  test -n "$candidate_backend"
  dc up -d --no-deps --force-recreate "${apps[@]}"
  recreated_backend=$(dc ps -q backend)
  test -n "$recreated_backend"
  test "$recreated_backend" != "$candidate_backend"
  test "$(dc ps -q db)" = "$db_container"
  test "$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/home/frappe/frappe-bench/sites"}}{{.Name}}{{end}}{{end}}' "$(dc ps -q backend)")" = "$site_volume"
  test "$(dc exec -T backend readlink sites/assets)" = /home/frappe/frappe-bench/assets
  test "$(dc exec -T backend sha256sum sites/assets/locale/ru/LC_MESSAGES/otkrytie.mo | cut -d' ' -f1)" = "$image_mo"
  test "$(fixture updated)" = "$before"
  echo "Baked app catalogue, existing site and records survived service recreation without recompiling."
else
  dc up -d --no-deps "${apps[@]:1}"
fi
bench set-maintenance-mode off
candidate_id=$(docker image inspect -f '{{.Id}}' "$candidate")
for service in "${apps[@]}"; do
  test "$(docker inspect -f '{{.Image}}' "$(dc ps -q "$service")")" = "$candidate_id"
done
echo "Existing site, record identities, relations and attachment hashes survived both migrations"
if [[ $mode == --app-overlay ]]; then
  endpoint=$(dc port frontend 8080)
  [[ $endpoint =~ ^127[.]0[.]0[.]1:[0-9]+$ ]]
  for attempt in {1..45}; do
    if curl -fsS --max-time 3 "http://$endpoint/api/method/ping" | grep -q '"pong"'; then break; fi
    if [[ $attempt == 45 ]]; then exit 1; fi
    sleep 2
  done
  for lang in ru en; do
    bench execute frappe.db.set_value --args "[\"User\",\"Administrator\",\"language\",\"$lang\"]"
    bench clear-cache
    SMOKE_ADMIN_PASSWORD="$admin" python3 "$root/scripts/form_smoke.py" "http://$endpoint" "$lang"
  done
fi

use_image "$restore_image"
rc up -d db redis-cache redis-queue
rc run --rm configurator
rc run --no-deps --rm backend bench new-site "$restore" --db-root-password "$DB_PASSWORD" --db-password "$db_site_password" --admin-password "$admin" --mariadb-user-host-login-scope='%'
rc run --no-deps --rm -v "$work/backup:/opt/rollback:ro" backend \
  bench --site "$restore" restore "/opt/rollback/$sql" --db-root-password "$DB_PASSWORD" \
       --with-public-files "/opt/rollback/$public" --with-private-files "/opt/rollback/$private"
rc up -d --no-deps backend
after=$(rc exec -T backend env/bin/python - "$restore" "$installed_state" <"$root/scripts/upgrade_fixture.py" |
  sed -n 's/^OTKRYTIE_FIXTURE //p')
test "$after" = "$before"
if [[ -n $installed_overlay ]]; then
  assert_runtime_version rc "$installed_version"
  test "$(rc exec -T backend sha256sum sites/assets/locale/ru/LC_MESSAGES/otkrytie.mo | cut -d' ' -f1)" = "$old_mo"
  echo "Verified installed $installed_version backup on a separate Compose project with the original wheel and locale."
else
  echo "Verified restoration to a separate old-image Compose project"
fi

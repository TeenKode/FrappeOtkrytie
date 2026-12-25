#!/usr/bin/env bash
# Synthetic adoption or installed app upgrade; repeat migrate and restore on a second bench.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
upstream=$(cd "${1:?pinned frappe_docker checkout}" && pwd)
previous=${2:-otkrytie:baseline}
candidate=${3:-otkrytie:smoke}
mode=${4-}
installed_overlay=${5-}
cli_dev1_overlay=${6-}
[[ -z $mode || $mode == --app-overlay ]]
[[ -z $installed_overlay || $mode == --app-overlay ]]
[[ -z $cli_dev1_overlay || -n $installed_overlay ]]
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
plan_value() {
  python3 -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1"
}
assert_published_overlay() {
  local selected_plan=$1 image=$2 expected_source expected_wheel
  expected_source=$(plan_value source_revision <<< "$selected_plan")
  expected_wheel=$(plan_value wheel_sha256 <<< "$selected_plan")
  test "$(docker image inspect -f '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$image")" = "$expected_source"
  test "$(docker image inspect -f '{{ index .Config.Labels "io.teenkode.otkrytie.wheel-sha256" }}' "$image")" = "$expected_wheel"
  test "$(docker image inspect -f '{{ index .Config.Labels "io.teenkode.otkrytie.base-image-id" }}' "$image")" = "$base_id"
}
if [[ -n $installed_overlay ]]; then
  plan=$(python3 "$root/scripts/installed_release_plan.py" "$app_version")
  installed_version=$(plan_value previous_version <<< "$plan")
  test "$installed_overlay" != "$candidate"
  base_id=$(docker image inspect -f '{{.Id}}' "$previous")
  assert_published_overlay "$plan" "$installed_overlay"
  test "$(docker image inspect -f '{{ index .Config.Labels "io.teenkode.otkrytie.base-image-id" }}' "$candidate")" = "$base_id"
  # The exact already-installed plan above rejects unknown versions. Dev2
  # can use its own dev1 rollback; later candidates need a separate CLI bench.
  if [[ $app_version != 0.1.0.dev2 ]]; then
    test -n "$cli_dev1_overlay"
    test "$cli_dev1_overlay" != "$installed_overlay"
    test "$cli_dev1_overlay" != "$candidate"
    cli_plan=$(python3 "$root/scripts/installed_release_plan.py" 0.1.0.dev2)
    cli_installed_version=$(plan_value previous_version <<< "$cli_plan")
    assert_published_overlay "$cli_plan" "$cli_dev1_overlay"
  else
    test -z "$cli_dev1_overlay"
  fi
  restore_image=$installed_overlay
  installed_state=updated
fi
work=$(mktemp -d)
project=otkrytie-upgrade-$(python3 -c 'import secrets;print(secrets.token_hex(8))')
cli_project=otkrytie-upgrade-$(python3 -c 'import secrets;print(secrets.token_hex(8))')-rollback
cli_started=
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
cli_compose() { compose "$cli_project" "$@"; }
use_image() { export CUSTOM_IMAGE=${1%:*} CUSTOM_TAG=${1##*:}; }
cleanup() {
  dc down -v --remove-orphans || true
  rc down -v --remove-orphans || true
  if [[ -n $cli_started ]]; then cli_compose down -v --remove-orphans || true; fi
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
fixture_at() {
  local compose_fn=$1 fixture_site=$2 action=$3
  "$compose_fn" exec -T backend env/bin/python - "$fixture_site" "$action" <"$root/scripts/upgrade_fixture.py" |
    sed -n 's/^OTKRYTIE_FIXTURE //p'
}
fixture() { fixture_at dc "$site" "$1"; }
# Add a narrow native dev9 -> dev10 canary to the same installed-upgrade site.
# No extra bench build, migration, or weakened existing fixtures.
relationship_fixture_at() {
  local compose_fn=$1 fixture_site=$2 action=$3
  "$compose_fn" exec -T backend env/bin/python - "$fixture_site" "$action" <"$root/scripts/relationship_upgrade_probe.py" |
    sed -n 's/^OTKRYTIE_RELATIONSHIP //p'
}
relationship_before=
relationship_after=
prepare_stock_site() {
  local compose_fn=$1 fixture_site=$2
  local args='[{"language":"English","country":"United States","currency":"USD","timezone":"UTC","company_name":"Synthetic Upgrade School","company_abbr":"SUS","chart_of_accounts":"Standard","fy_start_date":"2026-01-01","fy_end_date":"2026-12-31","enable_telemetry":0}]'
  "$compose_fn" up -d db redis-cache redis-queue
  "$compose_fn" run --rm configurator
  "$compose_fn" run --no-deps --rm backend bench new-site "$fixture_site" --db-root-password "$DB_PASSWORD" --db-password "$db_site_password" --admin-password "$admin" --mariadb-user-host-login-scope='%'
  "$compose_fn" run --no-deps --rm backend bench --site "$fixture_site" install-app erpnext education hrms
  "$compose_fn" run --no-deps --rm backend bench --site "$fixture_site" execute frappe.desk.page.setup_wizard.setup_wizard.setup_complete --args "$args"
}
apps=(backend frontend websocket queue-short queue-long scheduler)
use_image "$previous"
docker run --rm --network none --entrypoint bash "$previous" -c 'test ! -d apps/otkrytie'
prepare_stock_site dc "$site"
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
  if [[ $installed_version == 0.1.0.dev9 && $app_version == 0.1.0.dev10 ]]; then
    relationship_before=$(relationship_fixture_at dc "$site" seed)
    [[ $relationship_before =~ ^[0-9a-f]{64}$ ]]
  fi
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
  if [[ -n $relationship_before ]]; then
    if [[ $i == 1 ]]; then
      relationship_after=$(relationship_fixture_at dc "$site" activate)
      [[ $relationship_after =~ ^[0-9a-f]{64}[[:space:]][0-9a-f]{64}$ ]]
      test "${relationship_after%% *}" = "$relationship_before"
    else
      test "$(relationship_fixture_at dc "$site" verify)" = "$relationship_after"
      echo "Native relationships, access guard and original dev9 register survived the second migration."
    fi
  fi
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

restore_snapshot() {
  "$1" up -d db redis-cache redis-queue
  "$1" run --rm configurator
  "$1" run --no-deps --rm backend bench new-site "$restore" --db-root-password "$DB_PASSWORD" --db-password "$db_site_password" --admin-password "$admin" --mariadb-user-host-login-scope='%'
  "$1" run --no-deps --rm -v "$work/backup:/opt/rollback:ro" backend \
    bench --site "$restore" restore "/opt/rollback/$sql" --db-root-password "$DB_PASSWORD" \
         --with-public-files "/opt/rollback/$public" --with-private-files "/opt/rollback/$private"
  "$1" up -d --no-deps backend
}
use_image "$restore_image"
restore_snapshot rc
after=$(rc exec -T backend env/bin/python - "$restore" "$installed_state" <"$root/scripts/upgrade_fixture.py" |
  sed -n 's/^OTKRYTIE_FIXTURE //p')
test "$after" = "$before"
if [[ -n $installed_overlay ]]; then
  assert_runtime_version rc "$installed_version"
  test "$(rc exec -T backend sha256sum sites/assets/locale/ru/LC_MESSAGES/otkrytie.mo | cut -d' ' -f1)" = "$old_mo"
  if [[ -n $relationship_before ]]; then
    test "$(relationship_fixture_at rc "$restore" rollback)" = "$relationship_before"
    echo "Relationship fixture restored under original dev9; new schemas and links absent."
  fi
  echo "Verified installed $installed_version backup on a separate Compose project with the original wheel and locale."
  if [[ $app_version == 0.1.0.dev2 ]]; then
    # Preserve the #13 public dev1 → dev2 updater path on the dev1 rollback project.
    bash "$root/scripts/update_cli_smoke.sh" "$upstream" "$work/pins.yaml" "$project-rollback" "$restore" "$previous" "$installed_overlay"
  else
    # The preceding rollback is newer than dev1. Never open that database under dev1.
    # Seed a separate stock site and install exact published dev1 before the
    # real CLI exercises already-published releases, never the candidate.
    test -n "$cli_dev1_overlay"
    cli_started=1
    use_image "$previous"
    prepare_stock_site cli_compose "$restore"
    cli_compose up -d --no-deps backend
    cli_before=$(fixture_at cli_compose "$restore" seed)
    test -n "$cli_before"
    cli_compose stop backend
    use_image "$cli_dev1_overlay"
    cli_compose run --rm --no-deps configurator
    cli_compose up -d --no-deps --force-recreate backend
    cli_compose exec -T backend bench --site "$restore" install-app otkrytie
    cli_compose exec -T backend bench --site "$restore" migrate
    assert_runtime_version cli_compose "$cli_installed_version"
    test "$(fixture_at cli_compose "$restore" updated)" = "$cli_before"
    bash "$root/scripts/update_cli_smoke.sh" "$upstream" "$work/pins.yaml" "$cli_project" "$restore" "$previous" "$cli_dev1_overlay"
    test "$(fixture_at cli_compose "$restore" updated)" = "$cli_before"
  fi
else
  echo "Verified restoration to a separate old-image Compose project"
  if [[ $mode == --app-overlay ]]; then
    dc down -v --remove-orphans
    rc down -v --remove-orphans
    # Reuse the immutable four-app baseline and the same seeded stock backup
    # made above. Every fork STARTS with its own original published wheel:
    # never get dev6/dev7 by upgrading a dev5 fixture. No upstream reinstall.
    for source_ver in 0.1.0.dev5 0.1.0.dev6 0.1.0.dev7; do (
      set -eu
      token=$(python3 -c 'import secrets;print(secrets.token_hex(8))')
      fork_project="otkrytie-upgrade-$token-rollback"
      source_tag="otkrytie:direct8-from-${source_ver##*.dev}-$token"
      test -z "$(docker ps -aq --filter "label=com.docker.compose.project=$fork_project")"
      test -z "$(docker volume ls -q --filter "label=com.docker.compose.project=$fork_project")"
      if docker image inspect "$source_tag" >/dev/null 2>&1; then exit 1; fi
      fork() { compose "$fork_project" "$@"; }
      use_image "$source_tag"
      cleanup_fork() {
        fork down -v --remove-orphans
        docker image rm --no-prune "$source_tag"
      }
      # select() verifies historical activation, public tag, asset origin,
      # all three payloads and local build recipe just like the host CLI.
      PYTHONPATH="$root/scripts" python3 - "$source_ver" "$previous" "$source_tag" <<'PYFIX'
from pathlib import Path
import subprocess, sys, tempfile
from app_update_release import select
version, base, tag = sys.argv[1:]
with tempfile.TemporaryDirectory() as scratch:
    release, _, src, dist = select(Path(scratch), "app-v" + version.replace(".dev", "-dev."))
    wheel = f"otkrytie-{version}-py3-none-any.whl"
    iid = subprocess.check_output(["docker", "image", "inspect", "-f", "{{.Id}}", base], text=True).strip()
    subprocess.run(["bash", src/"scripts/build_app_overlay.sh", iid, dist/wheel, release["files"][wheel], tag], check=True)
PYFIX
      trap cleanup_fork EXIT
      restore_snapshot fork
      test "$(fixture_at fork "$restore" old)" = "$before"
      fork exec -T backend bench --site "$restore" install-app otkrytie
      fork exec -T backend bench --site "$restore" migrate
      assert_runtime_version fork "$source_ver"
      test "$(fixture_at fork "$restore" updated)" = "$before"
      bash "$root/scripts/update_cli_smoke.sh" "$upstream" "$work/pins.yaml" "$fork_project" "$restore" "$previous" "$source_tag" direct8 "$source_ver"
      test "$(fixture_at fork "$restore" updated)" = "$before"
    ); done
  fi
fi

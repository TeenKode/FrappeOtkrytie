# Sourced only by upgrade_smoke.sh on the already seeded, disposable stock backup.
# The full adjacent canary emits its own final row; do not repeat it here.
route_matrix_nonadjacent() (
  set -euo pipefail
  sources=$(python3 "$root/scripts/release_route_matrix.py" sources "$app_version")
  mapfile -t versions <<< "$sources"
  [[ ${#versions[@]} -ge 1 ]]
  for source_ver in "${versions[@]:0:${#versions[@]}-1}"; do (
    set -euo pipefail
    token=$(python3 -c 'import secrets;print(secrets.token_hex(8))')
    old_project="otkrytie-upgrade-$token"
    recovery_project="$old_project-rollback"
    for project_id in "$old_project" "$recovery_project"; do
      test -z "$(docker ps -aq --filter "label=com.docker.compose.project=$project_id")"
      test -z "$(docker volume ls -q --filter "label=com.docker.compose.project=$project_id")"
    done
    source_tag="otkrytie:matrix-${source_ver##*.dev}-$token"
    if docker image inspect "$source_tag" >/dev/null 2>&1; then exit 1; fi
    fork() { compose "$old_project" "$@"; }
    recovery() { compose "$recovery_project" "$@"; }
    old_db() { fork ps -q db; }
    volume() { docker inspect -f '{{range .Mounts}}{{if eq .Destination "/home/frappe/frappe-bench/sites"}}{{.Name}}{{end}}{{end}}' "$("$1" ps -q backend)"; }
    cleanup_fork() {
      use_image "$source_tag"
      fork down -v --remove-orphans || :
      recovery down -v --remove-orphans || :
      docker image rm --no-prune "$source_tag" >/dev/null 2>&1 || :
    }
    trap cleanup_fork EXIT
    row=$(python3 "$root/scripts/release_route_matrix.py" source "$app_version" "$source_ver")
    base_id=$(docker image inspect -f '{{.Id}}' "$previous")
    PYTHONPATH="$root/scripts" python3 - "$row" "$base_id" "$source_tag" <<'PYFIX'
import json, subprocess, sys, tempfile
from pathlib import Path
from app_update_release import select
row, base, tag = json.loads(sys.argv[1]), *sys.argv[2:]
with tempfile.TemporaryDirectory() as scratch:
    a, _, src, dist = select(Path(scratch), row["tag"], channel=row["activation"])
    assert a["source_revision"] == row["source_revision"] and a["files"][row["wheel"]] == row["wheel_sha256"]
    subprocess.run(["bash", src/"scripts/build_app_overlay.sh", base, dist/row["wheel"], row["wheel_sha256"], tag], check=True)
PYFIX
    assert_published_overlay "$row" "$source_tag"
    use_image "$source_tag"
    restore_snapshot fork
    test "$(fixture_at fork "$restore" old)" = "$before"
    fork exec -T backend bench --site "$restore" install-app otkrytie
    fork exec -T backend bench --site "$restore" migrate
    assert_runtime_version fork "$source_ver"
    test "$(fixture_at fork "$restore" updated)" = "$before"
    # Take the only upgrade backup AFTER the old wheel is registered, not the stock backup.
    slot="sites/$restore/private/route-pre-upgrade"
    fork exec -T backend mkdir -m 700 "$slot"
    fork exec -T backend bench --site "$restore" backup --with-files --ignore-backup-conf --backup-path "/home/frappe/frappe-bench/$slot"
    dir="$work/prior-$token"; mkdir "$dir"
    fork cp "backend:/home/frappe/frappe-bench/$slot/." "$dir"
    shopt -s nullglob
    sq=("$dir"/*-database.sql.gz); pub=("$dir"/*-"${restore//./_}"-files.tar*); pv=("$dir"/*-private-files.tar*)
    [[ ${#sq[@]} == 1 && ${#pub[@]} == 1 && ${#pv[@]} == 1 ]]
    gzip -t "${sq[0]}"; tar tf "${pub[0]}" >/dev/null; tar tf "${pv[0]}" >/dev/null
    chmod a+rX "$dir" "$dir/"*
    oldvol=$(volume fork); dbid=$(old_db); test -n "$oldvol" && test -n "$dbid"
    # Exactly one target migrate; no install-app and no intermediate image.
    fork stop backend
    use_image "$candidate"
    fork run --rm --no-deps configurator
    fork up -d --no-deps --force-recreate backend
    test "$(volume fork)" = "$oldvol" && test "$(old_db)" = "$dbid"
    assert_runtime_version fork "$app_version"
    fork exec -T backend bench --site "$restore" migrate
    fork exec -T backend bench --site "$restore" execute otkrytie.checks.verify_site |
      jq -e --arg v "$app_version" '.versions.otkrytie == $v'
    test "$(fixture_at fork "$restore" updated)" = "$before"
    # Separate Compose project, DB and volume, previous wheel. No downgrade on the updated DB.
    use_image "$source_tag"
    restore_snapshot recovery "$dir" "${sq[0]##*/}" "${pub[0]##*/}" "${pv[0]##*/}"
    test "$(recovery ps -q db)" != "$dbid" && test "$(volume recovery)" != "$oldvol"
    assert_runtime_version recovery "$source_ver"
    recovery exec -T backend bench --site "$restore" execute otkrytie.checks.verify_site |
      jq -e --arg v "$source_ver" '.versions.otkrytie == $v'
    test "$(fixture_at recovery "$restore" updated)" = "$before"
    record_route "$row"
    # Retain the historic direct8 CLI check; start from the independently restored old wheel.
    case "$source_ver" in 0.1.0.dev[567])
      fork down -v --remove-orphans
      bash "$root/scripts/update_cli_smoke.sh" "$upstream" "$work/pins.yaml" "$recovery_project" "$restore" "$previous" "$source_tag" direct8 "$source_ver"
      test "$(fixture_at recovery "$restore" updated)" = "$before";;
    esac
  ); done
)

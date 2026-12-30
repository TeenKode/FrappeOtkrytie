#!/usr/bin/env bash
# Always use a fresh private Compose project; expose only an ephemeral loopback port.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
upstream=$(cd "${1:?path to the pinned official frappe_docker checkout}" && pwd)
image=${2:-otkrytie:smoke}
lock_value() { python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["images"][sys.argv[2]])' "$root/deploy/stack.lock.json" "$1"; }
expected=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["frappe_docker"])' "$root/deploy/stack.lock.json")
test "$(git -C "$upstream" rev-parse HEAD)" = "$expected"
test "$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$image")" = "$(git -C "$root" rev-parse HEAD)"
work=$(mktemp -d)
project=otkrytie-ci-$(python3 -c 'import secrets;print(secrets.token_hex(8))')
export COMPOSE_PARALLEL_LIMIT=1
export CUSTOM_IMAGE=${image%:*} CUSTOM_TAG=${image##*:} ERPNEXT_VERSION=unused PULL_POLICY=never
export DB_PASSWORD=$(python3 -c 'import secrets;print(secrets.token_hex(24))')
admin=$(python3 -c 'import secrets;print(secrets.token_hex(24))')
site=school-smoke.localhost
cat >"$work/pins.yaml" <<EOF
services:
  frontend:
    ports:
      - "127.0.0.1::8080"
    environment:
      FRAPPE_SITE_NAME_HEADER: school-smoke.localhost
  db:
    image: $(lock_value mariadb)
  redis-cache:
    image: $(lock_value redis)
  redis-queue:
    image: $(lock_value redis)
EOF
dc=(docker compose --env-file /dev/null -p "$project" -f "$upstream/compose.yaml" -f "$upstream/overrides/compose.mariadb.yaml" -f "$upstream/overrides/compose.redis.yaml" -f "$work/pins.yaml")
cleanup() { "${dc[@]}" down -v --remove-orphans; rm -rf -- "$work"; }
trap cleanup EXIT
"${dc[@]}" up -d db redis-cache redis-queue
"${dc[@]}" run --rm configurator
"${dc[@]}" run --no-deps --rm backend bench new-site "$site" --db-root-password "$DB_PASSWORD" --admin-password "$admin" --mariadb-user-host-login-scope='%'
"${dc[@]}" run --no-deps --rm backend bench --site "$site" install-app erpnext education hrms otkrytie
"${dc[@]}" run --no-deps --rm backend bench --site "$site" migrate
"${dc[@]}" run --no-deps --rm backend bench --site "$site" execute otkrytie.checks.verify_site
# Exercise the normal setup wizard server-side; do not fake its "completed" flag.
ARGS='[{"language":"English","country":"United States","currency":"USD","timezone":"UTC","company_name":"Smoke School","company_abbr":"SMK","chart_of_accounts":"Standard","fy_start_date":"2026-01-01","fy_end_date":"2026-12-31","enable_telemetry":0}]'
"${dc[@]}" run --no-deps --rm backend bench --site "$site" execute frappe.desk.page.setup_wizard.setup_wizard.setup_complete --args "$ARGS"
"${dc[@]}" up -d
# Wait for the actual HTTP path through nginx. No non-loopback listener.
for attempt in {1..60}; do
  if "${dc[@]}" exec -T backend env/bin/python -c '
import json, urllib.request as u
r=u.Request("http://frontend:8080/api/method/ping", headers={"Host":"school-smoke.localhost"})
assert json.load(u.urlopen(r, timeout=3))["message"]=="pong"'; then break; fi
  if [[ $attempt == 60 ]]; then exit 1; fi
  sleep 2
done
# Exercise Administrator login and the normal Desk entry point on this disposable site.
printf '%s' "$admin" | "${dc[@]}" exec -T backend env/bin/python -c '
import sys, requests
s=requests.Session()
s.headers["Host"]="school-smoke.localhost"
r=s.post("http://frontend:8080/api/method/login",data={"usr":"Administrator","pwd":sys.stdin.read()},timeout=15)
r.raise_for_status()
r=s.get("http://frontend:8080/api/method/frappe.auth.get_logged_user",timeout=15)
r.raise_for_status()
assert r.json()["message"]=="Administrator"
r=s.get("http://frontend:8080/desk",timeout=30)
r.raise_for_status()
assert "text/html" in r.headers["Content-Type"] and "/login" not in r.url'
endpoint=$( "${dc[@]}" port frontend 8080 )
# Use the installed package and the exact Education sources in the running image.
"${dc[@]}" exec -T backend env/bin/python - apps --installed \
  <"$root/scripts/education_locale_inventory.py" >"$work/education-locale.tsv"
cmp "$root/docs/education-locale.tsv" "$work/education-locale.tsv"
# Only this clean, disposable site opts in. The upgrade fixture stays unmodified.
"${dc[@]}" exec -T backend bench --site "$site" set-maintenance-mode on
"${dc[@]}" exec -T backend env/bin/python - "$site" enable <"$root/scripts/rooms_smoke.py"
"${dc[@]}" exec -T backend bench --site "$site" execute otkrytie.school_foundation.education_restricted.enable_registers --kwargs '{"confirm":"APPLY"}'
"${dc[@]}" exec -T backend bench --site "$site" set-maintenance-mode off
for lang in ru en; do
  "${dc[@]}" exec -T backend bench --site "$site" execute frappe.db.set_value --args "[\"User\",\"Administrator\",\"language\",\"$lang\"]"
  "${dc[@]}" exec -T backend bench --site "$site" clear-cache
  SMOKE_INTERNAL_EMAIL=0 SMOKE_ROOM_LINK=1 SMOKE_ADMIN_PASSWORD="$admin" \
    python3 "$root/scripts/form_smoke.py" "http://$endpoint" "$lang"
done
# Separate native secretary role and records on this disposable clean site only.
# The browser's authenticated actor is never Administrator for this workflow.
secretary_password=$(python3 -c 'import secrets; print(secrets.token_hex(24))')
if [[ ${GITHUB_ACTIONS:-false} == true ]]; then printf '::add-mask::%s\n' "$secretary_password"; fi
secretary_fixture=$(
  "${dc[@]}" exec -T -e "SMOKE_SECRETARY_PASSWORD=$secretary_password" backend \
    env/bin/python - "$site" <"$root/scripts/secretary_fixture.py" | sed -n 's/^OTKRYTIE_SECRETARY //p'
)
test -n "$secretary_fixture"
SMOKE_SECRETARY_FIXTURE="$secretary_fixture" SMOKE_SECRETARY_PASSWORD="$secretary_password" \
  python3 "$root/scripts/secretary_smoke.py" "http://$endpoint"
# Test print compatibility only on this disposable site and only when explicitly selected.
if [[ ${PRINT_COMPAT_SMOKE:-0} == 1 ]]; then
  if [[ ${GITHUB_ACTIONS:-false} == true ]]; then printf '::add-mask::%s\n' "$admin"; fi
  "${dc[@]}" exec -T -e "SMOKE_SITE=$site" -e "SMOKE_ADMIN_PASSWORD=$admin" backend \
    env/bin/python - <"$root/scripts/pdf_renderer_smoke.py"
fi

# Native read-only integrity canary, after all ordinary-user and print smoke checks.
"${dc[@]}" exec -T backend env/bin/python - "$site" <"$root/scripts/people_integrity_smoke.py"
"${dc[@]}" exec -T backend env/bin/python - "$site" exercise <"$root/scripts/rooms_smoke.py"
"${dc[@]}" exec -T backend env/bin/python - "$site" <"$root/scripts/native_class_move_smoke.py"
# Run before the annual move rehearsal changes batch validation.
email_probe() {
  "${dc[@]}" exec -T backend env/bin/python - "$site" "$1" <"$root/scripts/internal_email_smoke.py" |
    sed -n 's/^OTKRYTIE_EMAIL //p'
}
"${dc[@]}" exec -T backend bench --site "$site" set-maintenance-mode on
accounts_before=$(email_probe enable)
[[ $accounts_before =~ ^[0-9a-f]{64}$ ]]
"${dc[@]}" exec -T backend bench --site "$site" set-maintenance-mode off
"${dc[@]}" exec -T backend bench --site "$site" clear-cache
SMOKE_INTERNAL_EMAIL=1 SMOKE_SECRETARY_FIXTURE="$secretary_fixture" SMOKE_SECRETARY_PASSWORD="$secretary_password" \
  python3 "$root/scripts/secretary_smoke.py" "http://$endpoint"
"${dc[@]}" exec -T backend bench --site "$site" set-maintenance-mode on
test "$(email_probe check)" = "$accounts_before"
"${dc[@]}" exec -T backend bench --site "$site" set-maintenance-mode off
echo "Four students with NULL email, separate Customers, unchanged users and mail queue. Both mode guards passed."
# Last on this disposable bench. The rehearsal enables Education batch validation.
"${dc[@]}" exec -T backend env/bin/python - "$site" <"$root/scripts/year_enrollment_smoke.py"

#!/usr/bin/env bash
# Internal, disposable Compose project. Never operates on an existing site.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
upstream=$(cd "${1:?pinned frappe_docker checkout}" && pwd)
image=${2:-otkrytie:stage3-baseline}
[[ $image == otkrytie:stage3-baseline ]]
lock="$root/deploy/stack.lock.json"
test "$(git -C "$upstream" rev-parse HEAD)" = "$(jq -er .frappe_docker "$lock")"
revision=$(git -C "$root" rev-parse HEAD)
test "$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$image")" = "$revision"
docker run --rm --network none --entrypoint bash "$image" -c 'test ! -d apps/otkrytie'
work=$(mktemp -d)
random() { python3 -c 'import secrets,sys;print(secrets.token_hex(int(sys.argv[1])))' "$1"; }
export OTKRYTIE_STAGE3_PROJECT="otkrytie-stage3-$(random 8)"
export OTKRYTIE_STAGE3_SITE=stage3-synthetic.localhost OTKRYTIE_STAGE3_LAB=1
export CUSTOM_IMAGE=${image%:*} CUSTOM_TAG=${image##*:}
export COMPOSE_PARALLEL_LIMIT=1 ERPNEXT_VERSION=unused PULL_POLICY=never
DB_PASSWORD=$(random 24)
export DB_PASSWORD
admin=$(random 24)
db_site_password=$(random 24)
OTKRYTIE_STAGE3_PASSWORD_A=$(random 24)
OTKRYTIE_STAGE3_PASSWORD_B=$(random 24)
OTKRYTIE_STAGE3_PASSWORD_NONE=$(random 24)
export OTKRYTIE_STAGE3_PASSWORD_A OTKRYTIE_STAGE3_PASSWORD_B OTKRYTIE_STAGE3_PASSWORD_NONE
if [[ ${GITHUB_ACTIONS:-false} == true ]]; then
  printf '::add-mask::%s\n' "$DB_PASSWORD" "$admin" "$db_site_password" \
    "$OTKRYTIE_STAGE3_PASSWORD_A" "$OTKRYTIE_STAGE3_PASSWORD_B" "$OTKRYTIE_STAGE3_PASSWORD_NONE"
fi
cat >"$work/pins.yaml" <<EOF_PIN
services:
  db:
    image: $(jq -er .images.mariadb "$lock")
  redis-cache:
    image: $(jq -er .images.redis "$lock")
  redis-queue:
    image: $(jq -er .images.redis "$lock")
  frontend:
    environment:
      FRAPPE_SITE_NAME_HEADER: $OTKRYTIE_STAGE3_SITE
networks:
  default:
    internal: true
EOF_PIN
dc() {
  docker compose --env-file /dev/null -p "$OTKRYTIE_STAGE3_PROJECT" -f "$upstream/compose.yaml" \
    -f "$upstream/overrides/compose.mariadb.yaml" -f "$upstream/overrides/compose.redis.yaml" \
    -f "$work/pins.yaml" "$@"
}
cleanup() {
  local status=$?
  if [[ $status != 0 ]]; then dc logs --tail 35 db backend frontend || true; fi
  dc down -v --remove-orphans || true
  rm -rf -- "$work"
}
trap cleanup EXIT
# Before creating anything, prove the effective test configuration has no host
# port, no bind/external storage, and only the isolated private network.
dc config --format json | python3 -c '
import json,sys
cfg = json.load(sys.stdin)
nets = cfg["networks"]
if set(nets) != {"default"} or nets["default"].get("internal") is not True or nets["default"].get("external"):
    raise SystemExit("Stage3 must use one private internal network")
if any(v.get("external") for v in cfg.get("volumes", {}).values()):
    raise SystemExit("No external volumes permitted")
for svc, spec in cfg["services"].items():
    if spec.get("ports") or spec.get("network_mode") or any(v.get("type") != "volume" for v in spec.get("volumes", [])):
        raise SystemExit(f"{svc}: refusing host access")
'
dc up -d db redis-cache redis-queue
dc run --rm configurator
dc run --no-deps --rm backend bench new-site "$OTKRYTIE_STAGE3_SITE" \
  --db-root-password "$DB_PASSWORD" --db-password "$db_site_password" --admin-password "$admin" \
  --mariadb-user-host-login-scope='%'
dc run --no-deps --rm backend bench --site "$OTKRYTIE_STAGE3_SITE" install-app erpnext education hrms
dc run --no-deps --rm backend bench --site "$OTKRYTIE_STAGE3_SITE" set-config mute_emails 1
dc run --no-deps --rm backend bench --site "$OTKRYTIE_STAGE3_SITE" set-config otkrytie_stage3_fixture "$OTKRYTIE_STAGE3_PROJECT"
args='[{"language":"English","country":"United States","currency":"USD","timezone":"UTC","company_name":"Synthetic Stage3 School","company_abbr":"SS3","chart_of_accounts":"Standard","fy_start_date":"2026-01-01","fy_end_date":"2026-12-31","enable_telemetry":0}]'
dc run --no-deps --rm backend bench --site "$OTKRYTIE_STAGE3_SITE" execute frappe.desk.page.setup_wizard.setup_wizard.setup_complete --args "$args"
dc up -d --no-deps backend frontend websocket
wait_frontend() {
  dc exec -T backend env/bin/python - <<'PY'
import time, requests
with requests.Session() as session:
    session.trust_env = False
    for n in range(45):
        try:
            resp = session.get("http://frontend:8080/api/method/ping", headers={"Host": "stage3-synthetic.localhost"}, timeout=3)
            if resp.status_code == 200 and resp.json() == {"message": "pong"}:
                break
        except (requests.RequestException, ValueError):
            pass
        if n == 44:
            raise SystemExit("Stage 3 private frontend didn't become ready")
        time.sleep(2)
PY
}
inside() {
  local script=$1; shift
  dc exec -T -e OTKRYTIE_STAGE3_LAB -e OTKRYTIE_STAGE3_SITE -e OTKRYTIE_STAGE3_PROJECT \
    -e OTKRYTIE_STAGE3_PASSWORD_A -e OTKRYTIE_STAGE3_PASSWORD_B -e OTKRYTIE_STAGE3_PASSWORD_NONE \
    backend env/bin/python - "$@" <"$root/scripts/$script"
}
fixture() {
  inside stage3_fixture.py "$1" | sed -n 's/^OTKRYTIE_STAGE3_STATE //p'
}
wait_frontend
before=$(fixture seed)
[[ -n $before ]]
inside stage3_http_smoke.py initial "$before"
after=$(fixture revoke)
test "$before" = "$after"
dc restart backend
wait_frontend
inside stage3_http_smoke.py revoked "$after"
echo 'Stage 3 synthetic least-privilege check: native list/detail/file scope, field permissions, identity separation, and last-grant revocation passed.'

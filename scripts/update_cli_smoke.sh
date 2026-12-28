#!/usr/bin/env bash
# Only a disposable Synthetic Upgrade School fixture. No live addresses.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
upstream=$1 pins=$2 project=$3 site=$4 base=$5 old=$6 route=${7:-adjacent}
source_version=${8:-0.1.0.dev1}
case "$route:$source_version" in
  adjacent:0.1.0.dev1|direct:0.1.0.dev1|direct10:0.1.0.dev1|direct8:0.1.0.dev[567]) ;;
  *) exit 2 ;;
esac
[[ $project =~ ^otkrytie-upgrade-[a-f0-9]{16}-rollback$ && $site == rollback-smoke.localhost ]]
# Exercise the same root-only local mode as the Docker host. Preserve only
# the disposable Compose inputs, never runner credentials or HOME.
if (( EUID != 0 )); then
  [[ ${GITHUB_ACTIONS:-} == true ]] || { echo "Run this disposable CLI fixture as root" >&2; exit 1; }
  exec sudo -n --preserve-env=DB_PASSWORD,ERPNEXT_VERSION,PULL_POLICY,COMPOSE_PARALLEL_LIMIT,OTKRYTIE_CI_RELEASE_METADATA bash "$0" "$@"
fi
# sudo resets PATH. Re-enable only the public metadata fixture transport;
# credentials were confined to the previous workflow step and are never passed.
if [[ -n ${OTKRYTIE_CI_RELEASE_METADATA:-} ]]; then
  export PATH="$root/tests/ci_release_transport:$PATH"
fi
w=$(mktemp -d /root/otkrytie-cli-smoke.XXXXXXXX)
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
  queue-long: *app
  queue-short:
    <<: *app
    restart: unless-stopped
  scheduler: *app
  cron:
    init: true  # model a cron daemon which handles TERM, not sleep as PID 1
    image: $base
    command: ["sleep","infinity"]
    pull_policy: never
EOF
# Copy only this synthetic project's immutable inputs into the root-owned
# workspace. Do not chown Actions' checkout or the other fixture projects.
files=()
flags=()
for f in "$upstream/compose.yaml" "$upstream/overrides/compose.mariadb.yaml" "$upstream/overrides/compose.redis.yaml" "$pins"; do
  dest="$w/input-${#files[@]}.yaml"
  install -m 600 "$f" "$dest"
  files+=("$dest"); flags+=(--compose "$dest")
done
touch "$w/empty.env"
c=(docker compose --env-file "$w/empty.env" -p "$project")
for f in "${files[@]}"; do c+=(-f "$f"); done
c+=(-f "$w/app.override.yml")
"${c[@]}" up -d --no-deps --force-recreate backend frontend websocket queue-short queue-long scheduler cron
# Frappe migrate queues a search-index rebuild on long; the stock long
# worker covers all three queues. Keep it; deliberately leave the redundant
# short worker stopped so successive real migrations can drain normally.
test "$(docker inspect -f '{{json .Config.Cmd}}' "$("${c[@]}" ps -q queue-long)")" = '["bench","worker","--queue","long,default,short"]'
"${c[@]}" stop queue-short
old_queue=$("${c[@]}" ps -a -q queue-short)
test -n "$old_queue"
"${c[@]}" exec -T backend bench --site "$site" set-maintenance-mode off
before=$("${c[@]}" exec -T backend env/bin/python - "$site" updated < "$root/scripts/upgrade_fixture.py" | sed -n 's/^OTKRYTIE_FIXTURE //p')
test -n "$before"
infra=$("${c[@]}" ps -q db redis-cache redis-queue)
cli=("$root/scripts/otkrytie-update" --state-dir "$w/state")
mkdir -m 700 "$w/backup"
init=(init --project "$project" --site "$site" "${flags[@]}" --override "$w/app.override.yml" --env-file "$w/empty.env" --backup-dir "$w/backup")
# No mount stub: default must reject the actual local device; opt in once.
if "${cli[@]}" "${init[@]}" >"$w/rejected" 2>&1; then exit 1; fi
grep -F "independent mounted" "$w/rejected"
test ! -e "$w/state/config.json"
"${cli[@]}" "${init[@]}" --backup-mode local
jq -e '.backup_mode == "local"' "$w/state/config.json"
if [[ $route != adjacent ]]; then
  target_ver=0.1.0.dev5; target_tag=app-v0.1.0-dev.5
  if [[ $route == direct10 ]]; then
    target_ver=0.1.0.dev10; target_tag=app-v0.1.0-dev.10
  elif [[ $route == direct8 ]]; then
    target_ver=0.1.0.dev8; target_tag=app-v0.1.0-dev.8
  fi
  "${cli[@]}" plan --tag "$target_tag" | tee "$w/plan.log"
  grep -F "$source_version -> $target_ver; $target_tag" "$w/plan.log"
  test ! -e "$w/state/transaction.json"
  test -z "$(ls -A "$w/backup")"
else
  "${cli[@]}" plan --tag app-v0.1.0-dev.2
fi
# One configured site, one persistent updater state and one originally stopped
# worker throughout. Never re-initialize or recreate the fixture between hops.
assert_fixture() {
  test "$infra" = "$("${c[@]}" ps -q db redis-cache redis-queue)"
  test -z "$("${c[@]}" ps --status running -q queue-short)"
  test "$old_queue" = "$("${c[@]}" ps -a -q queue-short)"
  test -n "$("${c[@]}" ps --status running -q cron)"
  test "$base_id" = "$(docker image inspect -f '{{.Id}}' "$original")"
  local after
  after=$("${c[@]}" exec -T backend env/bin/python - "$site" updated < "$root/scripts/upgrade_fixture.py" | sed -n 's/^OTKRYTIE_FIXTURE //p')
  test "$before" = "$after"
}
assert_hop() {
  local ver=$1 revision=$2 wheel=$3 count=$4; shift 4
  local previous_image candidate ids receipt
  previous_image=$(docker inspect -f '{{.Image}}' "$("${c[@]}" ps -q backend)")
  if [[ $route == direct ]]; then
    # Test-only launcher, never copied to the installed CLI. Inject failure
    # after real validation, services and maintenance-off, before the live GET.
    python3 -IB "$root/tests/validated_failure_driver.py" "$w/state" "$project" "$site" "$@"
    run=$(jq -er 'select(.phase=="validated" and .operation=="check frontend live")|.run' "$w/state/transaction.json")
    test -z "$("${c[@]}" ps -q --status running frontend websocket scheduler queue-long cron)"
    "${cli[@]}" status | grep -F 'check frontend live'
    "${cli[@]}" resume --ack-run "$run"
    test ! -e "$w/state/transaction.json"
  elif [[ $route == direct8 ]]; then
    "${cli[@]}" "$@" | tee "$w/apply.log"
    grep -Fx 'Locale-only route: prepare isolated DB online; restore the fresh backup once; native migrate.' "$w/apply.log"
    grep -Fx 'verify database version and native locale' "$w/apply.log"
    awk '/^Starting: isolated database setup/{w=NR} /^fencing$/{f=NR} /^backup$/{b=NR} /^verified$/{v=NR}
         END{exit !(0<w && w<f && f<b && b<v)}' "$w/apply.log"
    for marker in backup verified migrating validated complete; do
      test "$(grep -Fxc "$marker" "$w/apply.log")" -eq 1
    done
  elif [[ $route == direct10 ]]; then
    "${cli[@]}" "$@" | tee "$w/apply.log"
    if grep -Fq 'Isolated restore storage: RAM (' "$w/apply.log" &&
       ! grep -Fq 'Isolated restore storage: disk (' "$w/apply.log"; then
      grep -Fx 'Verified isolated RAM database mount and memory limits' "$w/apply.log"
    fi
  else
    "${cli[@]}" "$@"
  fi
  candidate=$(docker inspect -f '{{.Image}}' "$("${c[@]}" ps -q backend)")
  test "$candidate" != "$previous_image"
  test "$(docker image inspect -f '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$candidate")" = "$revision"
  test "$(docker image inspect -f '{{ index .Config.Labels "io.teenkode.otkrytie.wheel-sha256" }}' "$candidate")" = "$wheel"
  test "$(docker image inspect -f '{{ index .Config.Labels "io.teenkode.otkrytie.base-image-id" }}' "$candidate")" = "$base_id"
  if [[ $route != direct ]]; then
    ids=$("${c[@]}" ps -q)
    "${cli[@]}" "$@" | tee "$w/noop.log"
    grep -Fx "Already current: $ver. No services, images or data changed." "$w/noop.log"
    test "$ids" = "$("${c[@]}" ps -q)"
    echo "Verified same-version CLI for $ver was a no-op."
  fi
  # The adjacent dev5 case above already tests the exact target's no-op.
  # Repeating it on the direct fixture only downloads the same release again.
  # Prioritize the independent post-upgrade restore here instead.
  assert_fixture
  receipt=$(jq -sre --arg old "$previous_image" --arg new "$candidate" --arg src "$revision" --arg sha "$wheel" --argjson n "$count" '
    select(length == $n) | map(select(.phase == "complete" and .old == $old and .candidate == $new and .revision == $src and .wheel == $sha))
    | select(length == 1) | .[0].run' "$w/state"/receipt-*.json)
  test -s "$w/backup/$receipt/checksums.json"
  test ! -e "$w/backup/$receipt/retained-images.tar"
  jq -e '.["recovery.json"] and (.["retained-images.tar"] | not)' "$w/backup/$receipt/checksums.json"
  "${cli[@]}" check-local-backup --run "$receipt"
  jq -e --arg base "$base_id" --arg old "$previous_image" '.original_id == $base and .retained_id == $old and .backup_mode == "local"' "$w/backup/$receipt/recovery.json"
  test "$(find "$w/backup" -mindepth 1 -maxdepth 1 -type d | wc -l)" -eq "$count"
  echo "Verified published $ver: $revision, wheel $wheel; isolated restore, fixture/infra preserved."
}
# Isolated fork of the real pre-update backup. Restore the already seeded database
# instead of rebuilding an image or installing the upstream apps again.
restore_prior_fixture() (
  set -euo pipefail
  checkpoint=$1 purpose=$2
  [[ $purpose == rollback || ( $purpose == direct && $source_version == 0.1.0.dev1 ) ]]
  cpmeta="$checkpoint/recovery.json"; src="$checkpoint/backup"
  jq -e --arg old "$(docker image inspect -f '{{.Id}}' "$old")" --arg v "$source_version" \
    '.retained_id == $old and .versions.otkrytie == $v' "$cpmeta" >/dev/null
  clone=otkrytie-upgrade-$(python3 -c 'import secrets;print(secrets.token_hex(8))')-rollback
  [[ $clone != "$project" ]]
  test -z "$(docker ps -aq --filter "label=com.docker.compose.project=$clone")"
  test -z "$(docker volume ls -q --filter "label=com.docker.compose.project=$clone")"
  r=(docker compose --env-file "$w/empty.env" -p "$clone")
  for input in "${files[@]}"; do r+=(-f "$input"); done
  # The old wheel, fresh DB/Redis/site volume, no published frontend, workers,
  # or external recipients. Never reuse/source live endpoint configuration.
  export CUSTOM_IMAGE=${old%:*} CUSTOM_TAG=${old##*:}
  trap '"${r[@]}" down -v --remove-orphans' EXIT
  "${r[@]}" up -d db redis-cache redis-queue
  # Honor the upstream DB healthcheck dependency before bench new-site.
  "${r[@]}" run --rm configurator
  "${r[@]}" run --rm --no-deps backend bench new-site "$site" --db-root-password "$DB_PASSWORD" \
    --admin-password "$(python3 -c 'import secrets;print(secrets.token_hex(24))')" --mariadb-user-host-login-scope=%
  "${r[@]}" up -d --no-deps backend
  be=$("${r[@]}" ps -q backend)
  test "$(docker inspect -f '{{.Image}}' "$be")" = "$(jq -r .retained_id "$cpmeta")"
  test "$("${r[@]}" ps -q db)" != "$("${c[@]}" ps -q db)"
  volfmt='{{range .Mounts}}{{if eq .Destination "/home/frappe/frappe-bench/sites"}}{{.Name}}{{end}}{{end}}'
  v=$(docker inspect -f "$volfmt" "$be"); test -n "$v"
  test "$v" != "$(docker inspect -f "$volfmt" "$("${c[@]}" ps -q backend)")"
  shopt -s nullglob
  sq=("$src"/*-database.sql.gz); pv=("$src"/*-private-files.tar*); pub=("$src"/*-"${site//./_}"-files.tar*)
  [[ ${#sq[@]} == 1 && ${#pv[@]} == 1 && ${#pub[@]} == 1 ]]
  loc=/tmp/otkrytie-fixture-restore
  docker exec "$be" mkdir -m 700 "$loc"
  uid=$(docker exec "$be" id -u); gid=$(docker exec "$be" id -g)
  [[ $uid =~ ^[1-9][0-9]*$ && $gid =~ ^[0-9]+$ ]]
  for source in "${sq[0]}" "${pub[0]}" "${pv[0]}"; do docker cp "$source" "$be:$loc/"; done
  docker exec -u 0 "$be" chown -R "$uid:$gid" "$loc"
  # Transfer the permitted backup/site encryption keys, not the source's DB
  # credentials or Redis endpoints. This synthetic fixture uses unencrypted backups.
  keys=$(jq -sc '.[0]*.[1]|with_entries(select(.key=="encryption_key" or .key=="backup_encryption_key"))' \
    "$checkpoint/config/common_site_config.json" "$checkpoint/config/site_config.json")
  docker exec -i "$be" env/bin/python -c 'import json,pathlib,sys
p=pathlib.Path("sites",sys.argv[1],"site_config.json");p.write_text(json.dumps(json.loads(p.read_text())|json.load(sys.stdin)))' "$site" <<< "$keys"
  docker exec "$be" bench --site "$site" restore "$loc/${sq[0]##*/}" --non-interactive --db-root-password "$DB_PASSWORD" \
    --with-public-files "$loc/${pub[0]##*/}" --with-private-files "$loc/${pv[0]##*/}"
  recovered=$("${r[@]}" exec -T backend env/bin/python - "$site" updated < "$root/scripts/upgrade_fixture.py" | sed -n 's/^OTKRYTIE_FIXTURE //p')
  test "$recovered" = "$before"
  "${r[@]}" exec -T backend bench --site "$site" execute otkrytie.checks.verify_site | jq -e --arg v "$source_version" '.versions.otkrytie == $v'
  if [[ $purpose == direct ]]; then
    bash "$0" "$upstream" "$pins" "$clone" "$site" "$base" "$old" direct
  else
    if [[ $route == direct10 ]]; then
      # Same existing native gate and same backup, no extra migration/image
      # build. Require actual bounded Docker RAM and constrained disk restore.
      python3 -IB "$root/tests/native_restore_storage_probe.py" "$be" \
        "$("${r[@]}" ps -q db)" "$("${r[@]}" ps -q redis-queue)" "$site" "$checkpoint"
    fi
    echo "Verified rollback to $source_version: same role grants, data and files on separate DB/volume."
  fi
)
if [[ $route == direct10 ]]; then
  assert_hop 0.1.0.dev10 c6009d65257b85e9f31089e81ee3a8cac1a27ef8 31182bf4360bd2f05f8ee92e0b23eb0e96ad01706f60931f21bb8247ae117d85 1 apply --tag app-v0.1.0-dev.10
  direct_run=$(jq -ser 'select(length == 1) | .[0].run' "$w/state"/receipt-*.json)
  "${cli[@]}" retention-plan | tee "$w/retention.log"
  grep -F "Keep $direct_run (newest 3 verified" "$w/retention.log"
  grep -Fx "Retention: no backup files eligible for removal." "$w/retention.log"
  test -z "$(find "$w/state" -maxdepth 1 -name 'retention-*.json' -print -quit)"
  restore_prior_fixture "$w/backup/$direct_run" rollback
  assert_fixture
  "${c[@]}" rm --stop --force -v cron
  exit 0
fi
if [[ $route == direct8 ]]; then
  # No test driver and no uncaptured preparatory upgrades in this state dir.
  # The exact same installed command/set of checks is used on the Docker host.
  assert_hop 0.1.0.dev8 3cb2490749deefb2d47d517be7568e19b3893a5d 0f0039322755e917c408c4bdad2b99540770b5a568964fb69bb756f566f59070 1 apply --tag app-v0.1.0-dev.8
  direct_run=$(jq -ser 'select(length == 1) | .[0].run' "$w/state"/receipt-*.json)
  restore_prior_fixture "$w/backup/$direct_run" rollback
  assert_fixture
  "${c[@]}" rm --stop --force -v cron
  echo "Verified direct $source_version -> 0.1.0.dev8 (plan, single apply/backup, no-op, old-version restore)."
  exit 0
fi
if [[ $route == direct ]]; then
  assert_hop 0.1.0.dev5 c7981179d56f1eb3f5b3730c12c0384cb96ab254 c6a9d5f7921cb2cfb77a5d0d909d578fc076e4e754da92cb2013a8ab16ae20e3 1 apply --tag app-v0.1.0-dev.5
  direct_run=$(jq -ser 'select(length == 1) | .[0].run' "$w/state"/receipt-*.json)
  restore_prior_fixture "$w/backup/$direct_run" rollback
  assert_fixture
  "${c[@]}" rm --stop --force -v cron
  echo "Direct published dev1→dev5: one transaction, one prior-version backup, one target image."
  exit 0
fi
assert_hop 0.1.0.dev2 84c93dd4b2f06a7da1904b062c5138862ce4f0b9 5c49012ebb5a0afc1a2b11c49e9b89941ec7ab5025a6f646f8da35b8486b081b 1 apply --tag app-v0.1.0-dev.2
# This specific earliest fixture is intentionally kept for the explicit
# missing-pin/restore proof after the fourth successful update.
first=$(jq -ser 'select(length == 1) | .[0].run' "$w/state"/receipt-*.json)
touch "$w/state/keep-$first"

# Keep both historical transitions after main has advanced. Each uses the
# real immutable public artifact, on the same fixture and updater state.
assert_hop 0.1.0.dev3 3a3221caf5ec2ee700d2ec531ac51c7524c98402 b4d7ac6e4e488354a04f85352019873e7fa22de63b46c37e30a5901cbeb74728 2 apply --tag app-v0.1.0-dev.3

assert_hop 0.1.0.dev4 2109a99826ea5eb22dd787e3509dc8c4b2a733b5 573751fbd87bd297a58325c01ba05392da19c17ea3e9367a8280ac019b4e139a 3 apply --tag app-v0.1.0-dev.4

# Bare CLI uses only approved main. After the channel advances, exercise
# the exact historical dev5 rather than skipping it or fetching a candidate.
git init -q "$w/channel"
git -C "$w/channel" fetch -q --no-tags --depth=1 https://github.com/TeenKode/FrappeOtkrytie.git refs/heads/main
approval=deploy/app-only/release-approved.json
git -C "$w/channel" show "FETCH_HEAD:$approval" > "$w/channel.json"
dev5_args=()
if jq -e '.approved == true and .tag == "app-v0.1.0-dev.5"' "$w/channel.json" >/dev/null; then
  test "$(git -C "$w/channel" rev-parse "FETCH_HEAD:$approval")" = b5e72b2d61709726154bc0058f57cc59c5503459
else
  dev5_args=(apply --tag app-v0.1.0-dev.5)
fi
assert_hop 0.1.0.dev5 c7981179d56f1eb3f5b3730c12c0384cb96ab254 c6a9d5f7921cb2cfb77a5d0d909d578fc076e4e754da92cb2013a8ab16ae20e3 4 "${dev5_args[@]}"
# Earlier recovery points must remain usable after all four hops. Deliberately
# remove ONLY this disposable dev1 pin, not any image or application container.
first=$(jq -sre 'sort_by(.run)[0].run' "$w/state"/receipt-*.json)
"${cli[@]}" check-local-backup --run "$first"
restore_prior_fixture "$w/backup/$first" direct
first_old=$(jq -er .retained_id "$w/backup/$first/recovery.json")
pin=otkrytie-recovery-${first_old#sha256:}
scope=$(jq -r '.pin_scope // empty' "$w/backup/$first/recovery.json")
if [[ -n $scope ]]; then pin="$pin-$scope"; fi
test "$(docker inspect -f '{{ index .Config.Labels "io.teenkode.otkrytie.local-recovery-image" }}' "$pin")" = "$first_old"
docker container rm "$pin"
if "${cli[@]}" check-local-backup --run "$first" > "$w/missing-pin" 2>&1; then exit 1; fi
grep -F "Missing/ambiguous local recovery pin: $pin" "$w/missing-pin"
assert_fixture
# The caller owns this isolated project's teardown. Drop just the fixture-only
# cron first, since it is not present in its original Compose definition.
"${c[@]}" rm --stop --force -v cron

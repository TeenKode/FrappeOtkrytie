"""CLI for an already-installed, single-site, local Frappe application overlay."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import signal
import tempfile
import time

from app_release_guard import require
from app_update_backup import archive, archive_images, backup_destination, local_space, rehearse, sha
from app_update_release import DEV1, HISTORICAL, relation, select

STATE = Path("/var/lib/otkrytie-update")
APPS = ("backend", "frontend", "websocket", "queue-short", "queue-long", "scheduler")
TARGET = (*APPS, "configurator")
INFRA = ("db", "redis-cache", "redis-queue")
ID = r"sha256:[0-9a-f]{64}"
PREFIX = "io.teenkode.otkrytie."
BENCH = "/home/frappe/frappe-bench"
ACTIVE = "transaction.json"


def run(*args, data=None):
    p = subprocess.run([str(x) for x in args], input=data, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, text=True)
    if p.returncode:
        # Compose/config/backup output can include environment or personal data.
        # Show only operation, not data, credentials or untrusted error output.
        op = next((x for x in ("ready-for-migration", "migrate", "backup", "restore", "buildx", "verify_site")
                   if x in args), args[1] if len(args) > 1 else args[0])
        # Emit only a closed vocabulary of useful failure classes, never
        # database passwords, arbitrary stdout/stderr, records or SQL.
        known=("No space left on device","Permission denied","Connection refused","Access denied",
               "ModuleNotFoundError","FileNotFoundError","OperationalError","TimeoutError","JSONDecodeError")
        hint=next((x for x in known if x in (p.stdout + p.stderr)),"")
        if "new-site" in args: op="isolated bench new-site"
        elif "otkrytie.checks.verify_site" in args: op="verify_site"
        raise RuntimeError(f"{Path(str(args[0])).name} {op}: exit {p.returncode}" + (" ("+hint+")" if hint else ""))
    return p.stdout.strip()


def docker(*args, **kwargs):
    return run("docker", *args, **kwargs)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def atomic(path, data, mode=0o600):
    fd, name = tempfile.mkstemp(prefix=".otkrytie-update-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchmod(f.fileno(), mode)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
        parent = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    finally:
        Path(name).unlink(missing_ok=True)


def save(path, obj):
    atomic(path, json.dumps(obj, ensure_ascii=False, indent=2).encode())


def live(sub):
    return json.loads(docker("inspect", sub))[0]


def image(ref):
    return json.loads(docker("image", "inspect", ref))[0]


def context():
    require(not any(os.getenv(k) for k in ("DOCKER_HOST", "COMPOSE_FILE", "COMPOSE_PROFILES")),
            "Remote daemon / implicit Compose overlays or profiles are unsupported")
    ctx = docker("context", "show")
    ep = docker("context", "inspect", ctx, "-f", "{{.Endpoints.docker.Host}}")
    require(re.fullmatch(r"unix://(/var/run/docker\.sock|/run/user/[0-9]+/docker\.sock)", ep)
            and Path(ep[7:]).is_socket(), "Local Docker socket required")


def priv(path):
    require(not path.is_symlink() and path.is_file() and path.stat().st_uid == os.geteuid()
            and not path.stat().st_mode & 0o022, "Unsafe or missing administrator-owned input: " + str(path))
    return str(path.resolve())


class Stack:
    def __init__(self, c):
        self.c = c
        self.files = [Path(p) for p in c["files"]]
        self.ov = self.files[-1]
        self.env = c.get("env_file")
        self.site = c["site"]
        self.project = c["project"]

    def dc(self, *args, override=None):
        files = [*self.files[:-1], override or self.ov]
        env = ["--env-file", self.env] if self.env else []
        return docker("compose", "--project-directory", self.files[0].parent, "-p", self.project, *env,
                      *(y for f in files for y in ("-f", f)), *args)

    def config(self, override=None):
        return json.loads(self.dc("config", "--format", "json", override=override))

    def running(self):
        rows = {}
        ids = docker("ps", "-q", "--filter", "label=com.docker.compose.project=" + self.project).split()
        for cid in ids:
            row = live(cid)
            label = row["Config"]["Labels"]
            name = label["com.docker.compose.service"]
            require(row["State"]["Status"] == "running", "Paused/restarting or unstable service: " + name)
            require(name not in rows and label.get("com.docker.compose.oneoff", "").lower() != "true" and
                    name in (*APPS, *INFRA, "cron"), "Unknown/duplicate running service or concurrent one-off: " + name)
            rows[name] = row
        return rows

    def inactive(self, running, volume):
        # A manually stopped restart:always container can revive after dockerd
        # restarts, including midway through a migration. Never modify a
        # deliberately stopped service; reject an unsafe setup before downtime.
        seen = {row["Id"] for row in running.values()}
        ids = set()
        for f in ("label=com.docker.compose.project=" + self.project, "volume=" + volume):
            ids.update(docker("ps", "-a", "-q", "--no-trunc", "--filter", f).split())
        for cid in sorted(ids - seen):
            row = live(cid)
            require(row["State"]["Status"] in ("exited","created") and
                    row["HostConfig"]["RestartPolicy"]["Name"] in ("","no","on-failure","unless-stopped"),
                    "Inactive container can restart during migration or is unstable: " + row["Name"])

    def bench(self, *args):
        return self.dc("exec", "-T", "backend", "bench", "--site", self.site, *args)

    def preflight(self):
        rows = self.running()
        require({"backend", *INFRA} <= rows.keys(), "Expected existing running backend, db and Redis")
        cfg = self.config()["services"]
        require(set(TARGET) <= cfg.keys(), "Unsupported Compose service names")
        be = rows["backend"]
        for s, row in rows.items():
            if s in APPS:
                lab = row["Config"]["Labels"]
                require(lab.get("com.docker.compose.project.config_files", "").split(",") == list(map(str, self.files)),
                        f"{s}: Compose file list differs from running project")
                require(lab.get("com.docker.compose.config-hash") ==
                        self.dc("config", "--hash", s).split()[-1], f"{s}: rendered service has unapplied changes")
        appimg = cfg["backend"]["image"]
        old = be["Image"]
        for s in TARGET:
            require(cfg[s].get("image") == appimg and cfg[s].get("pull_policy") == "never" and
                    (s not in rows or rows[s]["Image"] == old), "Mixed overlay/configuration: " + s)
        require(re.fullmatch(r"[a-z0-9][a-z0-9_-]*:[\w.-]+", appimg) and image(appimg)["Id"] == old,
                "Running image tag moved or unsupported local reference")
        for name in ("backend","websocket"):
            row = rows.get(name)
            require(not cfg[name].get("ports") and cfg[name].get("network_mode") != "host" and
                    (row is None or (not row["HostConfig"].get("PublishAllPorts")
                                     and not any(row["NetworkSettings"]["Ports"].values()))),
                    name + " must not be published directly")
        vols = [v for v in be["Mounts"] if v["Destination"] == BENCH + "/sites"]
        require(len(vols) == 1 and vols[0]["Type"] == "volume", "Expected an existing named sites volume")
        consumers = docker("ps", "-q", "--no-trunc", "--filter", "volume=" + vols[0]["Name"]).split()
        require(set(consumers) <= {r["Id"] for r in rows.values()}, "Other containers use the site volume")
        self.inactive(rows, vols[0]["Name"])
        sites = self.dc("exec", "-T", "backend", "env/bin/python", "-c",
                        'import json,pathlib;print(json.dumps(sorted(x.parent.name for x in pathlib.Path("sites").glob("*/site_config.json"))))')
        require(json.loads(sites) == [self.site], "Only one exact existing site per bench is supported")
        conf = self.dc("exec", "-T", "backend", "env/bin/python", "-c",
                       'import json,sys;from pathlib import Path;p=Path("sites");c=json.loads((p/"common_site_config.json").read_text());c.update(json.loads((p/sys.argv[1]/"site_config.json").read_text()));print(int(c.get("maintenance_mode",0)))',
                       self.site)
        require(conf == "0", "Existing maintenance window detected: refusing to change its state")
        inventory = self.dc("exec", "-T", "backend", "cat", "sites/apps.txt").splitlines()
        require(inventory.count("otkrytie") == 1,
                "Missing or duplicate otkrytie in sites/apps.txt: check your overlay configurator (not install-app)")
        versions = json.loads(self.bench("execute", "otkrytie.checks.verify_site"))["versions"]
        require(set(json.loads(self.bench("list-apps", "--format", "json"))[self.site]) == set(versions),
                "Unexpected installed apps; refusing to operate")
        labels = image(old)["Config"]["Labels"]
        base = labels.get(PREFIX + "base-image-id", "")
        require(re.fullmatch(ID, base), "Missing original four-app image label")
        original = "otkrytie-four-apps-original:sha-" + base[7:]
        if self.c.get("backup_mode") == "local":
            # A classic Engine may remove an alias while retaining the image.
            # Never overwrite/reconstruct tags implicitly during a read-only plan.
            require(image(base)["Id"] == base, "Original immutable four-app base is unavailable")
            require(tag_ids(original), f"Missing local base tag; restore only if still absent: docker image tag {base} {original}")
        require(image(original)["Id"] == base, "Original immutable four-app base is unavailable/tag moved")
        return rows, appimg, old, labels, base, original, versions, vols[0]["Name"]

    def retag_override(self, oldref, tag):
        data = self.ov.read_bytes()
        # Preserve comments, permissions and unrelated override directives. If
        # an inline/custom construction can't be changed unambiguously, stop.
        rx = rb'(?m)^(\s*image:[ \t]*)(["\']?)' + re.escape(oldref.encode()) + rb'\2([ \t]*(?:#[^\r\n]*)?\r?)$'
        proposed, n = re.subn(rx, lambda m: m[1]+m[2]+tag.encode()+m[2]+m[3], data)
        require(n, "Cannot identify the active image in the last override")
        with tempfile.NamedTemporaryFile(dir=self.ov.parent, suffix=".yaml") as f:
            f.write(proposed); f.flush()
            new = self.config(Path(f.name))
        expected = self.config()
        for name in TARGET:
            expected["services"][name]["image"] = tag
        # Compose also retains x-* extension mappings in its JSON rendering.
        # An image anchor changes there as well as in each consuming service.
        # Account only for the same scalar replacement, never discard the
        # extension or allow any other service/extension change.
        for key, ext in expected.items():
            nxt = new.get(key)
            if (key.startswith("x-") and isinstance(ext, dict) and isinstance(nxt, dict)
                    and ext.get("image") == oldref and nxt.get("image") == tag):
                ext["image"] = tag
        require(new == expected, "Rendered Compose change goes beyond the app image; refusing")
        return data, proposed


def oneoff_versions(output):
    # The official image's entrypoint writes this banner to stdout before
    # exec'ing Bench. Only accept its known banner and one complete JSON reply.
    lines = output.strip().splitlines()
    if lines and lines[0] == "Linking fresh assets to volume...":
        lines = lines[1:]
    require(len(lines) == 1, "Unexpected output before or after one-off Bench verification")
    obj = json.loads(lines[0])
    require(isinstance(obj, dict) and isinstance(obj.get("versions"), dict), "Missing one-off Bench versions")
    return obj["versions"]


def verify_candidate(new, base, release, wheel_hash):
    labels = new["Config"]["Labels"]
    require(labels.get(PREFIX + "base-image-id") == base["Id"], "Candidate base-image label differs")
    require(labels.get(PREFIX + "wheel-sha256") == wheel_hash, "Candidate wheel checksum label differs")
    require(labels.get("org.opencontainers.image.revision") == release["source_revision"], "Candidate source commit label differs")
    original, layers = base["RootFS"]["Layers"], new["RootFS"]["Layers"]
    # Match the builder's existing verify_app_overlay contract. WORKDIR and
    # RUN can legitimately produce more than one appended filesystem layer.
    require(original and len(layers) > len(original) and layers[:len(original)] == original,
            "Candidate did not preserve the entire original filesystem layer chain")


def tag_ids(name):
    return docker("image", "ls", "-q", "--no-trunc", "--filter", "reference=" + name).split()


def retain(image_id, name):
    found = tag_ids(name)
    require(not found or found == [image_id], "Reserved image tag has moved: " + name)
    if not found:
        docker("image", "tag", image_id, name)
    require(image(name)["Id"] == image_id, "Could not retain image")


PIN_MODE = "docker-pins-v1"
PIN_LABEL = PREFIX + "local-recovery-image"


def pin_name(iid):
    require(isinstance(iid, str) and re.fullmatch(ID, iid), "Invalid recovery image ID")
    return "otkrytie-recovery-" + iid[7:]


def local_pins(record, create=False):
    """Stopped, unnetworked references: prevent image prune -a, not container/system prune."""
    require(record.get("image_storage") == PIN_MODE and record.get("backup_mode") == "local",
            "Not a local image-pin recovery copy")
    base, old = record["original_id"], record["retained_id"]
    images = dict.fromkeys((base, old, record["db_image"], record["redis_image"], record["redis_cache_image"]))
    names = {iid: pin_name(iid) for iid in images}
    require(record["original"] == "otkrytie-four-apps-original:sha-" + base[7:]
            and record["retained"] == "otkrytie-rollback:sha-" + old[7:], "Unexpected recovery tags")
    refs = {iid:iid for iid in images}
    # Engine/containerd prune protects the *named reference* used by a
    # container. A container created by ID alone can preserve a different
    # alias for the same digest while dropping our recovery alias.
    refs.update({base:record["original"], old:record["retained"]})
    for tag, iid in ((record["original"], base), (record["retained"], old)):
        found = tag_ids(tag)
        if not found:
            require(not create, f"Missing recovery tag; restore only if still absent: docker image tag {iid} {tag}")
            # Exact image ID and pin below remain mandatory. Some classic
            # engines remove aliases without deleting the pinned image.
            print(f"Recovery alias absent: {tag}; checking immutable {iid} instead.", flush=True)
        else:
            require(found == [iid] and image(tag)["Id"] == iid, "Recovery image tag moved: " + tag)
    for iid, name in names.items():
        meta = image(iid)
        require(meta["Id"] == iid, "Wrong recovery image ID")
        images[iid] = meta
        # A deterministic name can already exist. Inspect; never adopt a foreign
        # container or delete/recreate an object on an ambiguous lookup failure.
        ids = docker("container", "ls", "-aq", "--no-trunc", "--filter", "name=^/" + name + "$").split()
        if create and not ids:
            # Override any inherited VOLUME so Docker does not make anonymous
            # volumes or copy image directories. Never start these containers.
            volumes = sorted((meta["Config"].get("Volumes") or {}).keys())
            require(all(re.fullmatch(r"/[a-zA-Z0-9_./-]+", v) for v in volumes), "Unsupported recovery image volume")
            ids = [docker("container", "create", "--pull", "never", "--name", name, "--label", PIN_LABEL + "=" + iid,
                          "--network", "none", "--restart", "no", "--read-only", "--entrypoint", "/bin/true",
                          *(x for v in volumes for x in ("--tmpfs", v)), refs[iid])]
        require(len(ids) == 1, "Missing/ambiguous local recovery pin: " + name)
        row = live(ids[0]); host = row["HostConfig"]
        require(row["Name"] == "/" + name and row["Image"] == iid and row["State"]["Status"] == "created"
                and row["Config"]["Image"] == refs[iid] and row["Config"]["Labels"].get(PIN_LABEL) == iid
                and host["NetworkMode"] == "none"
                and host["ReadonlyRootfs"] and host["RestartPolicy"]["Name"] == "no"
                and all(m["Type"] == "tmpfs" for m in row["Mounts"]), "Invalid local recovery pin: " + name)
    # Config digests include all runtime labels and the complete filesystem
    # diff-ID sequence. Check provenance and strict ancestry, not mutable names.
    verify_candidate(images[old], images[base], {"source_revision": record["old_revision"]}, record["old_wheel"])


def check_saved_pins(t, *, verify_files=False):
    dest = Path(t["dest"]); recovery = dest / "recovery.json"
    manifest = dest / "checksums.json"
    require(not manifest.is_symlink() and sha(manifest) == t.get("backup_checksum"), "Recovery checksum manifest mismatch")
    hashes = json.loads(manifest.read_text())
    require(hashes.get("recovery.json") == sha(recovery), "Recovery metadata checksum mismatch")
    record = json.loads(recovery.read_text())
    require(record["retained_id"] == t["old"], "Recovery metadata/receipt mismatch")
    if verify_files:
        for rel, expected in hashes.items():
            file = dest / rel
            require(file.is_relative_to(dest) and file.resolve(strict=True) == file and file.is_file()
                    and sha(file) == expected, "Recovery file missing or checksum mismatch")
    local_pins(record)


def phase(t, label):
    t["phase"] = label
    save(STATE / ACTIVE, t)
    print(label, flush=True)


def finish(t, result):
    phase(t, result)
    os.replace(STATE / ACTIVE, STATE / ("receipt-" + t["run"] + ".json"))
    fd = os.open(STATE, os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)


def verify_stopped(name, row, drained_dispatcher=False):
    st = row["State"]
    code = st["ExitCode"]
    require(st["Status"] == "exited" and not st["OOMKilled"] and not st.get("Error"),
            f"{name}: unexpected/OOM container stop (exit {code})")
    if code in (0,130,131,143):
        return
    # These exact upstream processes only dispatch/relay when ingress/cron
    # are already down and Bench has confirmed there are no queued/active jobs.
    # The upstream PID-1 commands may ignore TERM, so Docker's documented
    # stop escalation is expected. Never apply this exception to a worker,
    # backend, frontend, cron or a differently configured process.
    commands = {"scheduler":["bench","schedule"],
                "websocket":["node",BENCH + "/apps/frappe/socketio.js"]}
    require(code == 137 and drained_dispatcher and name in commands and row["Config"]["Cmd"] == commands[name]
            and row["Config"]["Entrypoint"] == ["/usr/local/bin/entrypoint.sh"],
            f"{name}: did not stop gracefully (exit {code}); migration is blocked")
    print(f"{name}: idle native dispatcher stopped after Docker grace period; checking queues again",flush=True)


def restart_policy(row):
    p = row["HostConfig"]["RestartPolicy"]
    return p["Name"] + ((":" + str(p["MaximumRetryCount"])) if p["MaximumRetryCount"] else "")


def restore_pre(s, t):
    require(t["phase"] in ("prepared", "fencing", "backup", "verified", "switching"),
            "Migration may have started: automatic rollback/retry is disabled. Use the verified backup on an isolated recovery project.")
    require(all(sha(Path(p)) == h for p,h in t["other_inputs"].items()), "Compose inputs changed during update")
    require(sha(s.ov) in (t["before"], t["after"]), "Override changed outside the updater")
    old = Path(t["before_file"]).read_bytes()
    require(digest(old) == t["before"] and image(t["old_ref"])["Id"] == t["old"], "Original override/image unavailable")
    atomic(s.ov, old, t["mode"])
    # Pre-migration phase never recreates the existing containers. Abort on
    # third-party intervention rather than replacing them or overwriting data.
    for name in t["previous"]:
        r = live(t["previous"][name])
        require(r["Id"] == t["previous"][name] and (name not in APPS or r["Image"] == t["old"]), "Old service unavailable")
        docker("update", "--restart", t["policies"][name] or "no", r["Id"])
    docker("start", t["previous"]["backend"])
    s.bench("set-maintenance-mode", "off")
    for name in t["previous"]:
        if name != "backend":
            docker("start", t["previous"][name])
    finish(t, "restored-before-migration")


def transact(s, versions, state, a, src, dist, plan):
    rows, oldref, old, labels, base, original, live_versions, volume = state
    ver = a["version"]
    require({k:v for k,v in live_versions.items() if k != "otkrytie"} == versions, "Upstream stack differs from tested release")
    wheel = f"otkrytie-{ver}-py3-none-any.whl"
    h = a["files"][wheel]
    installed_bits = (labels.get("org.opencontainers.image.revision"), labels.get(PREFIX+"wheel-sha256"))
    if relation(live_versions["otkrytie"], ver, installed=installed_bits, target=(a["source_revision"], h)) == 0:
        require(labels.get(PREFIX + "wheel-sha256") == h and labels.get("org.opencontainers.image.revision") == a["source_revision"], "Same version but different installed wheel or source")
        print(f"Already current: {ver}. No services, images or data changed.")
        return
    prior_version = live_versions["otkrytie"]
    known = {
        "0.1.0.dev1": DEV1,
        **{v:(r["source"],r["wheel"]) for v,r in HISTORICAL.items()},
    }
    expected = known.get(prior_version)
    for receipt in STATE.glob("receipt-*.json"):
        item=json.loads(receipt.read_text())
        if item["phase"]=="complete" and item["candidate"]==old:
            expected=(item["revision"],item["wheel"])
    require(expected and (labels.get("org.opencontainers.image.revision"),labels.get(PREFIX+"wheel-sha256"))==expected,
            "Cannot establish provenance of installed overlay")
    tag = f"otkrytie-local:app-{base[7:19]}-{h[:12]}"
    before, after = s.retag_override(oldref, tag)
    mode = s.c.get("backup_mode", "independent")  # pre-policy configs never opt in
    destroot = backup_destination(s.c["backup_dir"], mode)
    def capacity():
        if mode == "local":
            local_space(docker, destroot, rows, s.site, STATE)
            verify_candidate(image(old), image(base), {"source_revision": expected[0]}, expected[1])
    capacity()
    print(f"{s.site}: {live_versions['otkrytie']} -> {ver}; {a['tag']} @ {a['source_revision']}\n"
          f"Base unchanged: {base}\nExisting services: {', '.join(sorted(rows))}; backup ({mode}): {destroot}", flush=True)
    if plan:
        return
    if not docker("image", "ls", "-q", "--filter", "reference=" + tag):
        subprocess.run(["bash", src/"scripts/build_app_overlay.sh", base, dist/wheel, h, tag], check=True)
    new = image(tag)
    verify_candidate(new, image(base), a, h)
    image_id = new["Id"]
    retained = "otkrytie-rollback:sha-" + old[7:]
    retain(old, retained)
    runid = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + secrets.token_hex(4)
    dest = destroot / runid
    dest.mkdir(mode=0o700)
    original_override = STATE / ("override-" + runid)
    atomic(original_override, before)
    prev = {s:r["Id"] for s,r in rows.items() if s in (*APPS, "cron")}
    inputs = list(s.files)
    auto_env = s.files[0].parent / ".env"
    if s.env: inputs.append(Path(s.env))
    elif auto_env.exists(): inputs.append(auto_env)
    t = dict(run=runid, wheel=h, revision=a["source_revision"], tag=a["tag"], dest=str(dest), old=old, old_ref=oldref, candidate=image_id,
             before=digest(before), after=digest(after), mode=s.ov.stat().st_mode & 0o777, before_file=str(original_override),
             previous=prev, policies={n:restart_policy(rows[n]) for n in prev},
             other_inputs={str(p):sha(p) for p in inputs if p != s.ov})
    recovery = dict(project=s.project, site=s.site, volume=volume, backup_mode=mode, original=original, original_id=base,
         old_local_tag=oldref, retained=retained, retained_id=old, versions=live_versions, before_services=list(prev),
         compose_inputs=[str(p) for p in inputs], db_image=rows["db"]["Image"], redis_image=rows["redis-queue"]["Image"])
    capacity()  # the build may have consumed free space
    if mode == "local":
        recovery.update(image_storage=PIN_MODE, old_revision=expected[0], old_wheel=expected[1],
                        redis_cache_image=rows["redis-cache"]["Image"])
        local_pins(recovery, create=True)
        image_sha = None
    else:
        image_sha = archive_images(docker, dest, {original:base, retained:old})
    save(dest / "recovery.json", recovery)
    def stop(names, drained_dispatcher=False):
        active = [name for name in names if name in prev]
        if active:
            docker("stop", "-t", "30" if drained_dispatcher else "120", *[prev[n] for n in active])
            for name in active:
                verify_stopped(name, live(prev[name]), drained_dispatcher)

    def drain():
        for _ in range(24):
            try:
                s.bench("ready-for-migration")
                return
            except RuntimeError:
                time.sleep(3)
        raise RuntimeError("Workers did not drain; no jobs were killed or purged")
    # Recheck after potentially long build, before taking anything offline.
    again = s.preflight()
    require(again[1:] == state[1:] and {k:r["Id"] for k,r in again[0].items()} ==
            {k:r["Id"] for k,r in rows.items()} and s.ov.read_bytes() == before,
            "Installation changed during preflight/build")
    capacity()
    if mode == "local":
        local_pins(recovery)
    phase(t, "prepared")
    try:
        phase(t, "fencing")
        # Suppress 'always' restarts on daemon reboot until verification.
        for cid in prev.values():
            docker("update", "--restart", "no", cid)
        s.bench("set-maintenance-mode", "on")
        stop(("frontend","cron"))
        # In Frappe 16 the scheduler skips sites under maintenance. Enforce
        # no active jobs before AND after stopping the native dispatchers.
        drain()
        stop(("scheduler","websocket"), drained_dispatcher=True)
        drain()
        stop(("queue-short","queue-long"))
        s.bench("ready-for-migration")
        # Drain old web requests and any Ofelia docker-exec job before the
        # consistent backup. No ingress, workers, scheduler or cron is running.
        require(not live(prev["backend"]).get("ExecIDs"), "Another command is still running in the backend")
        stop(("backend",))
        docker("start",prev["backend"])
        phase(t, "backup")
        files, _ = archive(docker, prev["backend"], s.site, dest, image_sha, inputs,
                           inputs[-1] if len(inputs) > len(s.files) else None)
        rehearse(docker, prev["backend"], old, rows["db"]["Image"], rows["redis-queue"]["Image"],
                 s.site, dest, files, live_versions)
        if mode == "local":
            t["backup_checksum"] = sha(dest / "checksums.json")
            check_saved_pins(t)  # re-read durable metadata and pins before the migration boundary
        phase(t, "verified")
        stop(("backend",))
        require(sha(s.ov) == t["before"] and all(sha(Path(p)) == v for p,v in t["other_inputs"].items()),
                "Compose changed before commit")
        phase(t, "switching")
        atomic(s.ov, after, t["mode"])
        # From this durable point onward, even a power cut or a failed migration
        # must NEVER enable the old image against possibly changed tables.
        phase(t, "migrating")
        def once(*cmd):
            return s.dc("run", "--rm", "-T", "--no-deps", "--pull", "never", "backend", *cmd)
        once("grep", "-Fx", "otkrytie", "sites/apps.txt")
        once("bench", "--site", s.site, "migrate")
        checked = oneoff_versions(once("bench","--site",s.site,"execute","otkrytie.checks.verify_site"))
        require(checked == dict(versions, otkrytie=ver), "Migrated app/version verification failed")
        phase(t, "validated")
        # Restore the prior app services under maintenance; cron is held until validation.
        appnames = [n for n in APPS if n in prev]
        bring_up = ("up","-d","--no-deps","--no-build","--pull","never","--force-recreate")
        s.dc(*bring_up, "backend")
        require(json.loads(s.bench("execute","otkrytie.checks.verify_site"))["versions"] == checked, "Backend verification failed")
        for name in appnames:
            if name != "backend": s.dc(*bring_up,name)
        restored = s.running()
        require(all(restored[n]["Id"] == rows[n]["Id"] for n in INFRA), "Database or Redis was recreated")
        require(all(restored[n]["Image"] == image_id for n in appnames) and
                any(m.get("Name") == volume and m["Destination"] == BENCH+"/sites" for m in restored["backend"]["Mounts"]),
                "Final images or site volume differ")
        require(json.loads(s.bench("execute","otkrytie.checks.verify_site"))["versions"] == checked, "Backend verification failed")
        if "frontend" in prev:
            # Only probe service-to-service HTTP. No host ports or proxy configuration change.
            s.dc("exec","-T","backend","env/bin/python","-c",FRONTEND_CHECK,s.site,"maintenance")
        s.bench("set-maintenance-mode","off")
        if "frontend" in prev:
            s.dc("exec","-T","backend","env/bin/python","-c",FRONTEND_CHECK,s.site,"live")
        if "cron" in prev:
            docker("update","--restart",t["policies"]["cron"] or "no",prev["cron"])
            docker("start",prev["cron"])
        finish(t, "complete")
        print(f"Updated {s.site}: {ver}. Verified recovery copy: {dest}")
    except BaseException:
        if t["phase"] in ("prepared","fencing","backup","verified","switching"):
            restore_pre(s, t)
        else:
            if t["phase"] != "complete":
                try:
                    online=s.running()
                    if "backend" in online: s.bench("set-maintenance-mode","on")
                    for name in ("frontend","websocket","cron","scheduler","queue-short","queue-long"):
                        if name in online:
                            docker("update","--restart","no",online[name]["Id"])
                            docker("stop","-t","120",online[name]["Id"])
                except Exception:
                    print("Check ingress/maintenance and fence writers manually before recovery.",file=sys.stderr)
            print("Update interrupted after migration boundary. No automatic downgrade/restore. See status; backup:",dest,file=sys.stderr)
        raise


FRONTEND_CHECK = """
from urllib import request,error
import time,json,sys
opener=request.build_opener(request.ProxyHandler({}))
req=request.Request("http://frontend:8080/api/method/ping", headers={"Host":sys.argv[1]})
for i in range(30):
    try:
        with opener.open(req,timeout=2) as r:
            if json.load(r).get("message")=="pong": break  # Frappe 16 permits reads under maintenance
    except error.HTTPError as e:
        if sys.argv[2]=="maintenance" and e.code==503: break
    except (OSError,ValueError):
        pass
    time.sleep(1)
else: raise RuntimeError("Unexpected frontend response")
"""


def main(argv=None):
    global STATE
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", nargs="?", default="apply", choices=("init","set-backup","release","plan","apply","status","recover","accept-recovery","check-local-backup"))
    p.add_argument("--tag")
    p.add_argument("--run", help="Recovery receipt ID for check-local-backup")
    p.add_argument("--ack-run", help="Manually recovered transaction ID")
    p.add_argument("--state-dir", type=Path, default=STATE)
    p.add_argument("--project", default="otkrytie")
    p.add_argument("--site")
    p.add_argument("--compose", action="append", help="Base Compose input; repeat to preserve all inputs except app override")
    p.add_argument("--override", default="/root/otkrytie-app.override.yml")
    p.add_argument("--env-file")
    p.add_argument("--backup-dir")
    p.add_argument("--backup-mode", choices=("independent","local"))
    args = p.parse_args(argv)
    require((args.run is not None) == (args.action == "check-local-backup"), "Use --run only with check-local-backup")
    os.umask(0o077)
    if args.action not in ("init","set-backup"):
        require(args.backup_dir is None and args.backup_mode is None, "Backup options require init or set-backup")
    if args.action!="init":
        require(not any((args.site,args.compose,args.env_file)), "Site/Compose arguments are only for init")
    if args.action=="release":
        with tempfile.TemporaryDirectory(prefix="otkrytie-release-") as tmp:
            a,versions,_,_=select(Path(tmp), args.tag)
            print(json.dumps({"tag":a["tag"],"source":a["source_revision"],"upstream":versions,"files":a["files"]},indent=2))
        return
    STATE = args.state_dir.resolve()
    STATE.mkdir(mode=0o700, exist_ok=True)
    require(not STATE.is_symlink() and STATE.stat().st_uid == os.geteuid() and not STATE.stat().st_mode & 0o077, "Unsafe state directory")
    with (STATE/"lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cfg = STATE/"config.json"
        if args.action == "init":
            require(not cfg.exists(), "Already initialized; configuration not overwritten")
            require(args.site and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*",args.site) and args.site != "all"
                    and re.fullmatch(r"[a-z0-9][a-z0-9_-]*",args.project),"Specify one site and project")
            c=dict(project=args.project,site=args.site,files=[priv(Path(f)) for f in
                   [*(args.compose or ["/root/otkrytie-compose.yml"]),args.override]],
                   env_file=priv(Path(args.env_file)) if args.env_file else None,
                   backup_mode=args.backup_mode or "independent",
                   backup_dir=str(backup_destination(args.backup_dir or "/mnt/otkrytie-backup", args.backup_mode or "independent")))
            require(len(set(c["files"])) == len(c["files"]), "Duplicate Compose input")
            context(); Stack(c).preflight(); save(cfg,c)
            print("Configuration verified. Run otkrytie-update plan or otkrytie-update.")
            return
        c=json.loads(cfg.read_text())
        s=Stack(c)
        if args.action == "check-local-backup":
            require(re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}", args.run), "Invalid recovery run ID")
            path = STATE / ("receipt-" + args.run + ".json")
            t = json.loads((path if path.is_file() else STATE/ACTIVE).read_text())
            require(t["run"] == args.run, "Unknown recovery run ID")
            context(); check_saved_pins(t, verify_files=True)
            print("Verified local backup files and image pins:", args.run)
            return
        if (STATE/ACTIVE).exists():
            t=json.loads((STATE/ACTIVE).read_text())
            print("Interrupted update:", t["run"], t["phase"], "backup:", t["dest"])
            if args.action=="status":
                print("Use recover only before migration; otherwise use the documented isolated recovery and accept-recovery.")
                return
            if args.action=="accept-recovery":
                require(args.ack_run == t["run"], "Explicitly name the transaction after manual verification")
                context(); recovered=s.preflight()
                require(recovered[2] in (t["old"],t["candidate"]), "Restored image not part of this transaction")
                require(set(recovered[0]) == set(t["previous"]) | set(INFRA),
                        "Service set differs from the recorded installation")
                finish(t,"manually-recovered"); return
            require(args.action=="recover", "Existing transaction: use status, then recover; no new update started")
            context(); restore_pre(s,t); return
        if args.action == "set-backup":
            require(args.backup_mode and args.backup_dir, "Specify --backup-mode and --backup-dir explicitly")
            path = backup_destination(args.backup_dir, args.backup_mode)
            context(); s.preflight()
            save(cfg, dict(c, backup_mode=args.backup_mode, backup_dir=str(path)))
            print(f"Configured {args.backup_mode} backups at {path}. Existing backups and receipts are unchanged.")
            return
        require(args.action not in ("recover","accept-recovery"),"No interrupted transaction")
        context()
        state=s.preflight()
        if args.action=="status":
            print(s.site, state[6], "image:",state[2]); return
        with tempfile.TemporaryDirectory(prefix="otkrytie-update-") as tmp:
            a,vs,src,dist=select(Path(tmp),args.tag)
            transact(s,vs,state,a,src,dist,args.action=="plan")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try: main()
    except (ValueError, KeyError, IndexError, OSError, RuntimeError, subprocess.SubprocessError) as err:
        print("STOP:",err,file=sys.stderr)
        sys.exit(1)

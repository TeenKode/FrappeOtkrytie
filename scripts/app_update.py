"""CLI for an already-installed, single-site, local Frappe application overlay."""
from contextlib import ExitStack, contextmanager, nullcontext
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
from datetime import datetime, timezone
import subprocess
import sys
import signal
import tempfile
import time

from app_release_guard import require
from app_update_backup import (FINGERPRINT, archive, archive_images, backup_destination, isolated_restore,
    local_space, rehearse, sha, RECOVERY_RUN, IMAGE_ID, SHA256, private_stat, read_private_json,
    mount_paths, backup_tree, backup_inventory, tree_bytes, sync_directory,
    restore_storage, show_restore_storage, RestoreStorage, ScratchUnavailable)
from app_update_release import DEV1, HISTORICAL, irreversible_boundaries, relation, select
from app_update_locale import SOURCE_CHECK, matching_prior_tree, published_profile
from app_update_health import FRONTEND_CHECK, health, SafeHealthError

STATE = Path("/var/lib/otkrytie-update")
APPS = ("backend", "websocket", "frontend", "queue-short", "queue-long", "scheduler")
TARGET = (*APPS, "configurator")
INFRA = ("db", "redis-cache", "redis-queue")
ID = r"sha256:[0-9a-f]{64}"
PREFIX = "io.teenkode.otkrytie."
BENCH = "/home/frappe/frappe-bench"
ACTIVE = "transaction.json"


class SafeCommandError(RuntimeError):
    """Only closed operation/error classes. Never format argv, stdout or stderr."""


def failure_message(args, output, code):
    operation = "command"
    words = tuple(str(x) for x in args)
    if words[0] == "docker" and len(words) >= 2:
        op = words[1]
        operation = "docker " + (op if op in {"compose","image","inspect","exec","cp","info","start","stop","update","run","ps","volume","network","container","context","rm"} else "command")
        if op == "compose":
            if "--force-recreate" in words or "up" in words:
                operation = "compose up " + (words[-1] if words[-1] in APPS else "service")
            elif "set-maintenance-mode" in words and words[-1] in {"on","off"}:
                operation = "bench maintenance " + words[-1]
            elif "otkrytie.checks.verify_site" in words: operation = "bench verify-site"
            elif FRONTEND_CHECK in words and words[-1] in {"maintenance","live"}:
                operation = "frontend HTTP check (" + words[-1] + ")"
            elif "migrate" in words: operation = "bench migrate"
            elif "ready-for-migration" in words: operation = "bench ready-for-migration"
            elif "--hash" in words: operation = "compose configuration hash"
        elif "new-site" in words: operation = "isolated bench new-site"
        elif "backup" in words: operation = "native backup"
        elif "otkrytie.checks.verify_site" in words: operation = "bench verify-site"
    known = ("No space left on device","Permission denied","Connection refused","Access denied",
             "ModuleNotFoundError","FileNotFoundError","OperationalError","TimeoutError","JSONDecodeError",
             "address already in use","port is already allocated","is not running","name is already in use",
             "read-only file system","Temporary failure in name resolution","Unexpected frontend response")
    hint = next((v for v in known if v.lower() in output.lower()), None)
    # The HTTP diagnostic produces only these bounded labels/ranges.
    if operation.startswith("frontend HTTP check"):
        m = re.search(r"OTK_HTTP=(HTTP_[1-5][0-9]{2}(?:_NOT_PONG)?|TIMEOUT|CONNECTION_REFUSED|DNS|NETWORK|REDIRECT_REJECTED)",output)
        if m: hint = m[1]
    return f"{operation}: exit {code}" + (" (" + hint + ")" if hint else "")


def run(*args, data=None):
    p = subprocess.run([str(x) for x in args], input=data, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, text=True)
    if p.returncode:
        raise SafeCommandError(failure_message(args,p.stdout + p.stderr,p.returncode))
    return p.stdout.strip()


def docker(*args, **kwargs):
    return run("docker", *args, **kwargs)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def json_digest(obj):
    return digest(json.dumps(obj,sort_keys=True,separators=(",",":")).encode())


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
        self.proposed_config_digest = json_digest(new)
        return data, proposed


def oneoff_line(output):
    # The official image's entrypoint writes this banner to stdout before
    # exec'ing Bench. Only accept its known banner and one complete output line.
    lines = output.strip().splitlines()
    if lines and lines[0] == "Linking fresh assets to volume...":
        lines = lines[1:]
    require(len(lines) == 1, "Unexpected output before or after one-off Bench verification")
    return lines[0]


def oneoff_versions(output):
    obj = json.loads(oneoff_line(output))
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
    return not found


PIN_MODE = "docker-pins-v1"
PIN_LABEL = PREFIX + "local-recovery-image"
PIN_SCOPE_LABEL = PREFIX + "retention-scope"


def pin_name(iid):
    require(isinstance(iid, str) and re.fullmatch(ID, iid), "Invalid recovery image ID")
    return "otkrytie-recovery-" + iid[7:]


def local_pins(record, create=False):
    """Stopped, unnetworked references: prevent image prune -a, not container/system prune."""
    require(record.get("image_storage") == PIN_MODE and record.get("backup_mode") == "local",
            "Not a local image-pin recovery copy")
    base, old = record["original_id"], record["retained_id"]
    images = dict.fromkeys((base, old, record["db_image"], record["redis_image"], record["redis_cache_image"]))
    scope = record.get("pin_scope")
    require(scope is None or (isinstance(scope,str) and re.fullmatch(r"[0-9a-f]{16}",scope)), "Invalid recovery pin scope")
    names = {iid: pin_name(iid) + ("-"+scope if scope and iid==old else "") for iid in images}
    created = None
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
            scope_label = ("--label", PIN_SCOPE_LABEL+"="+scope) if scope and iid==old else ()
            ids = [docker("container", "create", "--pull", "never", "--name", name, "--label", PIN_LABEL + "=" + iid,
                          *scope_label, "--network", "none", "--restart", "no", "--read-only", "--entrypoint", "/bin/true",
                          *(x for v in volumes for x in ("--tmpfs", v)), refs[iid])]
            if scope and iid==old:
                created=dict(id=ids[0], image=iid, name=name, ref=refs[iid], scope=scope)
        require(len(ids) == 1, "Missing/ambiguous local recovery pin: " + name)
        row = live(ids[0]); host = row["HostConfig"]
        require(row["Name"] == "/" + name and row["Image"] == iid and row["State"]["Status"] == "created"
                and row["Config"]["Image"] == refs[iid] and row["Config"]["Labels"].get(PIN_LABEL) == iid
                and (not (scope and iid==old) or row["Config"]["Labels"].get(PIN_SCOPE_LABEL)==scope)
                and host["NetworkMode"] == "none"
                and host["ReadonlyRootfs"] and host["RestartPolicy"]["Name"] == "no"
                and all(m["Type"] == "tmpfs" for m in row["Mounts"]), "Invalid local recovery pin: " + name)
    # Config digests include all runtime labels and the complete filesystem
    # diff-ID sequence. Check provenance and strict ancestry, not mutable names.
    verify_candidate(images[old], images[base], {"source_revision": record["old_revision"]}, record["old_wheel"])
    return created


def checked_backup_record(t, *, verify_files=False):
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
    return record


def check_saved_pins(t, *, verify_files=False):
    local_pins(checked_backup_record(t, verify_files=verify_files))


def phase(t, label):
    t["phase"] = label
    save(STATE / ACTIVE, t)
    print(label, flush=True)


def finish(t, result):
    # Make the receipt durable before removing the active (still resumable)
    # journal. Do not mark the in-memory result before both operations succeed.
    done=dict(t,phase=result); receipt=STATE/("receipt-"+t["run"]+".json")
    if result == "complete" and t.get("retention"):
        done["completed_at_ns"] = time.time_ns()
    if receipt.exists():
        old=json.loads(receipt.read_text())
        require(old.get("run")==t["run"] and old.get("phase")==result and old.get("candidate")==t.get("candidate"),
                "Recovery receipt conflicts with active transaction")
        if type(old.get("completed_at_ns")) is int:
            done["completed_at_ns"]=old["completed_at_ns"]
    save(receipt,done)
    (STATE/ACTIVE).unlink()
    fd=os.open(STATE,os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)
    t.update(done); print(result,flush=True)


def native_dispatcher(name, row):
    commands = {"scheduler":["bench","schedule"],
                "websocket":["node",BENCH + "/apps/frappe/socketio.js"]}
    return (name in commands and row["Config"].get("Cmd") == commands[name]
            and row["Config"].get("Entrypoint") == ["/usr/local/bin/entrypoint.sh"])


def stop_grace(active, rows, drained):
    if not drained:
        return "120"
    # Shorten only an ALREADY permitted escalation for the two known idle PID-1
    # dispatchers, never for workers/cron, never while there is an attached exec.
    if active and all(native_dispatcher(n, rows[n]) and not rows[n].get("ExecIDs") for n in active):
        return "5"
    return "30"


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
    require(code == 137 and drained_dispatcher and native_dispatcher(name, row),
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


def volume_identity(name):
    v = json.loads(docker("volume","inspect",name))[0]
    # Do not store or print raw plugin options (they may contain credentials).
    require(v["Name"] == name and v.get("CreatedAt"), "Cannot establish named volume identity")
    return json_digest({k:v.get(k) for k in ("Name","Driver","Scope","Mountpoint","CreatedAt","Options","Labels")})


SITE_ROUTE = """
import hashlib,json,pathlib,sys
site=sys.argv[1]; p=pathlib.Path("sites")
names=sorted(i.parent.name for i in p.glob("*/site_config.json"))
if names!=[site]: raise ValueError("Expected the single recorded site")
# Only a fingerprint of effective routing/keys leaves the container. A normal
# migration may update unrelated settings; never compare maintenance flags.
conf={}
for f in (p/"common_site_config.json",p/site/"site_config.json"):
    if f.is_symlink(): raise ValueError("Unexpected configuration link")
    conf.update(json.loads(f.read_text()))
ids={k:v for k,v in conf.items() if k.startswith(("db_","redis_","read_db_","slave_")) or k in ("encryption_key","backup_encryption_key")}
if not ids.get("db_name"): raise ValueError("Missing site database identity")
print(hashlib.sha256(json.dumps(ids,sort_keys=True,separators=(",",":")).encode()).hexdigest())
"""


def db_volume(row):
    mounts=[m for m in row["Mounts"] if m["Destination"]=="/var/lib/mysql"]
    if len(mounts)!=1 or mounts[0].get("Type")!="volume": return None
    name=mounts[0].get("Name")
    require(isinstance(name,str) and name, "Cannot establish database volume identity")
    return {"name":name,"identity":volume_identity(name)}


def site_identity(site,volume,iid,be=None):
    command = ((("exec",be,"env/bin/python") if be is not None else
                ("run","--rm","--pull","never","--network","none","--read-only","--mount",
                 f"type=volume,source={volume},target={BENCH}/sites,readonly,volume-nocopy",
                 "--entrypoint",BENCH+"/env/bin/python",iid)))
    value=docker(*command,"-IB","-c",SITE_ROUTE,site)
    require(re.fullmatch(r"[0-9a-f]{64}",value),"Cannot read site routing identity")
    return value


def progress(t, operation):
    t["operation"] = operation
    t.pop("last_error",None)
    save(STATE / ACTIVE,t)
    print(operation,flush=True)


def assert_resume_identity(s,t,*,verify_files=True):
    require(t["phase"] == "validated" and "validation" in t,
            "Resume requires a validated transaction with recorded recovery identities; legacy runs require manual verification")
    v = t["validation"]
    require(v["project"] == s.project and v["site"] == s.site and v["config"] == json_digest(s.c)
            and sha(s.ov) == t["after"] and all(sha(Path(p)) == h for p,h in t["other_inputs"].items()),
            "Site or Compose inputs changed; no resume")
    cfg = s.config()
    require(json_digest(cfg) == v["rendered"], "Rendered Compose configuration changed; no resume")
    target = cfg["services"]["backend"]["image"]
    require(all(cfg["services"][n].get("image") == target and cfg["services"][n].get("pull_policy") == "never"
                for n in TARGET) and image(target)["Id"] == t["candidate"], "Candidate image/tag changed; no resume")
    require(volume_identity(v["volume"]) == v["volume_identity"], "Original sites volume changed; no resume")
    rec = checked_backup_record(t,verify_files=verify_files)
    require(rec["project"] == s.project and rec["site"] == s.site and rec["volume"] == v["volume"]
            and set(rec["before_services"]) == set(t["previous"]), "Backup and transaction identities differ")
    if rec.get("image_storage") == PIN_MODE: local_pins(rec)
    verify_candidate(image(t["candidate"]), image(rec["original_id"]), {"source_revision":t["revision"]}, t["wheel"])
    require(v["versions"] == dict(rec["versions"],otkrytie=t["tag"].removeprefix("app-v").replace("-dev.",".dev")),
            "Target version and verified backup do not match")
    # Never start a previously inactive service, reuse a foreign container, or
    # accept a newly created DB using the same image/version as the original.
    seen = {}; active = set(t["previous"])
    require(set(v["infra"]) == set(INFRA) and "backend" in active and active <= set((*APPS,"cron")),
            "Unexpected recorded service set")
    for cid in docker("ps","-aq","--no-trunc","--filter","label=com.docker.compose.project="+s.project).split():
        row = live(cid); lab = row["Config"]["Labels"]; n=lab["com.docker.compose.service"]; st=row["State"]["Status"]
        require(st in ("running","exited","created"), "Unstable project container; no resume")
        if n not in active | set(INFRA):
            require(st != "running" and row["HostConfig"]["RestartPolicy"]["Name"] in ("","no","on-failure","unless-stopped"),
                    "Unrecorded running/restarting service; no resume")
            continue
        require(n not in seen and lab.get("com.docker.compose.oneoff","").lower() != "true", "Ambiguous project service; no resume")
        seen[n]=row
        if n in INFRA:
            require(row["Id"] == v["infra"][n] and st=="running", "Original infrastructure changed: " + n)
        elif n=="cron":
            require(row["Id"] == t["previous"][n], "Cron identity changed; no resume")
        elif row["Image"] == t["candidate"]:
            require(lab.get("com.docker.compose.project.config_files","").split(",")==list(map(str,s.files))
                    and lab.get("com.docker.compose.config-hash")==s.dc("config","--hash",n).split()[-1],
                    "Candidate service configuration changed: " + n)
            if n=="backend":
                require(any(m.get("Type")=="volume" and m.get("Name")==v["volume"] and m.get("Destination")==BENCH+"/sites"
                            for m in row["Mounts"]), "Unexpected backend volume; no resume")
        else:
            require(st!="running" and row["Id"] == t["previous"][n] and row["Image"] == t["old"],
                    "Unrecognized or active previous-image service; no resume")
    require(set(INFRA)<=seen.keys() and ("cron" not in active or "cron" in seen), "Missing original infrastructure/cron")
    dbvol=db_volume(seen["db"])
    require(dbvol and dbvol==v.get("db_volume"), "No matching verified named MariaDB volume; manual recovery required")
    for cid in docker("ps","-q","--no-trunc","--filter","volume="+dbvol["name"]).split():
        if cid!=seen["db"]["Id"]:
            require(not any(m.get("Name")==dbvol["name"] and m.get("RW",True) for m in live(cid)["Mounts"]),
                    "External writable mount of database volume; no resume")
    consumers=set(docker("ps","-q","--no-trunc","--filter","volume="+v["volume"]).split())
    require(consumers<={r["Id"] for r in seen.values()}, "External writer on sites volume; no resume")
    backend=seen.get("backend")
    be=backend["Id"] if backend and backend["State"]["Status"]=="running" else None
    require(site_identity(s.site,v["volume"],t["candidate"],be)==v["site_identity"],"Site configuration changed; no resume")
    return seen


def fence_validated(s,t):
    """Best effort on each *known* active service, even if a different one failed."""
    failures=[]
    def attempt(name,fn):
        try: fn(); return True
        except Exception: failures.append(name); return False
    ids = docker("ps","-aq","--no-trunc","--filter","label=com.docker.compose.project="+s.project).split()
    rows = []
    for cid in ids:
        try:
            row=live(cid); n=row["Config"]["Labels"].get("com.docker.compose.service")
            if row["Config"]["Labels"].get("com.docker.compose.oneoff","").lower()=="true": continue
            if n in t["previous"] and (row["Id"]==t["previous"][n] or (n in APPS and row["Image"]==t["candidate"])):
                rows.append((n,row))
        except Exception: failures.append("inspect")
    safe_backends=set()
    for n,row in rows:
        if n=="backend" and row["Image"]==t["candidate"] and row["State"]["Status"]=="running":
            if attempt("maintenance",lambda:docker("exec",row["Id"],"bench","--site",s.site,"set-maintenance-mode","on")):
                safe_backends.add(row["Id"])
    for n,row in sorted(rows,key=lambda x:0 if x[0] in ("frontend","cron") else 2 if x[0]=="backend" else 1):
        cid=row["Id"]
        if cid in safe_backends: continue
        # Includes stopped recorded containers. An exited restart:always cron
        # can otherwise revive when dockerd restarts even if docker start failed.
        attempt(n,lambda:docker("update","--restart","no",cid))
        if row["State"]["Status"] not in ("exited","created"):
            attempt(n,lambda:docker("stop","-t","120",cid))
    require(not failures, "Some controls could not be fenced; keep ingress/writers closed manually")


def finish_validated(s, t, seen=None):
    v=t["validation"]; prev=t["previous"]; checked=v["versions"]; iid=t["candidate"]
    bring=("up","-d","--no-deps","--no-build","--pull","never","--force-recreate")
    def start(n):
        progress(t,"start "+n)
        row=(seen or {}).get(n)
        if row is not None and row["Image"]==iid:
            if row["State"]["Status"]!="running": docker("start",row["Id"])
        else: s.dc(*bring,n)
    if seen is not None:
        # A power cut can leave the site out of maintenance, with cron still
        # stopped. Re-fence *before* serving anything. No old backend is started.
        fence_validated(s,t)
        seen=assert_resume_identity(s,t,verify_files=False)
    start("backend")
    if seen is not None:
        s.bench("set-maintenance-mode","on")
    progress(t,"verify candidate backend")
    require(json.loads(s.bench("execute","otkrytie.checks.verify_site"))["versions"] == checked, "Backend verification failed")
    remaining = [n for n in APPS if n != "backend" and n in prev]
    if seen is not None:
        # Resume may mix existing and missing containers. Reconcile individually.
        for n in remaining:
            start(n)
    else:
        # Frontend resolves websocket at startup. Keep it behind the internal services.
        internal = [n for n in remaining if n != "frontend"]
        if internal:
            progress(t, "start " + ", ".join(internal))
            s.dc(*bring, *internal)
        if "frontend" in remaining:
            start("frontend")
    restored=s.running()
    require(all(restored[n]["Id"]==v["infra"][n] for n in INFRA), "Database or Redis was recreated")
    require(all(restored[n]["Image"]==iid for n in APPS if n in prev)
            and any(m.get("Name")==v["volume"] and m["Destination"]==BENCH+"/sites" for m in restored["backend"]["Mounts"]),
            "Final images or site volume differ")
    for n in APPS:
        if n in prev and restart_policy(restored[n])!=t["policies"][n]:
            docker("update","--restart",t["policies"][n] or "no",restored[n]["Id"])
    require(json.loads(s.bench("execute","otkrytie.checks.verify_site"))["versions"]==checked,"Backend verification failed")
    if t.get("locale_proof"):
        progress(t,"verify database version and native locale")
        check_locale_site(s, checked["otkrytie"], t["locale_proof"]["tree"], t["catalog_sha"])
    if "frontend" in prev:
        progress(t,"check frontend in maintenance")
        health(s,restored["frontend"],"maintenance",sha,route=v["probe"])
    progress(t,"leave maintenance")
    s.bench("set-maintenance-mode","off")
    if "frontend" in prev:
        progress(t,"check frontend live")
        health(s,restored["frontend"],"live",sha,route=v["probe"])
    if "cron" in prev:
        progress(t,"restore cron")
        docker("update","--restart",t["policies"]["cron"] or "no",prev["cron"])
        docker("start",prev["cron"])
    final=s.running()
    require(set(final)==set(prev)|set(INFRA) and all(restart_policy(final[n])==t["policies"][n] for n in prev)
            and all(final[n]["Id"]==v["infra"][n] for n in INFRA) and all(final[n]["Image"]==iid for n in APPS if n in prev)
            and ("cron" not in prev or final["cron"]["Id"]==prev["cron"]),
            "Final service identities or restart policies differ; not marking complete")
    finish(t,"complete")
    t["_completed_monotonic"]=time.monotonic()  # in memory only, excludes post-success retention
    print(f"Updated {s.site}: {checked['otkrytie']}. Verified recovery copy: {t['dest']}")
    if t.get("retention") and s.c.get("backup_mode")=="local":
        try:
            retention(s, apply=True)
        except Exception as error:
            print("Update complete; retention stopped safely:", type(error).__name__, str(error),
                  "Review with otkrytie-update retention-plan.",file=sys.stderr)


def interrupted(s,t,error):
    t["last_error"]=str(error) if isinstance(error,(SafeCommandError,SafeHealthError)) else "Service/finalization check interrupted"
    try:
        save(STATE/ACTIVE,t)
    except Exception:
        print("Could not persist the last operation; keep the existing journal and check storage.",file=sys.stderr)
    finally:
        # ENOSPC/read-only state after maintenance-off must never prevent
        # independently fencing the real writers and entrance.
        try: fence_validated(s,t)
        except Exception: print("Check ingress/maintenance and fence writers manually before recovery.",file=sys.stderr)
    print("Interrupted after migration boundary. No automatic downgrade/restore. See status; backup:",t["dest"],file=sys.stderr)


@contextmanager
def timed(label, timings=None):
    start = time.monotonic()
    print("Starting:", label, flush=True)
    try:
        yield
    finally:
        elapsed = round(time.monotonic() - start, 2)
        if timings is not None:
            timings[label] = elapsed
        print(f"Elapsed: {label}: {elapsed:.2f}s", flush=True)


# Import-version is not the version recorded by Frappe in its DB. Verify both.
# The localized string is a native dev8 catalog addition, absent from dev5/6/7.
LOCALE_SITE_CHECK = """
import frappe, hashlib, sys
site, version, catalog_sha = sys.argv[1:]
frappe.init(site, sites_path="sites")
try:
    frappe.connect()
    rows = frappe.get_all("Installed Application", filters={"parent":"Installed Applications",
        "parenttype":"Installed Applications","parentfield":"installed_applications","app_name":"otkrytie"},
        pluck="app_version")
    if rows != [version]: raise ValueError("Registered app version differs")
    if catalog_sha != "-":
        from frappe.gettext.translate import get_mo_path
        if hashlib.sha256(get_mo_path("otkrytie","ru").read_bytes()).hexdigest() != catalog_sha:
            raise ValueError("Active catalog differs from the immutable candidate")
    key = "Add Article to Topics"
    if version == "0.1.0.dev8" and (frappe._(key, lang="ru") != "Добавить статью в темы" or
                                    frappe._(key, lang="en") != key):
        raise ValueError("Native locale canary differs")
    print("OK")
finally:
    frappe.destroy()
"""


def check_locale_site(s, version, tree, catalog_sha="-"):
    require(s.dc("exec","-T","backend","env/bin/python","-IB","-c",SOURCE_CHECK) == tree,
            "Installed app files do not match the exact published wheel")
    require(s.dc("exec","-T","backend","env/bin/python","-c",LOCALE_SITE_CHECK,s.site,version,catalog_sha) == "OK",
            "Registered app version or native locale canary differs")


def discard_staged_images(dest, directory, archive):
    # Only an unchanged, single-file export created by this run is disposable.
    # Never recurse, remove an unknown entry or override the original error.
    try:
        path = dest / "retained-images.tar"
        current = private_stat(path)
        if (not os.path.samestat(directory, private_stat(dest, True)) or
                not os.path.samestat(archive, current) or
                (archive.st_size, archive.st_mtime_ns, archive.st_ctime_ns) !=
                (current.st_size, current.st_mtime_ns, current.st_ctime_ns) or
                list(dest.iterdir()) != [path]):
            raise ValueError("Staged image export changed")
        path.unlink()
        dest.rmdir()
    except (OSError, ValueError):
        print("Check incomplete preflight image export:", dest, file=sys.stderr)


def transact(s, versions, state, a, src, dist, plan):
    # The image export survives a RAM-to-disk retry, which closes warm.
    with ExitStack() as pending, ExitStack() as warm:
        return _transact(s, versions, state, a, src, dist, plan, warm, pending)


def _transact(s, versions, state, a, src, dist, plan, warm, pending):
    rows, oldref, old, labels, base, original, live_versions, volume = state
    ver = a["version"]
    require({k:v for k,v in live_versions.items() if k != "otkrytie"} == versions, "Upstream stack differs from tested release")
    wheel = f"otkrytie-{ver}-py3-none-any.whl"
    h = a["files"][wheel]
    installed_bits = (labels.get("org.opencontainers.image.revision"), labels.get(PREFIX+"wheel-sha256"))
    if relation(live_versions["otkrytie"], ver, installed=installed_bits, target=(a["source_revision"], h), approved=a) == 0:
        require(labels.get(PREFIX + "wheel-sha256") == h and labels.get("org.opencontainers.image.revision") == a["source_revision"], "Same version but different installed wheel or source")
        print(f"Already current: {ver}. No services, images or data changed.")
        if plan and "db" in rows:
            show_restore_storage(restore_storage(docker, rows["db"]["Id"]))
        return
    prior_version = live_versions["otkrytie"]
    known = {
        "0.1.0.dev1": DEV1,
        **{v:(r["source"],r["wheel"]) for v,r in HISTORICAL.items()},
    }
    prior_release = a.get("history", {}).get(prior_version, {})
    expected = known.get(prior_version) or (prior_release and (prior_release["source"], prior_release["wheel"]))
    boundaries = irreversible_boundaries(prior_version, a)
    for boundary in boundaries:
        print(f"Critical migration {boundary['release']}: {boundary['reason']}. "
              "Rollback requires restoring the pre-upgrade backup, not downgrading the updated database.", flush=True)
    previous_profile = None
    for receipt in STATE.glob("receipt-*.json"):
        item=json.loads(receipt.read_text())
        if item["phase"]=="complete" and item["candidate"]==old:
            received = (item["revision"],item["wheel"])
            require(not expected or expected == received, "Completed receipt conflicts with published predecessor identity")
            expected=received
            previous_profile = item.get("locale_proof")
    require(expected and (labels.get("org.opencontainers.image.revision"),labels.get(PREFIX+"wheel-sha256"))==expected,
            "Cannot establish provenance of installed overlay")
    tag = f"otkrytie-local:app-{base[7:19]}-{h[:12]}"
    before, after = s.retag_override(oldref, tag)
    mode = s.c.get("backup_mode", "independent")  # pre-policy configs never opt in
    profile = published_profile(ver,(a["source_revision"],h),dist,versions) if mode in ("local","independent") else None
    prior_tree = matching_prior_tree(prior_version,installed_bits,profile,previous_profile) if mode == "local" else None
    compact = prior_tree is not None
    if compact:
        check_locale_site(s, prior_version, prior_tree)
        print("Locale-only route: prepare isolated DB online; restore the fresh backup once; native migrate.", flush=True)
    destroot = backup_destination(s.c["backup_dir"], mode)
    def capacity():
        if mode == "local":
            local_space(docker, destroot, rows, s.site, STATE)
            verify_candidate(image(old), image(base), {"source_revision": expected[0]}, expected[1])
    capacity()
    probe=health(s,rows["frontend"],"live",sha,ca=getattr(s,"health_ca",None)) if "frontend" in rows else None
    if probe:
        print("Verified frontend route before maintenance:",probe["mode"],probe.get("port",""),flush=True)
    print(f"{s.site}: {live_versions['otkrytie']} -> {ver}; {a['tag']} @ {a['source_revision']}\n"
          f"Base unchanged: {base}\nExisting services: {', '.join(sorted(rows))}; backup ({mode}): {destroot}", flush=True)
    if plan:
        if "db" in rows:
            show_restore_storage(restore_storage(docker, rows["db"]["Id"]))
        return
    timings = {}
    built = not docker("image", "ls", "-q", "--filter", "reference=" + tag)
    if built:
        with timed("build app overlay", timings):
            subprocess.run(["bash", src/"scripts/build_app_overlay.sh", base, dist/wheel, h, tag], check=True)
    new = image(tag)
    verify_candidate(new, image(base), a, h)
    image_id = new["Id"]
    catalog_sha = None
    if profile is not None:
        catalog_sha = docker("run","--rm","--pull","never","--network","none","--read-only",
                             "--entrypoint",BENCH+"/env/bin/python",image_id,"-IB","-c",
                             'import hashlib,pathlib;print(hashlib.sha256(pathlib.Path("assets/locale/ru/LC_MESSAGES/otkrytie.mo").read_bytes()).hexdigest())')
        require(re.fullmatch(r"[0-9a-f]{64}", catalog_sha), "Cannot verify candidate compiled catalog")
    retained = "otkrytie-rollback:sha-" + old[7:]
    runid = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + secrets.token_hex(4)
    dest = destroot / runid
    original_override = STATE / ("override-" + runid)
    prev = {s:r["Id"] for s,r in rows.items() if s in (*APPS, "cron")}
    inputs = list(s.files)
    auto_env = s.files[0].parent / ".env"
    if s.env: inputs.append(Path(s.env))
    elif auto_env.exists(): inputs.append(auto_env)
    t = dict(run=runid, compact_locale=compact, catalog_sha=catalog_sha, locale_proof=None, timings=timings, wheel=h, revision=a["source_revision"], tag=a["tag"], dest=str(dest), old=old, old_ref=oldref, candidate=image_id,
             before=digest(before), after=digest(after), mode=s.ov.stat().st_mode & 0o777, before_file=str(original_override),
             previous=prev, policies={n:restart_policy(rows[n]) for n in prev},
             other_inputs={str(p):sha(p) for p in inputs if p != s.ov})
    recovery = dict(project=s.project, site=s.site, volume=volume, backup_mode=mode, original=original, original_id=base,
         old_local_tag=oldref, retained=retained, retained_id=old, versions=live_versions, before_services=list(prev),
         compose_inputs=[str(p) for p in inputs], db_image=rows["db"]["Image"], redis_image=rows["redis-queue"]["Image"])
    capacity()  # the build may have consumed free space
    image_sha = None
    if mode != "local":
        retain(old, retained)
        dest.mkdir(mode=0o700)
        image_sha = archive_images(docker, dest, {original:base, retained:old})
        pending.callback(discard_staged_images, dest, dest.lstat(), (dest/"retained-images.tar").lstat())
    def stop(names, drained_dispatcher=False):
        active = [name for name in names if name in prev]
        if active:
            timeout = stop_grace(active, {n:live(prev[n]) for n in active} if drained_dispatcher else rows,
                                 drained_dispatcher)
            docker("stop", "-t", timeout, *[prev[n] for n in active])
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
    # Warm the same private old-image restore target for every app update,
    # before fencing. It contains no live data; the fresh native backup will
    # still be taken and restored only after workers and ingress are stopped.
    # This must not change the locale-only/profile or dispatcher-stop policy.
    storage = restore_storage(docker, rows["db"]["Id"])
    show_restore_storage(storage)
    def prepare_restore(selected):
        return warm.enter_context(isolated_restore(docker, old, rows["db"]["Image"], rows["redis-queue"]["Image"],
                                                   timings=timings, storage=selected))
    def disk_fallback(reason):
        # Any prior optional RAM context has already cleaned up or was closed
        # successfully. No fallback/retry once the site has been fenced.
        selected = RestoreStorage(0,False,reason)
        show_restore_storage(selected)
        return selected
    with timed("isolated database setup (site online)", timings):
        try:
            prepared = prepare_restore(storage)
        except ScratchUnavailable:
            require(storage.ram_bytes>0, "Unexpected disk restoration setup failure")
            storage = disk_fallback("optional RAM scratch unavailable; using persistent scratch")
            prepared = prepare_restore(storage)
    # Recheck after potentially long build, before taking anything offline.
    def recheck():
        again = s.preflight()
        require(again[1:] == state[1:] and {k:r["Id"] for k,r in again[0].items()} ==
                {k:r["Id"] for k,r in rows.items()} and s.ov.read_bytes() == before,
                "Installation changed during preflight/build")
        capacity()
    recheck()
    if storage.ram_bytes:
        reconsidered = restore_storage(docker, rows["db"]["Id"], minimum=storage.ram_bytes)
        # Conservative: re-evaluate the full RAM budget after warmup. Memory
        # pressure or growth in the live DB chooses disk before maintenance.
        if not reconsidered.ram_bytes or reconsidered.ram_bytes>storage.ram_bytes:
            with timed("isolated disk fallback (site online)",timings):
                warm.close()
                storage = disk_fallback("RAM reserve or source size changed during setup")
                prepared = prepare_restore(storage)
            recheck()
    volume_stamp = volume_identity(volume)
    db_stamp=db_volume(rows["db"])
    route_stamp = site_identity(s.site,volume,old,rows["backend"]["Id"])
    # Publish backup metadata only after the online checks and any fallback.
    if mode == "local":
        alias_created = retain(old, retained)
        scope=retention_scope(s)
        recovery.update(image_storage=PIN_MODE, old_revision=expected[0], old_wheel=expected[1],
                        redis_cache_image=rows["redis-cache"]["Image"], pin_scope=scope)
        owned={}
        if built: owned[tag]=image_id
        if alias_created: owned[retained]=old
        t["retention"]=dict(schema=1,scope=scope,critical=[b["release"] for b in boundaries],
                             owned_tags=owned,owned_pin=local_pins(recovery, create=True))
        local_pins(recovery)
        dest.mkdir(mode=0o700)
    pending.pop_all()  # Once recovery preparation starts, preserve all files.
    atomic(original_override, before)
    save(dest / "recovery.json", recovery)
    phase(t, "prepared")
    try:
        fenced_at = time.monotonic()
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
        timings["fence and drain"] = round(time.monotonic() - fenced_at, 2)
        print(f"Elapsed: fence and drain: {timings['fence and drain']:.2f}s", flush=True)
        phase(t, "backup")
        with timed("complete native backup", timings):
            files, _ = archive(docker, prev["backend"], s.site, dest, image_sha, inputs,
                               inputs[-1] if len(inputs) > len(s.files) else None)
        with timed("restore and compare fresh backup", timings):
            try:
                snapshot = rehearse(docker, prev["backend"], old, rows["db"]["Image"], rows["redis-queue"]["Image"],
                                    s.site, dest, files, live_versions, prepared=prepared, timings=timings)
            finally:
                warm.close()  # attempt cleanup while fenced, even on restore failure
        t["backup_checksum"] = sha(dest / "checksums.json")
        if mode == "local":
            check_saved_pins(t, verify_files=compact)  # compact route also re-reads every archived byte before migrate
            # Capture exact filesystem identity after hashing and isolated restore.
            try:
                t["retention"]["tree"]=backup_tree(dest,destroot,mount_paths())
            except (ValueError,OSError) as error:
                print("Backup kept without automatic-retention identity:",str(error),flush=True)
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
        with timed("native bench migrate", timings):
            once("bench", "--site", s.site, "migrate")
        checked = oneoff_versions(once("bench","--site",s.site,"execute","otkrytie.checks.verify_site"))
        require(checked == dict(versions, otkrytie=ver), "Migrated app/version verification failed")
        if profile is not None:
            with timed("verify installed app files and registered database version", timings):
                # Even an older CLI may resume a validated journal. Never write
                # that marker until this newer route's additional gates passed.
                require(oneoff_line(once("env/bin/python","-IB","-c",SOURCE_CHECK)) == profile["tree"],
                        "Candidate app files differ from the published wheel")
                result = once("env/bin/python","-c",LOCALE_SITE_CHECK,s.site,ver,catalog_sha)
                require(oneoff_line(result) == "OK", "Candidate database version or locale differs")
            if compact:
                with timed("verify migrated roles and files", timings):
                    result = once("env/bin/python","-c",FINGERPRINT,s.site)
                    require(json.loads(oneoff_line(result)) == snapshot,
                            "Migrated record counts, assigned roles or attachment bytes differ")
            # A different code/schema release uses the full recovery path but
            # establishes its own immutable profile for a later locale-only hop.
            t["locale_proof"] = profile
        t["validation"] = dict(project=s.project,site=s.site,config=json_digest(s.c),rendered=s.proposed_config_digest,
                               volume=volume,volume_identity=volume_stamp,db_volume=db_stamp,site_identity=route_stamp,probe=probe,infra={n:rows[n]["Id"] for n in INFRA},versions=checked)
        phase(t, "validated")
        finish_validated(s,t)
        print(f"Elapsed: fence through completion: {t.get('_completed_monotonic',time.monotonic())-fenced_at:.2f}s", flush=True)
    except BaseException as error:
        if t["phase"] in ("prepared","fencing","backup","verified","switching"):
            restore_pre(s,t)
        elif t["phase"] != "complete": interrupted(s,t,error)
        raise






def retention_scope(s):
    return digest(json.dumps([str(STATE),s.project,s.site],separators=(",",":")).encode())[:16]


def completed_rank(receipt, path):
    started=int(datetime.strptime(receipt["run"][:16], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).timestamp()*10**9)
    stamp=receipt.get("completed_at_ns",path.stat().st_mtime_ns)
    require(type(stamp) is int and started<=stamp<=time.time_ns(), "Unreliable completion timestamp")
    return stamp


def retention_identity(t, record, s, identity):
    v=t.get("validation",{})
    require(t.get("phase")=="complete" and isinstance(v,dict) and
            all(v.get(k)==value for k,value in identity.items()) and
            v.get("project")==s.project and v.get("site")==s.site and
            record.get("project")==s.project and record.get("site")==s.site and
            record.get("volume")==v["volume"] and record.get("image_storage")==PIN_MODE
            and record.get("backup_mode")=="local" and record.get("retained_id")==t.get("old")
            and record.get("old_local_tag")==t.get("old_ref")
            and isinstance(v.get("versions"),dict) and isinstance(record.get("versions"),dict)
            and all(isinstance(i,str) and IMAGE_ID.fullmatch(i) for i in (
                t.get("candidate"),t.get("old"),record.get("original_id"),record.get("db_image"),
                record.get("redis_image"),record.get("redis_cache_image"))),
            "Not a verified complete backup of this installation")
    ver=v["versions"].get("otkrytie")
    require(isinstance(ver,str) and t.get("tag")=="app-v"+ver.replace(".dev","-dev.")
            and isinstance(t.get("revision"),str) and re.fullmatch(r"[0-9a-f]{40}",t["revision"])
            and isinstance(t.get("wheel"),str) and SHA256.fullmatch(t["wheel"]),
            "Unknown completed package provenance")
    meta=t.get("retention")
    if meta is None:
        pin=HISTORICAL.get(ver)
        require(pin and (t["revision"],t["wheel"])==(pin["source"],pin["wheel"]),
                "Legacy receipt has unknown migration boundary")
    else:
        require(isinstance(meta,dict) and meta.get("schema")==1 and meta.get("scope")==retention_scope(s)
                and record.get("pin_scope")==meta["scope"] and isinstance(meta.get("critical"),list)
                and all(isinstance(x,str) and re.fullmatch(r"0\.1\.0\.dev[1-9][0-9]*",x) for x in meta["critical"]),
                "Unrecognized retention or migration boundary metadata")
    return meta or {}


def docker_inventory():
    ids=docker("container","ls","-aq","--no-trunc").split()
    require(len(set(ids))==len(ids) and all(re.fullmatch(r"[0-9a-f]{64}",cid) for cid in ids),
            "Incomplete Docker container inventory")
    rows={}
    for cid in ids:
        row=live(cid)
        require(row["Id"]==cid and IMAGE_ID.fullmatch(row["Image"]) and
                isinstance(row.get("Mounts"),list), "Incomplete Docker container inspection")
        rows[cid]=row
    require(set(docker("container","ls","-aq","--no-trunc").split())==set(rows),
            "Docker containers changed during retention inventory")
    return rows


def retained_images(record):
    return {record[k] for k in ("original_id","retained_id","db_image","redis_image","redis_cache_image")}


def retention_marker(root, path, t, receipt_path):
    m=read_private_json(path)
    require(m.get("schema")==1 and m.get("run")==t["run"] and m.get("root")==str(root)
            and m.get("receipt_sha")==sha(receipt_path) and m.get("stage") in ("retiring","quarantined","files-removed")
            and isinstance(m.get("tree"),dict) and isinstance(m.get("record"),dict),
            "Retirement marker is inconsistent")
    return m


def explicit_keep(run, dest):
    return os.path.lexists(STATE/("keep-"+run)) or os.path.lexists(dest/".keep")


def retire_files(root, run, t, path, record, tree, marker=None):
    require(read_private_json(path)==t, "Recovery receipt changed before retirement")
    require(not explicit_keep(run,root/run), "Explicit keep marker appeared; retirement stopped")
    require(not (STATE/ACTIVE).exists(), "Active transaction appeared; retirement stopped")
    require(shutil.rmtree.avoids_symlink_attacks, "Safe directory retirement is unsupported")
    dest=root/run; quarantine=root/(".retention-"+run)
    marker_path=STATE/("retention-"+run+".json")
    if marker is None:
        marker=dict(schema=1,run=run,root=str(root),receipt_sha=sha(path),
                    record=record,tree=tree,stage="retiring")
        require(not os.path.lexists(quarantine) and not os.path.lexists(marker_path), "Unexpected retirement destination")
        save(marker_path,marker)
    else:
        require(marker==retention_marker(root,marker_path,t,path) and marker["tree"]==tree
                and marker["record"]==record, "Retirement marker or backup identity changed")
    if os.path.lexists(dest):
        require(marker["stage"]=="retiring" and not os.path.lexists(quarantine)
                and backup_tree(dest,root,mount_paths())==tree,
                "Backup changed before retirement")
        require(not explicit_keep(run,dest), "Explicit keep marker appeared; retirement stopped")
        dest.rename(quarantine); sync_directory(root)
    if os.path.lexists(quarantine):
        residual=backup_tree(quarantine,root,mount_paths())
        require(residual["identity"]==tree["identity"] and set(residual["dirs"])<=set(tree["dirs"])
                and all(tree["files"].get(name)==value for name,value in residual["files"].items()),
                "Quarantined backup changed; keep it for manual review")
        marker["stage"]="quarantined"; save(marker_path,marker)
        require(not explicit_keep(run,quarantine), "Explicit keep marker appeared; retirement stopped")
        shutil.rmtree(quarantine); sync_directory(root)
    else:
        require(marker["stage"]=="quarantined", "Retirement directory missing without deletion evidence")
    marker["stage"]="files-removed"; save(marker_path,marker)
    return marker


def owned_pin_matches(pin,row,scope):
    iid=pin.get("image")
    name=pin.get("name")
    cfg=row["Config"]; host=row["HostConfig"]
    return (isinstance(iid,str) and IMAGE_ID.fullmatch(iid) and pin.get("scope")==scope
            and name==pin_name(iid)+"-"+scope and pin.get("id")==row["Id"]
            and pin.get("ref")=="otkrytie-rollback:sha-"+iid[7:]
            and row["Name"]=="/"+name and row["Image"]==iid and row["State"]["Status"]=="created"
            and cfg["Image"]==pin["ref"] and cfg["Labels"].get(PIN_LABEL)==iid
            and cfg["Labels"].get(PIN_SCOPE_LABEL)==scope and cfg.get("Entrypoint")==["/bin/true"]
            and host["NetworkMode"]=="none" and host["ReadonlyRootfs"] and host["RestartPolicy"]["Name"]=="no"
            and all(m["Type"]=="tmpfs" for m in row["Mounts"]))


def prune_owned_images(s, receipts, retired, protected, *, apply):
    scope=retention_scope(s)
    old_ids={m["record"]["retained_id"] for m in retired}
    pins,tags={},{}
    for t in receipts:
        if t.get("phase")!="complete": continue
        own=t.get("retention",{})
        if own.get("schema")!=1 or own.get("scope")!=scope: continue
        owned=own.get("owned_tags",{})
        require(isinstance(owned,dict), "Malformed recorded image ownership")
        for tag,iid in owned.items():
            require(isinstance(iid,str) and IMAGE_ID.fullmatch(iid)
                    and (tag=="otkrytie-rollback:sha-"+iid[7:] or
                         re.fullmatch(r"otkrytie-local:app-[0-9a-f]{12}-[0-9a-f]{12}",tag)), "Unexpected owned image alias")
            require(tag not in tags or tags[tag]==iid, "Conflicting image ownership records")
            tags[tag]=iid
        pin=own.get("owned_pin")
        if pin:
            require(isinstance(pin,dict) and re.fullmatch(r"[0-9a-f]{64}",pin.get("id","")), "Malformed recorded pin ownership")
            require(pin["id"] not in pins or pins[pin["id"]]==pin, "Conflicting pin ownership records")
            pins[pin["id"]]=pin
    # Never remove original/base, Redis or MariaDB pins. The same scoped app
    # image may be pinned by several backups or other updater states/projects.
    configured={v["image"] for v in s.config()["services"].values() if v.get("image")}
    for ref in configured:
        iid=image(ref)["Id"]
        require(isinstance(iid,str) and IMAGE_ID.fullmatch(iid),"Incomplete configured image inventory")
        protected.add(iid)
    def kept_now(iid):
        return iid in protected or any(m["record"]["retained_id"]==iid and
            os.path.lexists(STATE/("keep-"+m["run"])) for m in retired)
    for iid in sorted(old_ids):
        if kept_now(iid):
            print("Keep rollback image (protected recovery/current configuration):",iid); continue
        rows=docker_inventory()
        candidates=[(cid,pin) for cid,pin in pins.items() if pin.get("image")==iid and cid in rows
                    and owned_pin_matches(pin,rows[cid],scope)]
        others=[cid for cid,row in rows.items() if row["Image"]==iid and cid not in {x[0] for x in candidates}]
        if others:
            print("Keep rollback image (another container/pin uses it):",iid); continue
        if not candidates and any(row["Image"]==iid for row in rows.values()):
            print("Keep rollback image (pin ownership unknown):",iid); continue
        aliases=[tag for tag,value in tags.items() if value==iid and tag not in configured]
        if not aliases and not candidates:
            print("Keep rollback image (no proven owned orphan reference):",iid); continue
        for cid,pin in candidates:
            print(("Remove" if apply else "Would remove")+" owned stopped recovery pin:",pin["name"])
            if apply:
                fresh=docker_inventory()
                if kept_now(iid) or any(row["Image"]==iid and other not in {x[0] for x in candidates}
                                        for other,row in fresh.items()):
                    print("Keep recovery pin (protected reference appeared):",pin["name"]); continue
                require(owned_pin_matches(pin,live(cid),scope), "Owned pin changed; image cleanup stopped")
                docker("container","rm",cid)  # no force, no volumes
        for tag in sorted(aliases):
            if kept_now(iid):
                print("Keep alias (explicit keep appeared):",tag); continue
            found=tag_ids(tag)
            if not found: continue
            if found!=[iid] or image(tag)["Id"]!=iid:
                print("Keep moved image alias:",tag); continue
            rows=docker_inventory()
            if apply and (kept_now(iid) or any(row["Image"]==iid for row in rows.values())):
                print("Keep alias (protected reference/container appeared):",tag); continue
            print(("Remove" if apply else "Would remove")+" exact owned rollback/overlay alias:",tag)
            if apply:
                require(tag_ids(tag)==[iid] and image(tag)["Id"]==iid, "Image alias changed")
                docker("image","rm","--no-prune",tag)  # no force; never remove by ID or global prune


def retention(s, *, apply=False):
    if s.c.get("backup_mode","independent")!="local":
        print("Retention: independent/legacy backups are not automatically removed."); return
    require(not (STATE/ACTIVE).exists(), "Retention blocked by active transaction")
    root=backup_destination(s.c["backup_dir"],"local")
    current=s.preflight()
    identity=dict(volume=current[7],volume_identity=volume_identity(current[7]),
                  db_volume=db_volume(current[0]["db"]),
                  site_identity=site_identity(s.site,current[7],current[2],current[0]["backend"]["Id"]))
    require(identity["db_volume"] is not None, "Retention requires identifiable DB volume")
    containers=docker_inventory()
    engine=Path(docker("info","--format","{{.DockerRootDir}}")).resolve(strict=True)
    protected_paths=[STATE,engine,*[Path(m["Source"]).resolve(strict=True) for row in containers.values()
                                    for m in row["Mounts"] if m.get("Source")]]
    require(all(not root.is_relative_to(p) and not p.is_relative_to(root) for p in protected_paths),
            "Backup directory overlaps live Docker/state storage")
    mounts=mount_paths()
    receipts, eligible, pending, retired = [],[],[],[]
    protected=set(); known=set(); unknown=False; invalid=False
    for path in sorted(STATE.glob("receipt-*.json")):
        t=read_private_json(path); run=t.get("run")
        require(isinstance(run,str) and RECOVERY_RUN.fullmatch(run) and path.name=="receipt-"+run+".json",
                "Invalid recovery receipt name or identity")
        receipts.append(t)
        dest=root/run; q=root/(".retention-"+run); mark=STATE/("retention-"+run+".json")
        if t.get("dest")!=str(dest):
            print("Keep",run,"(different backup root or legacy receipt)"); unknown=True; continue
        known.update((dest.name,q.name))
        marker=retention_marker(root,mark,t,path) if os.path.lexists(mark) else None
        if os.path.lexists(q) and (marker is None or os.path.lexists(dest)):
            print("Keep",run,"(unexpected quarantine)"); invalid=True; unknown=True; continue
        if marker and marker["stage"]=="files-removed":
            require(not os.path.lexists(dest) and not os.path.lexists(q), "Retired path was reused; no cleanup")
            meta=retention_identity(t,marker["record"],s,identity)
            if explicit_keep(run,dest) or meta.get("critical"):
                protected.update(retained_images(marker["record"])); protected.add(t["candidate"])
                print("Keep remaining images",run,"(explicit/critical hold; backup files already retired)")
            retired.append(marker); print("Retired",run,"(receipt preserved)"); continue
        v=t.get("validation",{})
        # Manual/interrupted, independent/legacy, and other installations
        # never participate in ranking. Their known image references still
        # count; unknown references disable *only* image cleanup.
        target_version=v.get("versions",{}).get("otkrytie") if isinstance(v,dict) else None
        if (t.get("phase")!="complete" or not isinstance(v,dict) or
                v.get("project")!=s.project or v.get("site")!=s.site or
                any(v.get(k)!=value for k,value in identity.items()) or
                (not t.get("retention") and target_version not in HISTORICAL)):
            print("Keep",run,"(interrupted/manual/legacy or different installation)")
            try:
                record,_=backup_inventory(dest,root,t,mounts)
                protected.update(retained_images(record))
                protected.update(i for i in (t.get("old"),t.get("candidate")) if isinstance(i,str) and IMAGE_ID.fullmatch(i))
            except (ValueError,OSError,TypeError,KeyError):
                unknown=True
            continue
        if marker and not os.path.lexists(dest):
            require(marker["stage"]=="quarantined" or os.path.lexists(q), "Incomplete retirement is ambiguous")
            retention_identity(t,marker["record"],s,identity)
            if explicit_keep(run,q) or t.get("retention",{}).get("critical"):
                print("Keep",run,"(explicit/critical quarantine)"); unknown=True; continue
            pending.append((run,t,path,marker["record"],marker["tree"],marker)); continue
        try:
            record,tree=backup_inventory(dest,root,t,mounts)
            meta=retention_identity(t,record,s,identity)
            if meta:
                require(isinstance(meta.get("tree"),dict) and meta["tree"]["identity"]==tree["identity"],
                        "Recorded backup directory identity missing or changed")
            local_pins(record)
            stamp=completed_rank(t,path)
            protected_reason="explicit keep" if explicit_keep(run,dest) else ("critical migration checkpoint" if meta.get("critical") else "")
            eligible.append((stamp,run,t,path,record,tree,marker,protected_reason))
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as error:
            # Protect every unfamiliar or damaged candidate. Do not let it
            # replace a healthy one in the three-set guarantee.
            print("Keep",run,"(unverified/legacy/incompatible copy):",type(error).__name__,str(error))
            invalid=True; unknown=True
    receipt_runs={t["run"] for t in receipts}
    for marker in STATE.glob("retention-*.json"):
        if marker.name.removeprefix("retention-").removesuffix(".json") not in receipt_runs:
            print("Keep",marker.name,"(retirement marker without receipt)"); unknown=True
    for item in root.iterdir():
        if item.name not in known:
            print("Keep",item.name,"(unrecognized/partial entry)"); unknown=True
    stamps=[item[0] for item in eligible]
    require(len(set(stamps))==len(stamps), "Ambiguous completion ordering; no retention")
    eligible.sort(reverse=True)
    require([x[1][:16] for x in eligible] == sorted((x[1][:16] for x in eligible),reverse=True),
            "Completion timestamps conflict with serialized run order; no retention")
    normal_keep={item[1] for item in eligible[:3]}
    targets=[]
    for _,run,t,path,record,tree,marker,reason in eligible:
        if run in normal_keep or reason or invalid:
            protected.update(retained_images(record)); protected.add(t["candidate"])
            logical,allocated=tree_bytes(tree)
            print("Keep",run,"("+ (reason or ("unverified inventory" if invalid else "newest 3 verified")) +f"; {logical:,} apparent B, {allocated:,} allocated B)")
        else:
            targets.append((run,t,path,record,tree,marker))
    if invalid or len(eligible)<3:
        if pending: print("Keep pending quarantines (fewer than three confirmed healthy or uncertain copies)")
    else:
        targets.extend(pending)
    # The three healthy survivors are rehashed before any destructive
    # work, including retrying an already-retired backup's image cleanup.
    # A routine run with no expiration does not reread large SQL/TARs.
    if not invalid and (targets or (retired and not unknown and len(eligible)>=3)):
        try:
            for _,run,t,path,record,tree,marker,reason in eligible[:3]:
                checked_record,checked_tree=backup_inventory(root/run,root,t,mount_paths(),force_hash=True)
                require(checked_record==record and checked_tree==tree, "Retained backup changed")
                local_pins(record)
        except (ValueError,OSError,RuntimeError,KeyError,TypeError) as error:
            print("Retention stopped; could not confirm three healthy copies:",str(error)); return
    if not targets:
        print("Retention: no backup files eligible for removal.")
    free_before=shutil.disk_usage(root).free
    for run,t,path,record,tree,marker in targets:
        if os.path.lexists(root/run):
            try:
                actual,observed=backup_inventory(root/run,root,t,mount_paths(),verify_data=True)
                require(actual==record and observed==tree, "Backup changed before retirement")
            except (ValueError,OSError,RuntimeError,TypeError,KeyError) as error:
                print("Keep",run,"(expired copy changed):",str(error))
                unknown=True; continue
        logical,allocated=tree_bytes(tree)
        print(("Retire" if apply else "Would retire"),run,f"({logical:,} apparent B, {allocated:,} allocated B; receipt kept)")
        if apply:
            retired.append(retire_files(root,run,t,path,record,tree,marker))
        else:
            retired.append(dict(record=record,run=run))
    if apply and targets:
        print("Observed free-space change:",f"{shutil.disk_usage(root).free-free_before:+,} B")
    if unknown or invalid or (pending and len(eligible)<3):
        print("Docker image retention: kept all aliases/pins because protected references are incomplete.")
    elif len(eligible)>=3 and retired:
        image_free=shutil.disk_usage(engine).free
        prune_owned_images(s,receipts,retired,protected,apply=apply)
        if apply:
            print("Observed Docker filesystem free-space change:",f"{shutil.disk_usage(engine).free-image_free:+,} B")
    if not apply:
        try:
            for line in docker("system","df","--format","{{json .}}").splitlines():
                item=json.loads(line)
                if item.get("Type")=="Build Cache":
                    print("Docker build cache (report only):",item.get("Size","unknown"),"reclaimable:",item.get("Reclaimable","unknown"))
        except (ValueError,RuntimeError,OSError):
            print("Docker build cache size unavailable (report only).")
    print("Docker build cache is separate; no image/container/system/builder prune is run.")


def main(argv=None, *, held_lock=None, channel=None):
    global STATE
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("action", nargs="?", default="apply", choices=("init","set-backup","release","plan","apply","status","recover","accept-recovery","resume","check-local-backup","retention-plan"))
    p.add_argument("--tag")
    p.add_argument("--health-ca", type=Path, help="Additional trusted local CA PEM for this frontend probe only")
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
    require(not args.health_ca or args.action in ("init","plan","apply"), "--health-ca is only for init/plan/apply")
    os.umask(0o077)
    if args.action not in ("init","set-backup"):
        require(args.backup_dir is None and args.backup_mode is None, "Backup options require init or set-backup")
    if args.action!="init":
        require(not any((args.site,args.compose,args.env_file)), "Site/Compose arguments are only for init")
    if args.action=="release":
        with tempfile.TemporaryDirectory(prefix="otkrytie-release-") as tmp:
            a,versions,_,_=select(Path(tmp), args.tag, channel=channel) if channel else select(Path(tmp), args.tag)
            print(json.dumps({"tag":a["tag"],"source":a["source_revision"],"upstream":versions,"files":a["files"]},indent=2))
        return
    STATE = args.state_dir.resolve()
    STATE.mkdir(mode=0o700, exist_ok=True)
    require(not STATE.is_symlink() and STATE.stat().st_uid == os.geteuid() and not STATE.stat().st_mode & 0o077, "Unsafe state directory")
    if held_lock is not None:
        require(os.path.samestat(os.fstat(held_lock.fileno()), (STATE/"lock").stat()),
                "Launcher lock does not cover this state directory")
    with (nullcontext(held_lock) if held_lock is not None else (STATE/"lock").open("a")) as lock:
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
            if args.health_ca: c["health_ca"]=priv(args.health_ca)
            require(len(set(c["files"])) == len(c["files"]), "Duplicate Compose input")
            context(); Stack(c).preflight(); save(cfg,c)
            print("Configuration verified. Run otkrytie-update plan or otkrytie-update.")
            return
        c=json.loads(cfg.read_text())
        s=Stack(c)
        ca=args.health_ca or c.get("health_ca")
        s.health_ca=priv(Path(ca)) if ca and args.action in ("apply","plan") else None
        if args.action == "check-local-backup":
            require(re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}", args.run), "Invalid recovery run ID")
            path = STATE / ("receipt-" + args.run + ".json")
            t = json.loads((path if path.is_file() else STATE/ACTIVE).read_text())
            require(t["run"] == args.run, "Unknown recovery run ID")
            marker=STATE/("retention-"+args.run+".json")
            if marker.exists():
                require(path.is_file(), "Retirement marker requires a completed receipt")
                removed=retention_marker(Path(t["dest"]).parent,marker,t,path)
                require(removed.get("stage") not in ("quarantined","files-removed") and Path(t["dest"]).is_dir(),
                        "Recovery copy retired or pending retirement; receipt preserved")
            context(); check_saved_pins(t, verify_files=True)
            print("Verified local backup files and image pins:", args.run)
            return
        if (STATE/ACTIVE).exists():
            t=json.loads((STATE/ACTIVE).read_text())
            print("Interrupted update:", t["run"], t["phase"], "backup:", t["dest"])
            if args.action=="retention-plan":
                print("Retention blocked by active transaction; no backup or image changes.")
                return
            if args.action=="status":
                if t.get("operation"): print("Last operation:",t["operation"])
                if t.get("last_error"): print("Failure:",t["last_error"])
                if t["phase"]=="validated" and t.get("validation"):
                    print("After correcting the cause: otkrytie-update resume --ack-run",t["run"])
                else: print("Use recover only before migration; otherwise use the documented isolated recovery and accept-recovery.")
                return
            if args.action=="resume":
                require(args.ack_run==t["run"],"Explicitly name the validated transaction")
                context()
                seen=assert_resume_identity(s,t)  # validate all recoverable identities before any mutation
                try: finish_validated(s,t,seen)
                except BaseException as error:
                    if t["phase"]!="complete": interrupted(s,t,error)
                    raise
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
        require(args.action not in ("recover","accept-recovery","resume"),"No interrupted transaction")
        context()
        if args.action=="retention-plan":
            retention(s, apply=False); return
        state=s.preflight()
        if args.action=="status":
            print(s.site, state[6], "image:",state[2]); return
        with tempfile.TemporaryDirectory(prefix="otkrytie-update-") as tmp:
            with timed("select and verify published release"):
                a,vs,src,dist=select(Path(tmp),args.tag,channel=channel) if channel else select(Path(tmp),args.tag)
            transact(s,vs,state,a,src,dist,args.action=="plan")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try: main()
    except (ValueError, KeyError, IndexError, OSError, RuntimeError, subprocess.SubprocessError) as err:
        print("STOP:",err,file=sys.stderr)
        sys.exit(1)

"""A private complete copy and an isolated old-image restoration; no live restore."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
from typing import NamedTuple
import re
import secrets
import shutil
import stat
import subprocess
import tarfile
import time

from app_release_guard import require

# No names, contents, login details or school records leave the container.
FINGERPRINT = r"""
import frappe, hashlib, json, pathlib, sys
site = sys.argv[1]
frappe.init(site, sites_path="sites")
frappe.connect()
p = pathlib.Path("sites") / site
h = hashlib.sha256()
for prefix in ("public/files", "private/files"):
    for f in sorted((p/prefix).rglob("*")):
        if f.is_symlink(): raise ValueError("Linked attachments need a separate recovery plan")
        if f.is_file():
            h.update(str(f.relative_to(p)).encode()+b"\0")
            with f.open("rb") as s: h.update(hashlib.file_digest(s,"sha256").digest())
roles = frappe.get_all("Has Role", fields=["parenttype","parent","parentfield","role"], as_list=True)
roles_sha = hashlib.sha256(json.dumps(sorted(json.dumps(r) for r in roles), separators=(",",":")).encode()).hexdigest()
print(json.dumps([h.hexdigest(), [frappe.db.count(t) for t in ("Student","Guardian","User","File")], roles_sha]))
frappe.destroy()
"""


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


REMOTE_FS = {"nfs", "nfs4", "cifs", "smb3", "fuse.sshfs"}
LOCAL_FS = {"ext2", "ext3", "ext4", "xfs", "btrfs", "zfs"}
GIB = 1024**3


def backup_destination(path, mode="independent"):
    require(mode in ("local", "independent"), "Unknown backup mode")
    raw = Path(path)
    directory = raw.resolve(strict=True)
    row = json.loads(subprocess.check_output(["findmnt", "-J", "-T", directory, "-o", "TARGET,FSTYPE"]))["filesystems"][0]
    if mode == "independent":
        require(row["fstype"] in REMOTE_FS and directory.is_dir() and directory.stat().st_uid == os.geteuid()
                and stat.S_IMODE(directory.stat().st_mode) == 0o700,
                "Backup path must be a private (0700) administrator-owned directory on an independent mounted NFS/SMB/SSHFS destination")
    else:
        require(os.geteuid() == 0 and directory == raw and directory.is_dir()
                and row["fstype"] in LOCAL_FS and directory not in (Path("/"), Path("/root"))
                and stat.S_IMODE(directory.stat().st_mode) == 0o700
                and all(p.stat().st_uid == 0 and not p.stat().st_mode & 0o022 for p in (directory, *directory.parents)),
                "Local backup needs an absolute, real root-owned 0700 directory on persistent local storage with trusted parents")
    return directory


def space_budget(dest, engine, data_bytes):
    # Site + entire database directory is a conservative estimate, not an
    # upper bound for a logical dump. Include native backup scratch, isolated
    # MariaDB, restore inputs and attachments; leave headroom on each device.
    require(data_bytes > 0, "Missing source size for local backup")
    needed = {}
    for p, amount in ((dest, 2*data_bytes), (engine, 4*data_bytes)):
        dev = p.stat().st_dev
        needed[dev] = (p, needed.get(dev, (p, GIB))[1] + amount)
    for p,total in needed.values():
        free = shutil.disk_usage(p).free
        require(free >= total, f"Insufficient free space on {p}: need {total:,} bytes incl. reserve, available {free:,}; no migration started")
        print(f"Local backup space: {p}: need {total:,} bytes incl. reserve; available {free:,}", flush=True)



MIB = 1024**2
# This is an optional, temporary restore target only. Durable backup/media
# requirements (including the existing disk reserve) never depend on RAM.
RAM_SCRATCH_MAX = GIB
RAM_DB_OVERHEAD = 512*MIB
RAM_HOST_RESERVE = GIB


class RestoreStorage(NamedTuple):
    ram_bytes: int
    swap_limit: bool
    explanation: str


class PreparedRestore(NamedTuple):
    app: str
    password: str
    site: str
    db: str


def source_db_size(d, cid):
    output = d("exec", "-u", "0", cid, "du", "-sb", "--", "/var/lib/mysql")
    n, sep, path = output.partition("\t")
    require(sep and n.isdecimal() and int(n)>0 and path == "/var/lib/mysql",
            "Cannot measure local source size")
    return int(n)


def scratch_bytes(db_bytes):
    """Twice the current entire datadir plus initialization/growth allowance."""
    require(type(db_bytes) is int and db_bytes > 0, "Unknown source database size")
    return ((2*db_bytes + 128*MIB + MIB-1)//MIB)*MIB


def cgroup_path(contents, version):
    paths = []
    for line in contents.splitlines():
        _, controllers, path = line.split(":", 2)
        if (version == "2" and controllers == "") or (version == "1" and "memory" in controllers.split(",")):
            paths.append(PurePosixPath(path))
    require(len(paths)==1 and paths[0].is_absolute() and ".." not in paths[0].parts,
            "Unknown local memory cgroup")
    return paths[0]


def cgroup_headroom(paths, version, mount):
    """Use every visible ancestor; do not assume a LXC's host RAM is ours."""
    limits = []
    seen = set()
    for path in paths:
        for p in (path, *path.parents):
            directory = mount.joinpath(*p.parts[1:])
            if directory in seen:
                continue
            seen.add(directory)
            limit = directory/("memory.max" if version=="2" else "memory.limit_in_bytes")
            usage = directory/("memory.current" if version=="2" else "memory.usage_in_bytes")
            if version=="2" and directory==mount and not limit.exists():
                # The real v2 hierarchy root has no limit/type control file.
                # A namespaced non-root cgroup must expose its own limits.
                require(not (directory/"cgroup.type").exists() and
                        "memory" in (directory/"cgroup.controllers").read_text().split(),
                        "Unknown root memory cgroup")
                continue
            raw = limit.read_text().strip()
            used = int(usage.read_text().strip())
            require(used>=0, "Unknown memory usage")
            if version=="2" and raw=="max":
                continue
            maximum = int(raw)
            require(maximum>0, "Unknown memory limit")
            if version=="1" and maximum>=2**60:  # kernel's unlimited sentinel
                continue
            limits.append(max(0,maximum-used))
    return min(limits) if limits else None


def host_memory(d, *, proc=Path("/proc"), cgroups=Path("/sys/fs/cgroup"), pid_file=Path("/run/docker.pid")):
    """Only trust a known local Docker daemon with observable RAM accounting."""
    # context() already requires a local Unix socket. Check host identity and
    # the local root daemon as well (a mounted/proxied socket can be misleading).
    fields = ("Name","MemTotal","MemoryLimit","SwapLimit","CgroupVersion","DockerRootDir")
    template = "\n".join("{{json ."+name+"}}" for name in fields)
    values = [json.loads(line) for line in d("info", "--format", template).splitlines()]
    require(len(values)==len(fields), "Unknown Docker memory capabilities")
    name,total,limited,swap,version,root = values
    require(name==os.uname().nodename and type(total) is int and total>0 and limited is True and
            type(swap) is bool and str(version) in ("1","2") and Path(root).is_dir(),
            "Docker host or memory accounting unavailable")
    pid = pid_file.read_text().strip()
    require(pid.isdecimal() and int(pid)>1 and (proc/pid/"comm").read_text().strip()=="dockerd" and
            (proc/pid).stat().st_uid==0, "Local root Docker daemon identity unavailable")
    v = str(version)
    mount = cgroups if v=="2" else cgroups/"memory"
    paths = [cgroup_path((proc/x/"cgroup").read_text(),v) for x in ("self",pid)]
    for identity,path in zip((str(os.getpid()),pid),paths):
        mapped = mount.joinpath(*path.parts[1:])/"cgroup.procs"
        require(identity in mapped.read_text().split(), "Cannot map local process memory cgroup")
    available = re.findall(r"(?m)^MemAvailable:\s+([0-9]+)\s+kB$", (proc/"meminfo").read_text())
    require(len(available)==1, "Unknown available host RAM")
    swap_total = re.findall(r"(?m)^SwapTotal:\s+([0-9]+)\s+kB$", (proc/"meminfo").read_text())
    require(swap or (len(swap_total)==1 and int(swap_total[0])==0),
            "Temporary DB swap cannot be bounded")
    room = min(total,int(available[0])*1024)
    constrained = cgroup_headroom(paths,v,mount)
    if constrained is not None:
        room = min(room,constrained)
    return room,swap


def warm_db_bytes(d, db, cap, *, proc=Path("/proc"), cgroups=Path("/sys/fs/cgroup")):
    """Count only resident anon and shmem of this capped cgroup v2 container."""
    try:
        require(re.fullmatch(r"[a-f0-9]{64}", db), "Unknown temporary DB")
        pid = d("inspect", "--format", "{{.State.Pid}}", db)
        require(pid.isdecimal() and int(pid)>1, "Temporary DB is not running")
        path = cgroup_path((proc/pid/"cgroup").read_text(), "2")
        require(path.name in (db, f"docker-{db}.scope"), "Unexpected temporary DB cgroup")
        directory = cgroups.joinpath(*path.parts[1:])
        require(pid in (directory/"cgroup.procs").read_text().split() and
                int((directory/"memory.max").read_text()) == cap, "Unexpected temporary DB limit")
        # Ordinary file cache may already be included in MemAvailable.
        # shmem includes tmpfs and is also part of file, so never add file.
        rows = (directory/"memory.stat").read_text().splitlines()
        stats = dict(line.split() for line in rows)
        require(len(stats)==len(rows), "Duplicate memory counter")
        anon, shmem = int(stats["anon"]), int(stats["shmem"])
        current = int((directory/"memory.current").read_text())
        require(min(anon,shmem)>=0 and anon+shmem<=current<=cap, "Inconsistent temporary DB usage")
        return anon+shmem
    except (OSError, RuntimeError, ValueError, TypeError, KeyError):
        # Unknown hierarchy (including v1): keep the original full requirement.
        return 0


def restore_storage(d, live_db, *, minimum=0, warm_db=None):
    """Read-only estimate; any unsupported/ambiguous input chooses disk."""
    try:
        size = max(minimum, scratch_bytes(source_db_size(d,live_db)))
        if minimum and size > minimum:
            return RestoreStorage(0,False,f"source grew: need {size//MIB} MiB tmpfs, prepared {minimum//MIB} MiB")
        if size > RAM_SCRATCH_MAX:
            return RestoreStorage(0,False,f"estimated scratch {size//MIB} MiB exceeds the {RAM_SCRATCH_MAX//MIB} MiB limit")
        cap = size + RAM_DB_OVERHEAD
        # A running scratch DB has already reduced the available host RAM.
        # Bound its remaining growth using the smaller sample around the host check.
        warmed = minimum > 0 and warm_db is not None and warm_db != live_db
        used = warm_db_bytes(d,warm_db,cap) if warmed else 0
        available,swap = host_memory(d)
        if used:
            used = min(used, warm_db_bytes(d,warm_db,cap))
        need = cap - used + RAM_HOST_RESERVE
        detail = f"available {available//MIB} MiB, need {(need+MIB-1)//MIB} MiB incl. {RAM_HOST_RESERVE//MIB} MiB reserve"
        if warmed:
            detail += f", temporary DB already accounted for {used//MIB} MiB"
        if available < need:
            return RestoreStorage(0,False,detail)
        return RestoreStorage(size,swap,f"tmpfs {size//MIB} MiB, temporary DB RAM cap {cap//MIB} MiB; {detail}")
    except (OSError, RuntimeError, ValueError, TypeError, KeyError):
        return RestoreStorage(0,False,"RAM accounting or source size unavailable")


def show_restore_storage(storage):
    print("Isolated restore storage:", "RAM" if storage.ram_bytes else "disk",
          "(" + storage.explanation + ")", flush=True)


class ScratchUnavailable(RuntimeError):
    """Only optional RAM preparation failed; a cleaned-up online retry is possible."""

def local_space(d, dest, rows, site, state):
    engine = Path(d("info", "--format", "{{.DockerRootDir}}")).resolve(strict=True)
    protected = [engine, state, *(Path(m["Source"]) for row in rows.values() for m in row["Mounts"] if m.get("Source"))]
    require(all(not dest.is_relative_to(p) and not p.is_relative_to(dest) for p in protected),
            "Local backup must be outside Docker storage, mounts and updater state")
    def size(name, path, *filters):
        output = d("exec", "-u", "0", rows[name]["Id"], "du", "-sb", *filters, "--", path)
        n, sep, label = output.partition("\t")
        require(sep and n.isdecimal() and label == path and int(n)>0, "Cannot measure local source size")
        return int(n)
    # Bench backs up the DB and attachments, not accumulated earlier SQL/TARs.
    # Match exactly this directory; a user attachment named "backups" counts.
    site_path = "sites/" + site
    site_bytes = size("backend", site_path, "--exclude=" + site_path + "/private/backups")
    db_bytes = source_db_size(d, rows["db"]["Id"])
    print(f"Local estimate: site {site_bytes:,} B + MariaDB directory {db_bytes:,} B; "
          "backup = 2 × data, Docker restore scratch = 4 × data, reserve = 1 GiB per device; "
          "no duplicate Docker image TAR.", flush=True)
    space_budget(dest, engine, site_bytes + db_bytes)


def archive_images(d, dest, images):
    path = dest / "retained-images.tar"
    # No database state involved: do this expensive step BEFORE downtime.
    d("image", "save", "-o", path, *images)
    with tarfile.open(path, "r:") as archive:
        manifest = json.load(archive.extractfile("manifest.json"))
        found = {}
        verified_layers = set()
        for row in manifest:
            stream = archive.extractfile(row["Config"])
            image_id = "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()
            for label in row.get("RepoTags", []):
                found[label.removeprefix("docker.io/library/")] = image_id
            for member in row["Layers"]:
                info = archive.getmember(member)
                require(info.isfile() and info.size > 0, "Missing stored image layer")
                if member not in verified_layers and re.fullmatch(r"blobs/sha256/[a-f0-9]{64}",member):
                    require(hashlib.file_digest(archive.extractfile(info),"sha256").hexdigest() == member.split("/")[-1],
                            "Stored OCI layer checksum mismatch")
                    verified_layers.add(member)
        require(all(found.get(tag)==identity for tag,identity in images.items()), "Stored image config/tag mismatch")
    with path.open("rb") as f:
        os.fsync(f.fileno())
    return sha(path)


def copy_inputs(config_files, env_input, destination):
    # An explicit .env can intentionally be empty. It is data nonetheless:
    # preserve it, verify bytes against the source, and exempt *only* its
    # copied path from the generic nonempty check. Never exempt a payload.
    empty = set()
    for i, path in enumerate(config_files):
        copy = destination / f"compose-input-{i}"
        require(path.is_file() and not path.is_symlink(), "Compose input missing or replaced")
        shutil.copyfile(path, copy)
        require(sha(copy) == sha(path), "Copied Compose/environment input differs from source")
        if copy.stat().st_size == 0:
            require(path == env_input and path.stat().st_size == 0, "Empty non-environment Compose input")
            empty.add(copy)
    return empty


def archive(d, be, site, dest, image_sha, config_files, env_input=None):
    payload = dest / "backup"
    payload.mkdir(mode=0o700)
    loc = d("exec", be, "mktemp", "-d", "/tmp/otkrytie-backup.XXXXXXXX")
    require(re.fullmatch(r"/tmp/otkrytie-backup\.[A-Za-z0-9]{8}", loc), "Unexpected temporary backup path")
    try:
        d("exec", be, "bench", "--site", site, "backup", "--with-files", "--ignore-backup-conf", "--backup-path", loc)
        d("cp", f"{be}:{loc}/.", payload)
    finally:
        # Only the validated per-run mktemp directory, never the native backup
        # history, host destination, or site files. Do not resume on cleanup error.
        d("exec", be, "rm", "-rf", "--", loc)
    conf = dest / "config"
    conf.mkdir(mode=0o700)
    for path in (f"sites/{site}/site_config.json", "sites/common_site_config.json"):
        d("cp", f"{be}:/home/frappe/frappe-bench/{path}", conf / Path(path).name)
    empty = copy_inputs(config_files, env_input, conf)
    files = [p for p in dest.rglob("*") if p.is_file()]
    for p in files: os.chmod(p,0o600)
    for p in files:
        require(not p.is_symlink() and (p.stat().st_size > 0 or p in empty),
                "Missing/empty required backup component: " + str(p.relative_to(dest)))
    hashes = {str(p.relative_to(dest)): (image_sha if p.name == "retained-images.tar" else sha(p)) for p in files}
    (dest / "checksums.json").write_text(json.dumps(hashes, indent=2))
    for p in files + [dest / "checksums.json"]:
        with p.open("rb") as f:
            os.fsync(f.fileno())
    storage = "image TAR" if image_sha is not None else "local Docker image pins (not portable)"
    print("Complete SQL, attachments and configuration stored; " + storage, flush=True)
    return payload, hashes


# Bootstrap just the isolated directories for Bench's native restore. Pinned
# Frappe restore calls _new_site(source_sql=...) itself; no blank framework
# schema (subsequently dropped) is needed. No production config or mounts.
SEED_RESTORE_SITE = """
import json, pathlib, secrets, sys
p = pathlib.Path("sites") / sys.argv[1]
p.mkdir(mode=0o700)
(p/"locks").mkdir(mode=0o700)
(p/"logs").mkdir(mode=0o700)
(p/"site_config.json").write_text(json.dumps(dict(db_type="mariadb",
    db_name="_rehearsal", db_password=secrets.token_hex(24))))
"""


@contextmanager
def restore_timed(label, timings=None):
    """Measure the actual restore substeps without printing input paths or keys."""
    start = time.monotonic()
    print("Starting:", label, flush=True)
    try:
        yield
    finally:
        elapsed = round(time.monotonic() - start, 2)
        if timings is not None:
            timings[label] = elapsed
        print(f"Elapsed: {label}: {elapsed:.2f}s", flush=True)


@contextmanager
def isolated_restore(d, old, db_image, redis_image, *, timings=None, storage=None):
    net = "otkrytie-restore-" + secrets.token_hex(12)
    password = secrets.token_hex(24)  # ephemeral isolated MariaDB only
    ids = []
    net_id = None
    storage = storage or RestoreStorage(0,False,"persistent scratch")
    require(0<=storage.ram_bytes<=RAM_SCRATCH_MAX and storage.ram_bytes%MIB==0,
            "Invalid temporary RAM bound")

    def box(alias, image, *args):
        cid = d("run", "-d", "--pull", "never", "--network", net, "--network-alias", alias, image, *args)
        ids.append(cid)
        return cid

    try:
        with restore_timed("isolated restore: start DB/Redis and old app", timings):
            net_id = d("network", "create", "--internal", net)
            db_args = ("--pull","never","--network",net,"--network-alias","db","-e",
                       f"MARIADB_ROOT_PASSWORD={password}","-e","MARIADB_ROOT_HOST=%")
            db_cmd = (db_image,"--character-set-server=utf8mb4","--collation-server=utf8mb4_unicode_ci")
            if storage.ram_bytes:
                # No database flags are relaxed. Mount only the newly created
                # disposable DB's datadir in bounded tmpfs, never a live volume.
                cap = storage.ram_bytes + RAM_DB_OVERHEAD
                ram_args = ("--tmpfs", f"/var/lib/mysql:rw,nosuid,nodev,size={storage.ram_bytes}",
                            "--memory", str(cap))
                if storage.swap_limit:
                    ram_args += ("--memory-swap",str(cap))
                # Split create/start so a failed mount or startup still leaves
                # an exact container ID to clean. No fallback on cleanup error.
                name = net + "-db"
                label = "io.teenkode.otkrytie.restore=" + net
                def owned_ram_container():
                    found = d("container","ls","-a","-q","--no-trunc","--filter","name=^/"+name+"$").split()
                    require(len(found)<=1 and all(re.fullmatch(r"[a-f0-9]{64}",cid) for cid in found),
                            "Cannot establish temporary RAM database identity")
                    if found:
                        row, = json.loads(d("inspect",found[0]))
                        require(row["Id"]==found[0] and row["Name"]=="/"+name and row["Image"]==db_image and
                                row["Config"]["Labels"].get("io.teenkode.otkrytie.restore")==net,
                                "Unexpected temporary RAM database identity")
                        ids.append(found[0])
                    return found
                try:
                    db = d("container","create","--name",name,"--label",label,*db_args,*ram_args,*db_cmd)
                except RuntimeError as error:
                    # Even a failed create may have left a container. Remove
                    # only one with our exact random identity, or fail closed.
                    owned_ram_container()
                    raise ScratchUnavailable("Temporary RAM database creation failed") from error
                require(re.fullmatch(r"[a-f0-9]{64}",db), "Unknown temporary RAM database ID")
                ids.append(db)
                try:
                    d("start",db)
                except RuntimeError as error:
                    raise ScratchUnavailable("Temporary RAM database start failed") from error
            else:
                db = d("run","-d",*db_args,*db_cmd)
                ids.append(db)
            box("redis", redis_image)
            app = box("bench", old, "sleep", "infinity")
            for _ in range(100):
                if subprocess.run(["docker", "exec", db, "healthcheck.sh", "--connect", "--innodb_initialized"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                    break
                time.sleep(1)
            else:
                if storage.ram_bytes:
                    raise ScratchUnavailable("Temporary RAM database did not initialize")
                raise RuntimeError("Isolated MariaDB did not initialize")
            if storage.ram_bytes:
                try:
                    # Check the actual mount and effective cgroup limit, not
                    # just requested Docker flags. A normal DB restore needs
                    # working storage; never proceed with an unknown mount.
                    kind, blocks, units = d("exec",db,"stat","-f","-c","%T %b %S","--","/var/lib/mysql").split()
                    actual_limit = d("exec",db,"sh","-ec",
                        "if test -r /sys/fs/cgroup/memory.max; then cat /sys/fs/cgroup/memory.max; "
                        "else cat /sys/fs/cgroup/memory/memory.limit_in_bytes; fi")
                    require(kind=="tmpfs" and int(blocks)*int(units)==storage.ram_bytes and int(actual_limit)==cap,
                            "Temporary RAM database storage or memory cap differs")
                    if storage.swap_limit:
                        d("exec",db,"sh","-ec",
                            "if test -r /sys/fs/cgroup/memory.swap.max; then "
                            "test \"$(cat /sys/fs/cgroup/memory.swap.max)\" = 0; "
                            "else test \"$(cat /sys/fs/cgroup/memory/memory.memsw.limit_in_bytes)\" = \"$1\"; fi",
                            "sh", str(cap))
                    print("Verified isolated RAM database mount and memory limits", flush=True)
                except (RuntimeError,ValueError) as error:
                    raise ScratchUnavailable("Temporary RAM database limits could not be verified") from error

        def exe(*args):
            return d("exec", app, *args)

        # Use the official configurator's installed-code inventory only in this
        # throwaway bench. Never copy live routing, credentials or volume paths.
        with restore_timed("isolated restore: configure disposable bench", timings):
            exe("sh", "-ec", "ls -1 apps > sites/apps.txt; grep -Fx otkrytie sites/apps.txt")
            for key, value in (("db_host", "db"), ("redis_cache", "redis://redis:6379/0"),
                               ("redis_queue", "redis://redis:6379/1"), ("redis_socketio", "redis://redis:6379/2")):
                exe("bench", "set-config", "-g", key, value)
        # The old-image pinned native restore creates _new_site(source_sql=...)
        # itself. A complete empty bench new-site before that duplicates the
        # whole schema setup, including for a non-locale code/schema release.
        testsite = "restore-check.localhost"
        with restore_timed("isolated restore: seed disposable site directories", timings):
            exe("env/bin/python", "-c", SEED_RESTORE_SITE, testsite)
        print("Isolated old-image restore: temporary DB/Redis ready", flush=True)
        yield PreparedRestore(app, password, testsite, db)
    finally:
        with restore_timed("isolated restore: clean temporary containers/network", timings):
            stuck = []
            for cid in reversed(ids):
                if subprocess.run(["docker", "rm", "-f", "-v", cid], stdout=subprocess.DEVNULL).returncode:
                    stuck.append(cid)
            if net_id is not None:
                try:
                    d("network", "rm", net_id)
                except RuntimeError:
                    stuck.append(net)
            require(not stuck, "Isolated restoration cleanup incomplete (migration blocked): " + ", ".join(stuck))


def rehearse(d, be, old, db_image, redis_image, site, dest, payload, versions, *, prepared=None, timings=None):
    if prepared is None:
        with isolated_restore(d, old, db_image, redis_image, timings=timings) as ready:
            return rehearse(d, be, old, db_image, redis_image, site, dest, payload, versions, prepared=ready,
                            timings=timings)
    app, password, testsite = prepared.app, prepared.password, prepared.site
    def exe(*args):
        return d("exec", app, *args)
    with restore_timed("isolated restore: fingerprint fenced live source", timings):
        pre = json.loads(d("exec", be, "env/bin/python", "-c", FINGERPRINT, site))
    paths = sorted(p.name for p in payload.iterdir())
    def one(pattern):
        matches = [p for p in paths if re.fullmatch(pattern, p)]
        require(len(matches) == 1, "Expected one full native backup for " + pattern)
        return matches[0]
    sql = one(r".+-database(?:-enc)?\.sql\.gz")
    pub = one(r".+(?<!-private)-files(?:-enc)?\.(?:tar|tgz)")
    priv = one(r".+-private-files(?:-enc)?\.(?:tar|tgz)")
    with restore_timed("isolated restore: copy native backup and keys", timings):
        # No live db_host, Redis URL, webhooks or credentials copied into site_config.
        cfg = json.loads((dest / "config/common_site_config.json").read_text())
        cfg.update(json.loads((dest / "config/site_config.json").read_text()))
        safe_keys = {k: cfg[k] for k in ("encryption_key", "backup_encryption_key") if cfg.get(k)}
        exe("mkdir", "-m", "700", "/tmp/rehearsal")
        for name in (sql, pub, priv):
            d("cp", payload / name, f"{app}:/tmp/rehearsal/{name}")
        uid, gid = exe("id","-u"), exe("id","-g")
        require(re.fullmatch(r"[1-9][0-9]*",uid) and re.fullmatch(r"[0-9]+",gid),
                "Expected the unprivileged user of the old app image")
        d("exec", "-u", "root", app, "chown", "-R", uid+":"+gid, "/tmp/rehearsal")
    # Feed sensitive keys only on stdin. Restore can decrypt its private
    # disposable copies; it never writes to the independent backup media.
    script = """import json,sys,os,subprocess,pathlib
site,sql,pub,priv,pw=sys.argv[1:]
p=pathlib.Path("sites",site,"site_config.json")
keys=json.load(sys.stdin)
cfg=json.loads(p.read_text()); cfg.update(keys); p.write_text(json.dumps(cfg))
env=dict(os.environ,FRAPPE_BACKUP_ENCRYPTION_KEY=keys.get("backup_encryption_key",""))
subprocess.run(["bench","--site",site,"restore","/tmp/rehearsal/"+sql,"--db-root-password",pw,
 "--non-interactive","--with-public-files","/tmp/rehearsal/"+pub,"--with-private-files","/tmp/rehearsal/"+priv],check=True,env=env)
# Restore only site keys again if the native restore regenerated site config.
# Never import live database/Redis endpoints; check the effective site keys.
cfg=json.loads(p.read_text()); cfg.update(keys); p.write_text(json.dumps(cfg))
if any(json.loads(p.read_text()).get(k)!=v for k,v in keys.items()): raise RuntimeError("Restored keys differ")
"""
    with restore_timed("isolated restore: native bench restore database and files", timings):
        d("exec", "-i", app, "env/bin/python", "-c", script, testsite, sql, pub, priv, password,
          data=json.dumps(safe_keys))
    print("Isolated native restore complete; checking app versions, record counts and attachment bytes",flush=True)
    with restore_timed("isolated restore: compare restored versions, files, roles and counts", timings):
        actual = json.loads(exe("bench", "--site", testsite, "execute", "otkrytie.checks.verify_site"))
        require(actual["versions"] == versions and json.loads(exe("env/bin/python", "-c", FINGERPRINT, testsite)) == pre,
                "Restored site has different app versions, file content, roles or record counts; not migrating")
    return pre


# Local retention operates only on a private updater-owned backup tree. The
# receipt, manifest and inventory together identify a recovery set; a folder
# name or creation date alone never grants permission to delete it.
RECOVERY_RUN = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}")
SHA256 = re.compile(r"[0-9a-f]{64}")
IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")


def private_stat(path, directory=False):
    st = path.lstat()
    require((stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode))
            and st.st_uid == os.geteuid() and not st.st_mode & 0o022
            and (directory or st.st_nlink == 1), "Untrusted backup or receipt entry: " + path.name)
    return st


def read_private_json(path):
    private_stat(path)
    def pairs(items):
        record = {}
        for key, value in items:
            require(key not in record, "Duplicate key in retained metadata")
            record[key] = value
        return record
    record = json.loads(path.read_bytes(), object_pairs_hook=pairs)
    require(isinstance(record, dict), "Invalid retained metadata")
    return record


def mount_paths():
    # st_dev alone misses same-device bind mounts. Parse the kernel's actual
    # mount inventory before walking any directory that might be removed.
    result = set()
    for row in Path("/proc/self/mountinfo").read_text().splitlines():
        bits = row.split()
        require(len(bits) >= 10 and "-" in bits, "Cannot determine mount boundaries")
        result.add(Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), bits[4])))
    require(Path("/") in result, "Incomplete mount inventory")
    return result


def backup_tree(path, root, mounts):
    require(path.parent == root and path.resolve(strict=True) == path, "Backup path changed or is linked")
    st = private_stat(path, True)
    require(st.st_dev == root.stat().st_dev and not any(p.is_relative_to(path) for p in mounts),
            "Backup contains a mount or filesystem boundary")
    files, dirs = {}, []
    def visit(folder):
        for child in sorted(folder.iterdir()):
            info = child.lstat()
            rel = child.relative_to(path).as_posix()
            require(info.st_dev == st.st_dev, "Backup crosses a filesystem")
            if stat.S_ISDIR(info.st_mode):
                private_stat(child, True); dirs.append(rel); visit(child)
            else:
                private_stat(child)
                files[rel] = [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_blocks*512]
    visit(path)
    return dict(identity=[st.st_dev, st.st_ino], files=files, dirs=sorted(dirs))


def backup_inventory(dest, root, receipt, mounts, *, verify_data=False, force_hash=False):
    tree = backup_tree(dest, root, mounts)
    manifest = dest/"checksums.json"
    require(sha(manifest) == receipt.get("backup_checksum"), "Retention checksum manifest differs from receipt")
    hashes = read_private_json(manifest)
    keep_marker={".keep"} if ".keep" in tree["files"] else set()
    require(set(tree["files"]) == set(hashes) | {"checksums.json"} | keep_marker and set(tree["dirs"]) == {"backup","config"}
            and "recovery.json" in hashes and all(isinstance(h, str) and SHA256.fullmatch(h) for h in hashes.values()),
            "Unexpected backup members")
    require(all(p == "recovery.json" or re.fullmatch(r"(backup|config)/[^/]+",p) for p in hashes),
            "Unexpected backup layout")
    require(hashes["recovery.json"] == sha(dest/"recovery.json"), "Retention recovery metadata differs")
    def one(pattern):
        require(sum(bool(re.fullmatch(pattern, p)) for p in hashes)==1, "Incomplete native recovery file set")
    one(r"backup/.+-database(?:-enc)?\.sql\.gz")
    one(r"backup/.+(?<!-private)-files(?:-enc)?\.(?:tar|tgz)")
    one(r"backup/.+-private-files(?:-enc)?\.(?:tar|tgz)")
    require({"config/site_config.json","config/common_site_config.json"} <= set(hashes), "Missing recovery configuration")
    record=read_private_json(dest/"recovery.json")
    require(isinstance(record.get("compose_inputs"),list)
            and all(f"config/compose-input-{i}" in hashes for i in range(len(record["compose_inputs"]))),
            "Missing saved Compose inputs")
    # Newly completed transactions capture an exact stat inventory after the
    # native restored-copy verification. Unchanged files need not be reread.
    if force_hash or (verify_data and receipt.get("retention",{}).get("tree") != tree):
        require(all(sha(dest/p)==h for p,h in hashes.items()), "Recovery payload checksum differs")
    return record, tree


def tree_bytes(tree):
    return sum(row[2] for row in tree["files"].values()), sum(row[5] for row in tree["files"].values())


def sync_directory(path):
    fd=os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)

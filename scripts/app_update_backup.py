"""A private off-host copy and an isolated old-image restoration; no live restore."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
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
print(json.dumps([h.hexdigest(), [frappe.db.count(t) for t in ("Student","Guardian","User","File")]]))
frappe.destroy()
"""


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def backup_destination(path):
    path = Path(path).resolve(strict=True)
    row = json.loads(subprocess.check_output(["findmnt", "-J", "-T", path, "-o", "TARGET,FSTYPE"]))["filesystems"][0]
    # A missing remote mount must never silently fill the host root disk.
    require(row["fstype"] in {"nfs", "nfs4", "cifs", "smb3", "fuse.sshfs"} and
            path.stat().st_uid == os.geteuid() and path.stat().st_mode & 0o077 == 0,
            "Backup path must be a private (0700) administrator-owned directory on an independent mounted NFS/SMB/SSHFS destination")
    return path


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


def archive(d, be, site, dest, image_sha, config_files):
    payload = dest / "backup"
    payload.mkdir(mode=0o700)
    loc = d("exec", be, "mktemp", "-d", "/tmp/otkrytie-backup.XXXXXXXX")
    require(re.fullmatch(r"/tmp/otkrytie-backup\.[A-Za-z0-9]{8}", loc), "Unexpected temporary backup path")
    d("exec", be, "bench", "--site", site, "backup", "--with-files", "--ignore-backup-conf", "--backup-path", loc)
    d("cp", f"{be}:{loc}/.", payload)
    conf = dest / "config"
    conf.mkdir(mode=0o700)
    for path in (f"sites/{site}/site_config.json", "sites/common_site_config.json"):
        d("cp", f"{be}:/home/frappe/frappe-bench/{path}", conf / Path(path).name)
    for i, path in enumerate(config_files):
        shutil.copyfile(path, conf / f"compose-input-{i}")
    files = [p for p in dest.rglob("*") if p.is_file()]
    for p in files: os.chmod(p,0o600)
    require(all(not p.is_symlink() and p.stat().st_size > 0 for p in files), "Missing or empty backup file")
    hashes = {str(p.relative_to(dest)): (image_sha if p.name == "retained-images.tar" else sha(p)) for p in files}
    (dest / "checksums.json").write_text(json.dumps(hashes, indent=2))
    for p in files + [dest / "checksums.json"]:
        with p.open("rb") as f:
            os.fsync(f.fileno())
    print("Independent SQL, attachments, configuration and image archives stored",flush=True)
    return payload, hashes


def rehearse(d, be, old, db_image, redis_image, site, dest, payload, versions):
    pre = json.loads(d("exec", be, "env/bin/python", "-c", FINGERPRINT, site))
    paths = sorted(p.name for p in payload.iterdir())
    def one(pattern):
        matches = [p for p in paths if re.fullmatch(pattern, p)]
        require(len(matches) == 1, "Expected one full native backup for " + pattern)
        return matches[0]
    sql = one(r".+-database(?:-enc)?\.sql\.gz")
    pub = one(r".+(?<!-private)-files(?:-enc)?\.(?:tar|tgz)")
    priv = one(r".+-private-files(?:-enc)?\.(?:tar|tgz)")
    net = "otkrytie-restore-" + secrets.token_hex(12)
    password = secrets.token_hex(24)  # ephemeral isolated MariaDB only
    ids = []
    net_id = d("network", "create", "--internal", net)
    def box(alias, image, *args):
        cid = d("run", "-d", "--pull", "never", "--network", net, "--network-alias", alias, image, *args)
        ids.append(cid)
        return cid
    try:
        db = d("run", "-d", "--pull", "never", "--network", net, "--network-alias", "db", "-e",
               f"MARIADB_ROOT_PASSWORD={password}", "-e", "MARIADB_ROOT_HOST=%", db_image,
               "--character-set-server=utf8mb4", "--collation-server=utf8mb4_unicode_ci")
        ids.append(db)
        box("redis", redis_image)
        app = box("bench", old, "sleep", "infinity")
        for _ in range(100):
            if subprocess.run(["docker", "exec", db, "healthcheck.sh", "--connect", "--innodb_initialized"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                break
            time.sleep(1)
        else:
            raise RuntimeError("Isolated MariaDB did not initialize")
        def exe(*args):
            return d("exec", app, *args)
        for key, value in (("db_host", "db"), ("redis_cache", "redis://redis:6379/0"),
                           ("redis_queue", "redis://redis:6379/1"), ("redis_socketio", "redis://redis:6379/2")):
            exe("bench", "set-config", "-g", key, value)
        print("Isolated old-image restore: temporary DB/Redis ready",flush=True)
        testsite = "restore-check.localhost"
        exe("bench", "new-site", testsite, "--db-root-password", password, "--admin-password", secrets.token_hex(24),
            "--mariadb-user-host-login-scope=%")
        # No live db_host, Redis URL, webhooks or credentials copied into site_config.
        cfg = json.loads((dest / "config/common_site_config.json").read_text())
        cfg.update(json.loads((dest / "config/site_config.json").read_text()))
        safe_keys = {k: cfg[k] for k in ("encryption_key", "backup_encryption_key") if cfg.get(k)}
        exe("mkdir", "-m", "700", "/tmp/rehearsal")
        for name in (sql, pub, priv):
            d("cp", payload / name, f"{app}:/tmp/rehearsal/{name}")
        d("exec", "-u", "root", app, "chown", "-R", "frappe:frappe", "/tmp/rehearsal")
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
"""
        d("exec", "-i", app, "env/bin/python", "-c", script, testsite, sql, pub, priv, password,
          data=json.dumps(safe_keys))
        print("Isolated native restore complete; checking app versions, record counts and attachment bytes",flush=True)
        actual = json.loads(exe("bench", "--site", testsite, "execute", "otkrytie.checks.verify_site"))
        require(actual["versions"] == versions and json.loads(exe("env/bin/python", "-c", FINGERPRINT, testsite)) == pre,
                "Restored site has different app versions, file content or record counts; not migrating")
    finally:
        for cid in reversed(ids):
            subprocess.run(["docker", "rm", "-f", "-v", cid], check=True, stdout=subprocess.DEVNULL)
        d("network", "rm", net_id)

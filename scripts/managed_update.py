#!/usr/bin/python3 -I
"""Fixed launcher. Only approved helper bytes from the canonical FF-only main run on the host."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import shutil
import ssl
import stat
import subprocess
import sys
import tempfile

URL = "https://github.com/TeenKode/FrappeOtkrytie.git"
APPROVAL = "deploy/app-only/updater-approved.json"
STATE = Path("/var/lib/otkrytie-update")
BIN = Path("/usr/local/sbin/otkrytie-update")
FILES = tuple("scripts/" + name for name in (
    "app_release_guard.py", "app_update.py", "app_update_backup.py", "app_update_health.py",
    "app_update_locale.py", "app_update_release.py", "build_app_overlay.sh",
    "build_app_package.py", "verify_app_overlay.py")) + (
    "deploy/app-only/Containerfile", "deploy/app-only/install-wheel.sh")


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def trusted(path):
    check(path.resolve(strict=True) == path, f"Symlink or non-absolute path: {path}")
    for part in (path, *path.parents):
        st = part.stat()
        sticky_tmp = part == Path("/tmp") and st.st_uid == 0 and st.st_mode & stat.S_ISVTX
        check(st.st_uid in (os.geteuid(), 0) and (not st.st_mode & 0o022 or sticky_tmp),
              f"Untrusted owner/permissions: {part}")


def git(repo, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_NO_REPLACE_OBJECTS="1",
               GIT_ALLOW_PROTOCOL="https", GIT_TERMINAL_PROMPT="0", GIT_TEMPLATE_DIR="")
    return subprocess.check_output(["git", "-C", repo, "-c", "core.hooksPath=/dev/null",
        "-c", "core.fsmonitor=false", "-c", "http.sslVerify=true", "-c", "http.followRedirects=false", *args],
        env=env)


def text(repo, *args):
    return git(repo, *args).decode().strip()


def local_head(repo):
    trusted(repo)
    trusted(repo/".git")
    check(text(repo, "rev-parse", "--show-toplevel") == str(repo), "Expected dedicated CLI checkout")
    check(text(repo, "config", "--local", "--get-all", "remote.origin.url") in (URL, URL[:-4]), "Unexpected CLI origin")
    check(text(repo, "rev-parse", "--abbrev-ref", "HEAD") in ("main", "HEAD"), "Expected main or detached CLI checkout")
    check(not git(repo, "status", "--porcelain=v1", "--untracked-files=all"), "Dirty CLI checkout; no files overwritten")
    return text(repo, "rev-parse", "HEAD")


def atomic(path, data, mode=0o600):
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            os.fchmod(out.fileno(), mode)
            out.write(data); out.flush(); os.fsync(out.fileno())
        os.replace(name, path)
        fd = os.open(path.parent, os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)
    finally:
        Path(name).unlink(missing_ok=True)


def store(path, record):
    atomic(path, (json.dumps(record, indent=2) + "\n").encode())


def fetch(repo, db, prev):
    head = local_head(repo)
    if not db.exists():
        git(db.parent, "init", "--bare", "--quiet", str(db))
    git(db, "fetch", "--quiet", "--no-tags", URL, "refs/heads/main")
    new = text(db, "rev-parse", "--verify", "FETCH_HEAD^{commit}")
    for old in {head, prev} - {None}:
        git(db, "merge-base", "--is-ancestor", old, new)
    return new


@contextmanager
def runtime(db, head):
    check(re.fullmatch(r"[0-9a-f]{40}", head), "Invalid stored channel revision")
    manifest = json.loads(git(db, "show", head+":"+APPROVAL))
    check(set(manifest) == {"schema", "files"} and type(manifest["schema"]) is int and
          manifest["schema"] == 1 and set(manifest["files"]) == set(FILES), "Invalid updater approval")
    # No checkout, git hooks, .pth, symlinks, .pyc or unapproved Python modules on sys.path.
    with tempfile.TemporaryDirectory(prefix="otkrytie-cli-") as tmp:
        root = Path(tmp)
        for name in FILES:
            blob = git(db, "cat-file", "blob", head+":"+name)
            check(sha(blob) == manifest["files"][name], "Unapproved updater file: " + name)
            p = root/name; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(blob)
        sys.path.insert(0, str(root/"scripts"))
        try:
            import app_update as cli
            yield cli
        finally:
            sys.path.pop(0)


def enable(state, repo, ca, dest):
    check(not (state/"transaction.json").exists(), "Existing transaction: use the current status/recovery commands first")
    cfg = state/"config.json"
    trusted(cfg)
    c = json.loads(cfg.read_bytes())
    check(isinstance(c, dict) and c.get("site") and c.get("files"), "Initialize the existing site first")
    trusted(dest.parent)
    check(dest.name == "otkrytie-update", "Expected launcher name otkrytie-update")
    if dest == BIN:
        found = shutil.which(dest.name)
        check(str(dest.parent) in os.get_exec_path() and (found is None or Path(found) == dest),
              "Another command shadows /usr/local/sbin/otkrytie-update or that directory is not on PATH; check type -a")
    cfgpath = state/"managed.json"
    previous = json.loads(cfgpath.read_bytes()) if cfgpath.exists() else {}
    script = Path(__file__).read_bytes()
    if dest.is_symlink():
        check(dest.resolve(strict=True) == repo/"scripts/otkrytie-update", "Unexpected existing CLI symlink")
    elif dest.exists():
        trusted(dest)
        check(dest.is_file() and sha(dest.read_bytes()) in {sha(script), previous.get("launcher_sha")},
              "Refusing to overwrite unrelated command")
    check(not previous or previous["checkout"] == str(repo), "Refusing to switch configured CLI checkout")
    db = state/"cli-channel.git"
    head = fetch(repo, db, previous.get("head"))
    # An installer run from a pinned revision is never asked to execute an unreviewed installer.
    ca = ca or (Path(c["health_ca"]) if c.get("health_ca") else None)
    with runtime(db, head) as cli:
        if ca:
            from app_update_health import ca_blob
            pem = ca_blob(ca)
            ssl.create_default_context().load_verify_locations(cadata=pem.decode("ascii"))
            stable = state/("health-ca-" + sha(pem) + ".pem")
            atomic(stable, pem)
            cli.save(cfg, dict(c, health_ca=str(stable)))
        git(db, "update-ref", "refs/heads/accepted", head)
        store(cfgpath, dict(checkout=str(repo), head=head, launcher_sha=sha(script)))
        atomic(dest, script, 0o755)
    print("Ready. Run otkrytie-update in a maintenance window. No site changes made.")


def follows_channel(args):
    """Legacy plan/apply/release all select online; recovery and --help never fetch."""
    if "-h" in args or "--help" in args:
        return False
    options = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    for name in ("tag","health-ca","run","ack-run","project","site","compose","override","env-file","backup-dir","backup-mode"):
        options.add_argument("--" + name)
    _, rest = options.parse_known_args(args)
    return rest in ([], ["apply"], ["plan"], ["release"])


def main(argv):
    os.umask(0o077)
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--state-dir", type=Path, default=STATE)
    opts, args = parser.parse_known_args(argv)
    state = opts.state_dir
    trusted(state)
    # All native Compose inputs have explicit paths. Do not import/build from the caller's working directory.
    os.chdir(state)
    for k in tuple(os.environ):
        if k.startswith("GIT_"):
            del os.environ[k]
    os.environ.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_ALLOW_PROTOCOL="https",
        GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1", GIT_TEMPLATE_DIR="", GIT_CONFIG_COUNT="3",
        GIT_CONFIG_KEY_0="http.sslVerify", GIT_CONFIG_VALUE_0="true",
        GIT_CONFIG_KEY_1="http.followRedirects", GIT_CONFIG_VALUE_1="false",
        GIT_CONFIG_KEY_2="core.hooksPath", GIT_CONFIG_VALUE_2="/dev/null")

    check(state.stat().st_uid == os.geteuid() and not state.stat().st_mode & 0o077, "Expected private native CLI state")
    with (state/"lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args[:1] == ["enable-auto"]:
            p = argparse.ArgumentParser(description="Enable one-command updates for an initialized site")
            p.add_argument("--checkout", type=Path, default=Path("/opt/otkrytie-update-cli"))
            p.add_argument("--health-ca", type=Path)
            p.add_argument("--launcher", type=Path, default=BIN)
            a = p.parse_args(args[1:])
            return enable(state, a.checkout, a.health_ca, a.launcher)
        cfgpath = state/"managed.json"
        cfg = json.loads(cfgpath.read_bytes())
        db = state/"cli-channel.git"
        # Explicit diagnostic/recovery actions remain available offline with the exact last CLI.
        # No refresh in any active transaction, even when re-running an apply.
        auto = follows_channel(args)
        head = cfg["head"]
        if auto and not (state/"transaction.json").exists():
            head = fetch(Path(cfg["checkout"]), db, head)
        with runtime(db, head) as cli:
            if cfg["head"] != head:
                git(db, "update-ref", "refs/heads/accepted", head)
                store(cfgpath, dict(cfg, head=head))
            cli.main(["--state-dir", str(state), *args], held_lock=lock, channel=head)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try: main(sys.argv[1:])
    except (ValueError, KeyError, IndexError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        print("STOP:", error, file=sys.stderr)
        sys.exit(1)

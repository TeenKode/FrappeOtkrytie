"""Resolve only an explicitly approved, *published* application package."""
import json
from pathlib import Path
import re
import subprocess

from app_release_guard import REPO, approval, read_payloads, require

REPO_URL = f"https://github.com/{REPO}"
PINNED = "37a6868511683ec138ce390953653d381dff3772"
MANIFEST = "deploy/app-only/release-approved.json"
ROOT = Path(__file__).resolve().parents[1]
BUILD_FILES = ("scripts/build_app_overlay.sh", "scripts/build_app_package.py",
               "scripts/verify_app_overlay.py", "deploy/app-only/Containerfile",
               "deploy/app-only/install-wheel.sh")


def command(*args):
    return subprocess.check_output(args, text=True).strip()


def select(work, pin=None):
    src = work / "source"
    src.mkdir()
    def git(*args):
        return command("git", "-C", src, *args)
    git("init", "-q")
    # The default reads the approved app-only channel. A missing, withdrawn or
    # not-yet-published release stops here; GitHub /latest includes full images.
    head = PINNED if pin == "app-v0.1.0-dev.2" else "refs/heads/main"
    git("fetch", "-q", "--no-tags", "--depth=1", REPO_URL + ".git", head)
    a = approval(json.loads(git("show", "FETCH_HEAD:" + MANIFEST)))
    require(pin in (None, a["tag"]), "Requested tag is not the selected approved app-only release")
    if a["version"] == "0.1.0.dev2":
        require(a["source_revision"] == "84c93dd4b2f06a7da1904b062c5138862ce4f0b9" and
                a["files"]["SHA256SUMS"] == "631186e94fbd2ab0fd3234b5e2220602e921fd16ca5c2bd386c44330cf57fcdc",
                "Current dev2 pin differs")
    git("fetch", "-q", "--no-tags", "--depth=1", REPO_URL + ".git", "refs/tags/" + a["tag"])
    require(git("rev-parse", "FETCH_HEAD") == a["source_revision"], "Public tag no longer pins the approved commit")
    # Only materialize the reviewed helpers, not arbitrary additional modules
    # from future releases on the host's Python import path.
    git("sparse-checkout", "set", "--no-cone", *["/" + x for x in
        (*BUILD_FILES, "otkrytie/__init__.py", "deploy/stack.lock.json")])
    git("checkout", "-q", "--detach", a["source_revision"])
    for name in BUILD_FILES:
        require(not (src / name).is_symlink() and (src / name).read_bytes() == (ROOT / name).read_bytes(),
                "New overlay recipe: review and update the CLI before applying this release")
    # build_app_package.version() evaluates this single file on the host.
    expected = '"""School-specific extensions for Frappe Education."""\n\n__version__ = "' + a["version"] + '"\n'
    require((src / "otkrytie/__init__.py").read_text() == expected, "Unsupported app version declaration")
    lock = json.loads((src / "deploy/stack.lock.json").read_text())["apps"]
    versions = {k: v["tag"].removeprefix("v") for k, v in lock.items()}
    require(set(versions) == {"frappe", "erpnext", "education", "hrms"}, "Unexpected upstream app set")
    dist = work / "dist"
    dist.mkdir()
    curl = ("curl", "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https", "--retry", "2",
            "--max-time", "90", "--max-filesize", "1000000")
    release = json.loads(command(*curl, f"https://api.github.com/repos/{REPO}/releases/tags/{a['tag']}"))
    assets = release.get("assets", [])
    require(release.get("tag_name") == a["tag"] and release.get("draft") is False and
            release.get("prerelease") is True and len(assets) == len(a["files"])
            and {x["name"] for x in assets} == set(a["files"]), "Not the exact published app-only preview")
    for asset in assets:
        name = asset["name"]
        require(asset.get("digest") == "sha256:" + a["files"][name] and asset.get("state") == "uploaded",
                "Published asset differs: " + name)
        url = f"{REPO_URL}/releases/download/{a['tag']}/{name}"
        require(asset.get("browser_download_url") == url, "Unexpected download origin")
        subprocess.run([*curl, "-o", dist / name, url], check=True)
    read_payloads(a, dist)
    return a, versions, src, dist


def relation(old, new):
    def parse(v):
        m = re.fullmatch(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)\.dev([1-9]\d*)", v)
        require(m, "Unsupported installed app version: " + v)
        return tuple(map(int, m.groups()))
    lo, hi = parse(old), parse(new)
    if lo == hi:
        return 0
    # The current CI proves an adjacent update only; do not silently jump
    # across releases or assume a new release line is compatible.
    require(hi[:3] == lo[:3] and hi[3] == lo[3] + 1,
            "Downgrade, skipped preview or untested release line; rehearse the transition separately")
    return 1

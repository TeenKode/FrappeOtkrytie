"""Resolve only an explicitly approved, *published* application package."""
import json
from pathlib import Path
import re
import subprocess

from app_release_guard import REPO, approval, compatibility, sequence, read_payloads, require

REPO_URL = f"https://github.com/{REPO}"
# An explicit historical tag uses its immutable activation commit, never a
# mutable main manifest. The same exact source/wheel pair identifies a prior
# manual installation when there is no completed updater receipt.
HISTORICAL = {
    "0.1.0.dev1": {
        "tag": "app-v0.1.0-dev.1", "activation": "caf169c11093a906d1b0e75f786b05626145d1d9",
        "source": "465ec7a97960112ea3d84f97c14aa71040831543",
        "wheel": "b4dc1cfa98c94fc95c54cad8b5295fb06dfae9d2d5f9b27a2df10d18c10c01d5",
        "sums": "a254b31db2946f1d56a1062c4aba1834b4df2a02238e66cbb3caf575afdd1761",
    },
    "0.1.0.dev10": {
        "tag": "app-v0.1.0-dev.10", "activation": "69f63650d998fffb41bd68ab896465efe82b8cba",
        "source": "c6009d65257b85e9f31089e81ee3a8cac1a27ef8",
        "wheel": "31182bf4360bd2f05f8ee92e0b23eb0e96ad01706f60931f21bb8247ae117d85",
        "sums": "69e7583e652e8e030243f82a11364e90d25f50bd9b0f07b8e5cb3ca1b027711e",
    },
    "0.1.0.dev2": {
        "tag": "app-v0.1.0-dev.2", "activation": "37a6868511683ec138ce390953653d381dff3772",
        "source": "84c93dd4b2f06a7da1904b062c5138862ce4f0b9",
        "wheel": "5c49012ebb5a0afc1a2b11c49e9b89941ec7ab5025a6f646f8da35b8486b081b",
        "sums": "631186e94fbd2ab0fd3234b5e2220602e921fd16ca5c2bd386c44330cf57fcdc",
    },
    "0.1.0.dev3": {
        "tag": "app-v0.1.0-dev.3", "activation": "08e465b1473556cf829a4211e90fdf51ea3f3965",
        "source": "3a3221caf5ec2ee700d2ec531ac51c7524c98402",
        "wheel": "b4d7ac6e4e488354a04f85352019873e7fa22de63b46c37e30a5901cbeb74728",
        "sums": "0a6390f44762fa82eda545755fdee8d62ad38c9884543f05084b1c316d8d6660",
    },
    "0.1.0.dev4": {
        "tag": "app-v0.1.0-dev.4", "activation": "1f3b1d840e6b3346aa655dd8ea78ef74377f0929",
        "source": "2109a99826ea5eb22dd787e3509dc8c4b2a733b5",
        "wheel": "573751fbd87bd297a58325c01ba05392da19c17ea3e9367a8280ac019b4e139a",
        "sums": "73d64b83b6e512eaead9d40d6686b4c341ef1f95189e4ea7d07212a214af2adf",
    },
    "0.1.0.dev5": {
        "tag": "app-v0.1.0-dev.5", "activation": "075b9b9a3d6c7b5a54dba64d416ca55413359105",
        "source": "c7981179d56f1eb3f5b3730c12c0384cb96ab254",
        "wheel": "c6a9d5f7921cb2cfb77a5d0d909d578fc076e4e754da92cb2013a8ab16ae20e3",
        "sums": "4dc726c051f9f4dd4d47615a7dbdcfe65a430a0d8aabb18919d5e4cc2ac99618",
    },
    "0.1.0.dev6": {
        "tag": "app-v0.1.0-dev.6", "activation": "2ea408fee24eaa0898cb18ec4586b4628952ab84",
        "source": "ab863d0ce4c2c0e5cbf36ef9173bed1a0a6ca2ac",
        "wheel": "eab2f139f4144cb987cfcb2bac980ed3d223fba0166cc3d552479fc494c3e3c6",
        "sums": "88b4751f971a54f05df65158870024cea18631da4bed1aa8bfd002fd1f30a243",
    },
    "0.1.0.dev7": {
        "tag": "app-v0.1.0-dev.7", "activation": "0cbce52a5b084acb0b57f36895ccc63bfb3925fc",
        "source": "9d009bce31208b969a937208d8e5215c71687940",
        "wheel": "6aed7bf2b249dff976a6de3ee9c43e904caa9e65709da9d543b4d6c70a21fcbd",
        "sums": "d317e0e69acfa7810e3c37d3d1f966cd2d71364473dc00b92c055d79285ee3a2",
    },
    "0.1.0.dev8": {
        "tag": "app-v0.1.0-dev.8", "activation": "bf56c6b15a00d6a9bb0129f2c7e50f2f344d3e81",
        "source": "3cb2490749deefb2d47d517be7568e19b3893a5d",
        "wheel": "0f0039322755e917c408c4bdad2b99540770b5a568964fb69bb756f566f59070",
        "sums": "3a635dcd523bd897f90a27be3944d369d980661e146dfcc2b87a98ce37106470",
    },
    "0.1.0.dev9": {
        "tag": "app-v0.1.0-dev.9", "activation": "aba2ded78a9ba3c376aaed2b86fccfe3deb4095c",
        "source": "c8cf3b1ff28f6910bd11ee7fd55ad8e76bd97c36",
        "wheel": "0be5927318fdaee683d95e10897e34b6980816e58c3cadefb0a9e7e4287f3b01",
        "sums": "914cbcb399b285301d78d3077f740d56b79fa7307d6edcafca48751accc7e024",
    },
}
DEV1 = ("465ec7a97960112ea3d84f97c14aa71040831543",
        "b4dc1cfa98c94fc95c54cad8b5295fb06dfae9d2d5f9b27a2df10d18c10c01d5")
# Frozen compatibility for old targets through dev9. Do not extend this
# legacy table: dev10 and newer use the cumulative compatibility contract.
def identity(version):
    if version == "0.1.0.dev1":
        return DEV1
    pin = HISTORICAL[version]
    return (pin["source"], pin["wheel"])


DIRECT = {
    (old, new): (identity(old), identity(new))
    for old, new in (
        ("0.1.0.dev1", "0.1.0.dev5"),
        ("0.1.0.dev5", "0.1.0.dev8"),
        ("0.1.0.dev6", "0.1.0.dev8"),
        ("0.1.0.dev7", "0.1.0.dev8"),
    )
}
MANIFEST = "deploy/app-only/release-approved.json"
ROOT = Path(__file__).resolve().parents[1]
BUILD_FILES = ("scripts/build_app_overlay.sh", "scripts/build_app_package.py",
               "scripts/verify_app_overlay.py", "deploy/app-only/Containerfile",
               "deploy/app-only/install-wheel.sh")


def command(*args):
    return subprocess.check_output(args, text=True).strip()


def select(work, pin=None, *, channel=None):
    require(channel is None or (isinstance(channel, str) and re.fullmatch(r"[0-9a-f]{40}", channel)),
            "Expected immutable channel revision")
    src = work / "source"
    src.mkdir()
    def git(*args):
        return command("git", "-C", src, *args)
    git("init", "-q")
    # The default reads the approved app-only channel. A missing, withdrawn or
    # not-yet-published release stops here; GitHub /latest includes full images.
    head = next((r["activation"] for r in HISTORICAL.values() if r["tag"] == pin), channel or "refs/heads/main")
    git("fetch", "-q", "--no-tags", "--depth=1", REPO_URL + ".git", head)
    a = approval(json.loads(git("show", "FETCH_HEAD:" + MANIFEST)))
    if a["schema"] == 2:
        require(all(a["history"].get(v) == known for v, known in HISTORICAL.items()
                    if sequence(v) < sequence(a["version"])), "Published history differs from known release pins")
        if pin is not None and pin != a["tag"]:
            # A previously published v11+ can be selected explicitly even after
            # main advances. Never select arbitrary source refs or mutable tags.
            historical = next((r for r in a["history"].values() if r["tag"] == pin), None)
            require(historical, "Requested tag is not a published historical release")
            current = a
            git("fetch", "-q", "--no-tags", "--depth=1", REPO_URL + ".git", historical["activation"])
            a = approval(json.loads(git("show", "FETCH_HEAD:" + MANIFEST)))
            v = a["version"]
            require((a["tag"], a["source_revision"], a["files"][f"otkrytie-{v}-py3-none-any.whl"], a["files"]["SHA256SUMS"]) ==
                    (historical["tag"], historical["source"], historical["wheel"], historical["sums"]),
                    "Historical approval differs from channel history")
            require(a["schema"] == 2 and a["history"] == {k:r for k,r in current["history"].items()
                    if sequence(k) < sequence(v)} and a["compatibility"]["boundaries"] ==
                    [b for b in current["compatibility"]["boundaries"] if sequence(b["release"]) <= sequence(v)],
                    "Historical compatibility differs from channel history")
    require(pin in (None, a["tag"]), "Requested tag is not the selected approved app-only release")
    if h := HISTORICAL.get(a["version"]):
        wheel = f"otkrytie-{a['version']}-py3-none-any.whl"
        require((a["tag"], a["source_revision"], a["files"][wheel], a["files"]["SHA256SUMS"]) ==
                (h["tag"], h["source"], h["wheel"], h["sums"]), "Historical preview pin differs")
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


def relation(old, new, *, installed=None, target=None, approved=None):
    def parse(v):
        m = re.fullmatch(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)\.dev([1-9]\d*)", v)
        require(m, "Unsupported installed app version: " + v)
        return tuple(map(int, m.groups()))
    lo, hi = parse(old), parse(new)
    if lo == hi:
        return 0
    if (old, new) in DIRECT:
        require((installed, target) == DIRECT[(old, new)], "Direct upgrade requires the exact published source and target wheels/revisions")
        return 1
    if hi >= (0, 1, 0, 10):
        require(lo[:3] == hi[:3] == (0, 1, 0) and lo < hi,
                "Downgrade, skipped preview or untested release line")
        if new == "0.1.0.dev10":
            # The immutable published baseline is grandfathered, not a table
            # of individually approved pairs. All earlier native schema
            # migrations are cumulative on the pinned four-app stack.
            require(old in HISTORICAL and (installed, target) == (identity(old), identity(new)),
                    "Direct upgrade requires the exact published source and target wheels/revisions")
        else:
            require(approved and approved.get("schema") == 2,
                    "Downgrade, skipped preview or untested release line; compatibility approval required")
            a = approval(approved)
            row = a["history"].get(old, {})
            if old in HISTORICAL:
                require(row == HISTORICAL[old], "Published predecessor identity differs")
            require(a["version"] == new and installed == (row.get("source"), row.get("wheel"))
                    and row and target == (a["source_revision"], a["files"][f"otkrytie-{new}-py3-none-any.whl"]),
                    "Direct upgrade requires the exact published source and target wheels/revisions")
            floor = compatibility(a["compatibility"], new)
            if sequence(old) < sequence(floor):
                boundary = next(b for b in a["compatibility"]["boundaries"] if sequence(b["minimum_source"]) > sequence(old))
                raise ValueError(f"Direct update blocked at {boundary['release']}: minimum supported source {floor}. "
                                 f"{boundary['reason']}. Rehearse the required bridge separately; no changes made.")
        return 1
    # No inference from a tested pair to another skip or release line.
    require(hi[:3] == lo[:3] and hi[3] == lo[3] + 1,
            "Downgrade, skipped preview or untested release line; rehearse the transition separately")
    return 1


def irreversible_boundaries(old, approved):
    if approved.get("schema") != 2:
        return []
    return [b for b in approved["compatibility"]["boundaries"]
            if b["irreversible"] and sequence(old) < sequence(b["release"]) <= sequence(approved["version"])]

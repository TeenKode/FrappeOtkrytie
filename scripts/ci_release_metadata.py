"""CI-only: prefetch real published release metadata with the read-only Actions token."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from app_release_guard import REPO, approval, require
from app_update_release import HISTORICAL, MANIFEST
from release_route_matrix import check_contract, git, releases

API = f"https://api.github.com/repos/{REPO}/releases/tags/"
TAG = re.compile(r"app-v0\.1\.0-dev\.[1-9][0-9]{0,5}")


def fixtures(version):
    # The oldest compatible representative may use select(); the adjacent
    # image is built from its existing exact wheel fixture. Prefetch the
    # possible oldest source even for a locale-only change (at most one extra
    # authenticated GET, no repeated package downloads or Docker work).
    rows = releases(version)
    floor = check_contract(version)
    latest = next(reversed(rows))
    selected = {}
    if floor != latest:
        row = rows[floor]
        selected[row["tag"]] = row["activation"]
    # The existing historical CLI canary uses only these published targets.
    # Fetch dev10 even when the canary is skipped for an unchanged updater.
    canaries = (2, 3, 4, 5) if version == "0.1.0.dev2" else (10,)
    for number in canaries:
        pin = HISTORICAL[f"0.1.0.dev{number}"]
        selected[pin["tag"]] = pin["activation"]
    return selected


def fetch(tag, token):
    require(isinstance(tag, str) and TAG.fullmatch(tag), "Unexpected CI fixture release tag")
    require(isinstance(token, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,1024}", token),
            "Missing or invalid read-only CI metadata token")
    # Only this canonical HTTPS GET gets authentication. Never follow an HTTP
    # redirect. Keep the header out of process arguments, environment and logs.
    # The rest of CI, including sudo and Docker, receives no token.
    env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN")}
    answer = subprocess.check_output([
        "/usr/bin/curl", "-q", "-fsS", "--proto", "=https", "--retry", "2",
        "--max-time", "90", "--max-filesize", "1000000", "--header", "@-",
        "--write-out", "\n%{http_code}", "--", API + tag,
    ], input=f"Authorization: Bearer {token}\n".encode(), env=env)
    body, status = answer.rsplit(b"\n", 1)
    require(status == b"200" and 0 < len(body) <= 1_000_000, "Unexpected CI release metadata response")
    return body


def validate(tag, body, record):
    """Fail early before expensive CI work, using the same published identities."""
    a = approval(record)
    response = json.loads(body)
    require(a["tag"] == tag and response.get("tag_name") == tag
            and response.get("draft") is False and response.get("prerelease") is True,
            "CI fixture is not the exact published app-only preview")
    assets = response.get("assets", [])
    require(len(assets) == len(a["files"]) and {x["name"] for x in assets} == set(a["files"]),
            "CI fixture asset names differ")
    for asset in assets:
        name = asset["name"]
        require(asset.get("digest") == "sha256:" + a["files"][name] and asset.get("state") == "uploaded"
                and asset.get("browser_download_url") == f"https://github.com/{REPO}/releases/download/{tag}/{name}",
                "CI fixture asset metadata differs: " + name)


def prepare(version, directory, token):
    require(directory.is_absolute(), "CI metadata directory must be absolute")
    directory.mkdir(mode=0o700)
    for tag, activation in fixtures(version).items():
        record = json.loads(git("show", activation + ":" + MANIFEST))
        body = fetch(tag, token)
        validate(tag, body, record)
        path = directory / (tag + ".json")
        # The unmodified selector still validates this response and downloads
        # every asset anonymously, checking the exact wheel, sdist and sums.
        with path.open("xb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(body)
        print("Verified CI fixture release metadata:", tag, flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    require(os.getenv("GITHUB_ACTIONS") == "true" and os.getenv("GITHUB_REPOSITORY") == REPO,
            "CI metadata prefetch is only for this repository's GitHub Actions")
    token = os.environ.pop("GH_TOKEN", "")
    prepare(sys.argv[1], Path(sys.argv[2]), token)

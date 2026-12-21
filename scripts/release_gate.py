"""Fail closed unless a single exact preview has approved public distribution evidence."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]


def tag_for(version):
    match = re.fullmatch(r"([0-9]+\.[0-9]+\.[0-9]+)\.dev([1-9][0-9]*)", version)
    if not match:
        raise ValueError("Not a supported preview version")
    return f"v{match[1]}-dev.{match[2]}"


def validate_approval(record, revision, tag, approved_revision):
    if record.get("status") != "approved" or not isinstance(record.get("approval"), dict):
        raise ValueError("Distribution is blocked; see deploy/distribution.json")
    approval = record["approval"]
    if revision != approved_revision or approval.get("tag") != tag:
        raise ValueError("Preview lacks an exact, externally approved release revision")
    # Asset must be attached to the public source release in this repository.
    url_prefix = f"https://github.com/TeenKode/FrappeOtkrytie/releases/download/{tag}/"
    if not re.fullmatch(re.escape(url_prefix) + r"corresponding-source\.tar\.(gz|zst)", approval.get("source_url", "")):
        raise ValueError("An exact public corresponding-source archive is required")
    if not re.fullmatch(r"[0-9a-f]{64}", approval.get("source_sha256", "")):
        raise ValueError("Missing corresponding-source digest")
    for flag in ("original_code_licensed", "complete_image_notices_reviewed", "durable_source_access_reviewed"):
        if approval.get(flag) is not True:
            raise ValueError(f"Missing affirmative distribution check: {flag}")
    return approval


def verify_download(approval):
    # No credentials here: anonymous recipients must be able to retrieve sources.
    with tempfile.TemporaryFile() as staged, urlopen(approval["source_url"], timeout=60) as src:
        import hashlib
        digest = hashlib.sha256()
        while data := src.read(1024 * 1024):
            digest.update(data)
            staged.write(data)
        if digest.hexdigest() != approval["source_sha256"]:
            raise ValueError("Corresponding-source asset failed digest verification")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--tag", required=True)
    args = p.parse_args()
    from runpy import run_path
    version = run_path(str(ROOT / "otkrytie/__init__.py"))["__version__"]
    if args.tag != tag_for(version) or os.environ["GITHUB_REF"] != f"refs/tags/{args.tag}":
        raise SystemExit("Run against the exact git preview tag matching the app version.")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    subprocess.run(["git", "merge-base", "--is-ancestor", revision, "origin/main"], cwd=ROOT, check=True)
    approval = validate_approval(json.loads((ROOT / "deploy/distribution.json").read_text()),
                                 revision, args.tag, os.environ.get("OTKRYTIE_APPROVED_RELEASE_SHA"))
    if not (ROOT / "LICENSE").is_file() or not (ROOT / "LICENSE").stat().st_size:
        raise SystemExit("No owner-authorized original app license found.")
    verify_download(approval)
    print(f"Publication checks passed for {args.tag} at {revision}.")


if __name__ == "__main__":
    main()

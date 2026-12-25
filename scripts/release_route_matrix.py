"""Release engineering only: derive exact test inputs from the canonical activation ledger."""
import json
from pathlib import Path
import re
import subprocess
import sys

from app_release_guard import approval, require, valid_hex, COMMIT, SHA


MANIFEST = "deploy/app-only/release-approved.json"


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def number(version):
    match = re.fullmatch(r"0\.1\.0\.dev([1-9][0-9]{0,5})", version)
    require(match, "Unsupported route-matrix release line")
    return int(match[1])


def releases(candidate, rev="HEAD"):
    """No latest API, ranges, editable CSV, version-number inference or floating branches."""
    end = number(candidate)
    found = {}
    for commit in git("log", "--first-parent", "--format=%H", rev, "--", MANIFEST).splitlines():
        require(valid_hex(COMMIT, commit), "Invalid activation commit")
        record = approval(json.loads(git("show", commit + ":" + MANIFEST)))
        version = record["version"]
        if number(version) >= end:
            continue
        require(version not in found, "Duplicate historical approval: " + version)
        wheel = f"otkrytie-{version}-py3-none-any.whl"
        found[version] = dict(previous_version=version, tag=record["tag"], activation=commit,
                              source_revision=record["source_revision"], wheel=wheel, wheel_sha256=record["files"][wheel],
                              source_archive=f"otkrytie-{version}.tar.gz",
                              source_archive_sha256=record["files"][f"otkrytie-{version}.tar.gz"],
                              checksum_manifest_sha256=record["files"]["SHA256SUMS"])
    require(len(found) == end - 1, "Missing published predecessor in first-parent history")
    return {f"0.1.0.dev{n}": found[f"0.1.0.dev{n}"] for n in range(1, end)}


def ledger(target, rev="HEAD"):
    return {v: [p["source_revision"], p["wheel_sha256"]] for v, p in releases(target, rev).items()}


def check_manifest(record):
    a = approval(record)
    if a["schema"] == 2:
        require(a["direct_from"] == ledger(a["version"], a["source_revision"]) ==
                ledger(a["version"], a["audited_head"]),
                "Activation ledger differs from predecessor matrix tested on the source tree")


def verify_results(version, proof, wheel, head=None):
    expected = ledger(version)
    target = head or git("rev-parse", "HEAD")
    require(valid_hex(COMMIT, target) and valid_hex(SHA, wheel), "Invalid acceptance target")
    received = {}
    for line in proof.read_text().splitlines():
        row = line.split()
        require(len(row) == 6, "Invalid completed route receipt")
        old, src, digest, new, dst, target_digest = row
        require(old not in received and new == version and (dst, target_digest) == (target, wheel),
                "Duplicate route or target differs from tested artifact")
        received[old] = [src, digest]
    require(received == expected, "Incomplete direct-upgrade and restore matrix")


def main(args):
    mode, *params = args
    if mode == "verify" and len(params) == 3:
        verify_results(params[0], Path(params[1]), params[2])
    elif mode == "check" and len(params) == 1:
        check_manifest(json.loads(Path(params[0]).read_bytes()))
    elif mode == "ledger" and len(params) == 1:
        print(json.dumps(ledger(params[0]), separators=(",", ":")))
    elif mode == "sources" and len(params) == 1:
        print("\n".join(releases(params[0])))
    elif mode == "previous" and len(params) == 1:
        inputs = releases(params[0])
        print(json.dumps(inputs[next(reversed(inputs))]))
    elif mode == "source" and len(params) == 2:
        print(json.dumps(releases(params[0])[params[1]]))
    else:
        raise ValueError("Unknown route-matrix command")


if __name__ == "__main__":
    main(sys.argv[1:])

"""Fail closed for one exact app-only release; no network or registry actions here."""
import argparse
import hashlib
import json
from pathlib import Path
import re
from zipfile import ZipFile

REPO = "TeenKode/FrappeOtkrytie"
ARTIFACT = "tested-otkrytie-app-only"
WORKFLOW = ".github/workflows/foundation.yml"
SHA = re.compile(r"[a-f0-9]{64}")
COMMIT = re.compile(r"[a-f0-9]{40}")
REQUIRED_STEPS = {
    "Extend existing four-app image with one verified local wheel",
    "Verify adding only otkrytie, recreated RU/EN, and isolated old-image restore",
    "Retain tested app-only packages (not a full image or release)",
}
UPGRADE_STEP = "Verify already installed Otkrytie version upgrade and rollback"
COMPATIBILITY_STEP = "Verify cumulative migration contract and representative native restores"
MAX_ARCHIVE = 3_000_000
MAX_FILE = 1_000_000


def require(condition, message):
    if not condition:
        raise ValueError(message)


def valid_hex(regex, value):
    return isinstance(value, str) and regex.fullmatch(value) is not None


def sequence(version):
    match = re.fullmatch(r"0\.1\.0\.dev([1-9][0-9]{0,5})", version) if isinstance(version, str) else None
    require(match, "Unreviewed preview release line")
    return int(match[1])


def compatibility(policy, version):
    """Append-only exceptions to ordinary cumulative forward migration."""
    current = sequence(version)
    require(isinstance(policy, dict) and set(policy) == {"schema", "boundaries"}
            and type(policy["schema"]) is int and policy["schema"] == 1 and isinstance(policy["boundaries"], list),
            "Invalid migration compatibility policy")
    prev, floor = 1, 1
    for boundary in policy["boundaries"]:
        require(isinstance(boundary, dict) and set(boundary) == {"release", "minimum_source", "irreversible", "reason"},
                "Invalid critical release boundary")
        n, minimum = map(sequence, (boundary["release"], boundary["minimum_source"]))
        require(prev < n <= current and floor <= minimum < n and
                type(boundary["irreversible"]) is bool and (boundary["irreversible"] or minimum > floor),
                "Invalid or decreasing compatibility boundary")
        reason = boundary["reason"]
        require(isinstance(reason, str) and 1 <= len(reason.strip()) <= 500 and reason.isprintable(),
                "Critical release requires a clear explanation")
        prev, floor = n, minimum
    return f"0.1.0.dev{floor}"


def approval(record):
    required = {"schema", "approved", "version", "tag", "source_revision", "audited_head", "workflow_run_id",
                "workflow_attempt", "artifact_id", "artifact_sha256", "files"}
    schema = record.get("schema") if isinstance(record, dict) else None
    if schema == 2:
        required.update(("history", "compatibility"))
    require(isinstance(record, dict) and set(record) == required
            and type(record["schema"]) is int and schema in (1, 2) and record["approved"] is True,
            "App-only approval is absent or invalid")
    version = record["version"]
    match = re.fullmatch(r"([0-9]+\.[0-9]+\.[0-9]+)\.dev([1-9][0-9]*)", version) if isinstance(version, str) else None
    require(match and record["tag"] == f"app-v{match[1]}-dev.{match[2]}", "Wrong app-only preview version or tag")
    require(match[1] == "0.1.0" and len(match[2]) <= 6, "Unreviewed preview release line")
    number = int(match[2])
    require((schema == 1 and number <= 10) or (schema == 2 and number > 10),
            "A new release requires approved cumulative compatibility and published identities")
    if schema == 2:
        pins = record["history"]
        def pin(version, value):
            return (isinstance(value, dict) and set(value) == {"tag", "activation", "source", "wheel", "sums"}
                    and value["tag"] == "app-v" + version.replace(".dev", "-dev.")
                    and valid_hex(COMMIT, value["activation"]) and valid_hex(COMMIT, value["source"])
                    and valid_hex(SHA, value["wheel"]) and valid_hex(SHA, value["sums"]))
        require(isinstance(pins, dict) and len(pins) == number - 1 and all(
            pin(v, pins.get(v)) for v in (f"0.1.0.dev{i}" for i in range(1, number))),
            "Missing or invalid published release identity")
        compatibility(record["compatibility"], version)
    for key in ("source_revision", "audited_head"):
        require(valid_hex(COMMIT, record[key]), f"Expected exact {key}")
    for key in ("workflow_run_id", "workflow_attempt", "artifact_id"):
        require(type(record[key]) is int and 0 < record[key] < 10**18, f"Invalid {key}")
    names = {f"otkrytie-{version}-py3-none-any.whl", f"otkrytie-{version}.tar.gz", "SHA256SUMS"}
    require(valid_hex(SHA, record["artifact_sha256"]), "Missing verified Action archive checksum")
    hashes = record["files"]
    require(isinstance(hashes, dict) and set(hashes) == names and all(valid_hex(SHA, s) for s in hashes.values()),
            "Expected only the exact approved wheel, sdist and checksum file")
    return record


def check_actions(a, run, jobs, artifact):
    expected = a["audited_head"]
    require(run.get("id") == a["workflow_run_id"] and run.get("run_attempt") == a["workflow_attempt"]
            and run.get("head_sha") == expected and run.get("event") == "pull_request"
            and run.get("path") == WORKFLOW and run.get("status") == "completed" and run.get("conclusion") == "success"
            and run.get("repository", {}).get("full_name") == REPO
            and run.get("head_repository", {}).get("full_name") == REPO, "Expected exact successful same-repo PR run")
    candidates = [j for j in jobs.get("jobs", []) if j.get("name") == "clean-site"]
    require(len(candidates) == 1 and candidates[0].get("conclusion") == "success", "Missing successful foundation job")
    success = {s["name"] for s in candidates[0].get("steps", []) if s.get("conclusion") == "success"}
    require(REQUIRED_STEPS <= success, "App-only acceptance or tested-package retention did not run successfully")
    if a["version"] != "0.1.0.dev1":
        require(UPGRADE_STEP in success, "Installed-version upgrade/rollback did not run successfully")
    if a.get("schema") == 2:
        job = candidates[0]
        require((job.get("run_id"), job.get("run_attempt"), job.get("head_sha"), job.get("status")) ==
                (a["workflow_run_id"], a["workflow_attempt"], expected, "completed"),
                "Compatibility gate belongs to a different run")
        rows = [s for s in candidates[0].get("steps", []) if s["name"] == COMPATIBILITY_STEP]
        require(len(rows) == 1 and rows[0].get("status") == "completed" and rows[0].get("conclusion") == "success",
                "Missing cumulative migration contract and representative native restore evidence")
    own_run = artifact.get("workflow_run", {})
    size = artifact.get("size_in_bytes")
    require(artifact.get("id") == a["artifact_id"] and artifact.get("name") == ARTIFACT
            and artifact.get("expired") is False and type(size) is int and 0 < size <= MAX_ARCHIVE
            and artifact.get("digest") == f"sha256:{a['artifact_sha256']}"
            and own_run.get("id") == a["workflow_run_id"] and own_run.get("head_sha") == expected,
            "Action artifact doesn't match the approved run, identity or archive hash")


def read_payloads(a, directory):
    require(directory.is_dir() and not directory.is_symlink(), "Missing private package directory")
    require({p.name for p in directory.iterdir()} == a["files"].keys(), "Unexpected package filenames")
    payloads = {}
    for name, digest in a["files"].items():
        path = directory / name
        require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= MAX_FILE,
                f"Invalid app package file: {name}")
        content = path.read_bytes()
        require(hashlib.sha256(content).hexdigest() == digest, f"Package digest differs: {name}")
        payloads[name] = content
    printed = "".join(f"{s}  {name}\n" for name, s in sorted(a["files"].items()) if name != "SHA256SUMS")
    require(payloads["SHA256SUMS"] == printed.encode(), "Checksum manifest is not the exact package manifest")
    return payloads


def compare_artifact(a, directory, archive):
    payloads = read_payloads(a, directory)
    require(archive.is_file() and not archive.is_symlink() and 0 < archive.stat().st_size <= MAX_ARCHIVE,
            "Unexpected CI archive size")
    require(hashlib.sha256(archive.read_bytes()).hexdigest() == a["artifact_sha256"], "CI archive digest differs")
    with ZipFile(archive) as source:
        files = source.infolist()
        require(len(files) == len(payloads) and {p.filename for p in files} == payloads.keys(),
                "Unexpected CI archive names")
        for member in files:
            expected = payloads[member.filename]
            require(member.file_size == len(expected) and source.read(member) == expected,
                    f"Rebuilt package differs from tested payload: {member.filename}")


def check_asset_listing(a, directory, uploaded, pages):
    payloads = read_payloads(a, directory)
    rows = [line.split("\t") for line in uploaded.read_text().splitlines()]
    require(len(rows) == len(payloads) and all(len(row) == 2 for row in rows),
            "Missing exact uploaded asset ID receipt")
    ids = dict(rows)
    require(ids.keys() == payloads.keys() and all(re.fullmatch(r"[1-9][0-9]{0,17}", x) for x in ids.values())
            and len(set(ids.values())) == len(ids), "Duplicate or unexpected uploaded asset ID")
    require(isinstance(pages, list) and pages and all(isinstance(page, list) for page in pages),
            "Expected the actual paginated release asset collection")
    assets = [item for page in pages for item in page]
    require(len(assets) == len(payloads), "Unexpected extra or missing release asset")
    observed = {}
    for asset in assets:
        require(isinstance(asset, dict), "Malformed release asset")
        name = asset.get("name")
        require(name in payloads and name not in observed, "Unexpected or duplicate release asset name")
        require(type(asset.get("id")) is int and asset["id"] == int(ids[name])
                and type(asset.get("size")) is int and asset["size"] == len(payloads[name])
                and asset.get("state") == "uploaded" and asset.get("digest") == f"sha256:{a['files'][name]}",
                f"Release asset identity, size or digest differs: {name}")
        observed[name] = asset["id"]


def load(path):
    return json.loads(Path(path).read_text())


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("validate", "actions", "compare", "payloads", "assets"))
    p.add_argument("record")
    p.add_argument("args", nargs="*")
    args = p.parse_args()
    a = approval(load(args.record))
    if args.mode == "validate" and not args.args:
        pass
    elif args.mode == "actions" and len(args.args) == 3:
        check_actions(a, *map(load, args.args))
    elif args.mode == "compare" and len(args.args) == 2:
        compare_artifact(a, *map(Path, args.args))
    elif args.mode == "payloads" and len(args.args) == 1:
        read_payloads(a, Path(args.args[0]))
    elif args.mode == "assets" and len(args.args) == 3:
        directory, uploaded, pages = args.args
        check_asset_listing(a, Path(directory), Path(uploaded), load(pages))
    else:
        p.error("Wrong verification arguments")
    print("App-only release gate:", args.mode, "OK")

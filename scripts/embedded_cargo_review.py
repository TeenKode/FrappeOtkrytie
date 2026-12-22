"""Match one observed ELF's Cargo references to an independently checksum-pinned source archive."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import tarfile
import tomllib
from urllib.parse import quote, unquote


HEX = re.compile(r"[0-9a-f]{64}")
CRATES_IO = "registry+https://github.com/rust-lang/crates.io-index"


def inspect(report_dir, source, source_sha, binary_path):
    with source.open("rb") as handle:
        if not HEX.fullmatch(source_sha) or hashlib.file_digest(handle, "sha256").hexdigest() != source_sha:
            raise ValueError("The supplied source archive does not match its independently pinned checksum.")
    summary = json.loads((report_dir / "summary.json").read_text())
    packages = json.loads((report_dir / "packages.json").read_text())
    target = binary_path.lstrip("/")
    keys = {unquote(pkg["unit"].split("?", 1)[0].removeprefix("pkg:cargo/"))
            for pkg in packages if pkg["unit"].startswith("pkg:cargo/") and target in pkg["binary_evidence_paths"]}
    if not keys:
        raise ValueError("No Cargo binary-evidence relationships for the requested file.")
    with tarfile.open(source, "r:*") as tar:
        members = {m.name: m for m in tar if m.isfile()}
        lock_members = [loc for loc in members if PurePosixPath(loc).name == "Cargo.lock"
                        and len(PurePosixPath(loc).parts) == 2]
        if len(lock_members) != 1:
            raise ValueError("Expected one root Cargo.lock.")
        lock_path = lock_members[0]
        root = str(PurePosixPath(lock_path).parent)
        if root in {"", ".", ".."} or Path(root).is_absolute():
            raise ValueError("Unexpected source archive root.")

        def document(name):
            with tar.extractfile(members[name]) as handle:
                return tomllib.loads(handle.read().decode())

        lock = document(lock_path)["package"]
        ws = document(f"{root}/Cargo.toml").get("workspace", {}).get("package", {}).get("version")
        manifests = defaultdict(list)
        for loc in sorted(members):
            if not loc.startswith(root + "/") or not loc.endswith("/Cargo.toml"):
                continue
            pkg = document(loc).get("package", {})
            version = pkg.get("version")
            if isinstance(version, dict) and version.get("workspace"):
                version = ws
            if pkg.get("name") and isinstance(version, str):
                manifests[f"{pkg['name']}@{version}"].append(loc.removeprefix(root + "/"))
    index = defaultdict(list)
    for p in lock:
        index[f"{p['name']}@{p['version']}"].append(p)
    resolved, unresolved = {}, {}
    for key in sorted(keys):
        matches = index[key]
        if len(matches) != 1:
            unresolved[key] = "missing or ambiguous lock entry"
            continue
        item = matches[0]
        if not item.get("source") and len(manifests[key]) == 1:
            resolved[key] = {"kind": "workspace-source-present", "manifest": manifests[key][0]}
        elif item.get("source") == CRATES_IO and HEX.fullmatch(item.get("checksum", "")):
            name, ver = (quote(item[field], safe="._-") for field in ("name", "version"))
            resolved[key] = {"kind": "registry-source-addressed", "crate_sha256": item["checksum"],
                             "archive": f"https://static.crates.io/crates/{name}/{name}-{ver}.crate"}
        else:
            unresolved[key] = "missing workspace manifest or unsupported/unpinned archive source"
    return {"image": summary["image"], "binary_path": binary_path, "source_archive_sha256": source_sha,
            "resolved": resolved, "unresolved": unresolved, "status": "not-cleared",
            "limits": "Identity matching only. Registry archive retrieval, license and notice review are separate."}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("report", type=Path)
    p.add_argument("source", type=Path)
    p.add_argument("--source-sha256", required=True)
    p.add_argument("--binary", required=True)
    a = p.parse_args()
    print(json.dumps(inspect(a.report, a.source, a.source_sha256, a.binary), indent=2, sort_keys=True))

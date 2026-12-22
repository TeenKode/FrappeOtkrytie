"""Create a private deterministic UV input bundle, not a release-side compliance claim."""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePath
import tarfile


def ensure(path, expected):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing ordinary verified artifact: {path.name}")
    with path.open("rb") as fd:
        if hashlib.file_digest(fd, "sha256").hexdigest() != expected:
            raise ValueError(f"Checksum mismatch: {path.name}")


def basename(name):
    if PurePath(name).name != name or name in {"", ".", ".."}:
        raise ValueError("Expected a safe basename only")
    return name


def pack(receipt, workspace, cache, output, supplementary=None):
    verified = json.loads(receipt.read_text())
    if (verified.get("archive_verification") != "complete"
            or verified.get("status") != "not-cleared"
            or verified.get("verified_archives") != verified.get("expected_archives")):
        raise ValueError("Input receipt is not complete for its selected archive set")
    records = verified["records"]
    if not records or len(records) != verified["expected_archives"]:
        raise ValueError("Receipt archive count disagrees with its records")
    ensure(workspace, verified["source_archive_sha256"])
    members = {f"workspace/{basename(workspace.name)}": workspace, "evidence/registry-receipt.json": receipt}
    for record in records:
        if record["verdict"] != "verified-archive":
            raise ValueError("Unverified registry source")
        name = basename(record["file"])
        key = f"crates/{name}"
        if key in members:
            raise ValueError("Duplicate registry archive")
        path = cache / name
        ensure(path, record["sha256"])
        members[key] = path
    if supplementary is not None:
        supp_json = json.loads(supplementary.read_text())
        members["evidence/supplementary-receipt.json"] = supplementary
        for row in supp_json["files"]:
            name = basename(row["file"])
            key = f"upstream-notices/{name}"
            if key in members:
                raise ValueError("Duplicate supplementary notice")
            ensure(supplementary.parent / name, row["sha256"])
            members[key] = supplementary.parent / name
    caveat = (
        "Private source-input collection for the observed uv crate set.\n"
        "Not evidence of complete offline reproducibility, complete notice review,\n"
        "or any clearance for a Frappe container release. This is not a Frappe image.\n"
        "Unmodified upstream source-package archives may contain pregenerated objects.\n"
    ).encode()
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as sink, gzip.GzipFile(filename="", mode="wb", fileobj=sink, mtime=0) as zipped:
            with tarfile.open(fileobj=zipped, mode="w|", format=tarfile.PAX_FORMAT) as tar:
                for member, path in sorted(members.items()):
                    info = tarfile.TarInfo(member)
                    info.mode = 0o644
                    info.size = path.stat().st_size
                    with path.open("rb") as source:
                        tar.addfile(info, source)
                info = tarfile.TarInfo("evidence/STATUS.txt")
                info.mode = 0o644
                info.size = len(caveat)
                tar.addfile(info, io.BytesIO(caveat))
    except BaseException:
        output.unlink(missing_ok=True)
        raise


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("receipt", type=Path)
    p.add_argument("--workspace", required=True, type=Path)
    p.add_argument("--cache", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--supplementary", type=Path)
    a = p.parse_args()
    pack(a.receipt, a.workspace, a.cache, a.output, a.supplementary)
    with a.output.open("rb") as stream:
        print(f"{hashlib.file_digest(stream, 'sha256').hexdigest()}  {a.output.name}")


if __name__ == "__main__":
    main()

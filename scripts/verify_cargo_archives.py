"""Verify crates.io source archives and attribution evidence; not release clearance."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import tarfile
import tempfile
import time
import tomllib
from urllib.parse import quote
from urllib.request import Request, urlopen

PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,180}")
HEX = re.compile(r"[0-9a-f]{64}")
NOTICE = re.compile(r"^(LICEN[CS]E|COPYRIGHT|COPYING|NOTICE|AUTHORS|A?GPL|LGPL|MPL|EPL|CDDL|UNLICENSE)([-_.]|$)", re.I)
MAX_ARCHIVE = 64 * 1024 * 1024
MAX_NOTICE = 4 * 1024 * 1024


def registry_location(name, version):
    if not PART.fullmatch(name) or not PART.fullmatch(version):
        raise ValueError("Unsafe crate coordinate")
    n, v = (quote(value, safe="._-") for value in (name, version))
    return f"https://static.crates.io/crates/{n}/{n}-{v}.crate"


def inspect_archive(path, name, version):
    expected_root = f"{name}-{version}"
    attribution = {}
    files = {}
    cargo = None
    with tarfile.open(path, "r:gz") as archive:
        for member in archive:
            prefix = PurePosixPath(member.name).parts
            if not prefix or prefix[0] != expected_root or ".." in prefix:
                raise ValueError("Unexpected crate archive path")
            if not member.isfile():
                continue
            rel = "/".join(prefix[1:])
            if rel in files:
                raise ValueError("Duplicate source archive member")
            files[rel] = member
            if rel == "Cargo.toml":
                if member.size > MAX_NOTICE:
                    raise ValueError("Cargo.toml too large")
                with archive.extractfile(member) as fd:
                    cargo = tomllib.loads(fd.read().decode())
            if NOTICE.match(prefix[-1]):
                if member.size > MAX_NOTICE:
                    raise ValueError("Attribution file too large")
                with archive.extractfile(member) as fd:
                    attribution[rel] = hashlib.file_digest(fd, "sha256").hexdigest()
        if not cargo or cargo.get("package", {}).get("name") != name or cargo["package"].get("version") != version:
            raise ValueError("Cargo.toml identity differs from lock")
        package = cargo["package"]
        custom_license = package.get("license-file")
        if isinstance(custom_license, str):
            p = PurePosixPath(custom_license)
            if not p.is_absolute() and ".." not in p.parts and str(p) in files:
                member = files[str(p)]
                if member.size > MAX_NOTICE:
                    raise ValueError("Declared license file too large")
                with archive.extractfile(member) as fd:
                    attribution[str(p)] = hashlib.file_digest(fd, "sha256").hexdigest()
    return {"declared_license": package.get("license"), "declared_license_file": custom_license,
            "attribution_files": dict(sorted(attribution.items()))}


def download(url, expected, destination):
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".download-", delete=False) as temp:
        staging = Path(temp.name)
        try:
            req = Request(url, headers={"User-Agent": "FrappeOtkrytie-Source-Audit/0.1"})
            size = 0
            h = hashlib.sha256()
            with urlopen(req, timeout=40) as response:
                if not response.geturl().startswith("https://static.crates.io/"):
                    raise ValueError("Unexpected crates.io archive location")
                while block := response.read(256 * 1024):
                    size += len(block)
                    if size > MAX_ARCHIVE:
                        raise ValueError("Archive exceeds verification limit")
                    h.update(block)
                    temp.write(block)
            if h.hexdigest() != expected:
                raise ValueError("Published archive does not match Cargo.lock")
            temp.close()
            staging.replace(destination)
        finally:
            staging.unlink(missing_ok=True)


def verify_unit(entry, cache, offline):
    key, ref = entry
    try:
        name, version = key.rsplit("@", 1)
        expected = ref["crate_sha256"]
        url = registry_location(name, version)
        if ref["archive"] != url or not HEX.fullmatch(expected):
            raise ValueError("Crate location or checksum does not match source ledger")
        path = cache / f"{name}-{version}.crate"
        if path.is_symlink():
            raise ValueError("Refusing a symlink as a cached source archive")
        if not path.is_file() and not offline:
            for attempt in range(3):
                try:
                    download(url, expected, path)
                    break
                except OSError:
                    if attempt == 2:
                        raise
                    time.sleep(1 + attempt * 2)
        if not path.is_file():
            raise ValueError("Archive is not cached in offline verification mode")
        with path.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != expected:
                raise ValueError("Cached archive differs from Cargo.lock")
        return {"crate": key, "archive": url, "sha256": expected, "file": path.name, "size": path.stat().st_size,
                "verdict": "verified-archive", **inspect_archive(path, name, version)}
    except (KeyError, OSError, TypeError, ValueError, tarfile.TarError) as err:
        return {"crate": key, "verdict": "unresolved", "reason": str(err)}


def verify_ledger(ledger, cache, offline, workers):
    entries = [(key, v) for key, v in sorted(ledger["resolved"].items()) if v["kind"] == "registry-source-addressed"]
    if not entries:
        raise ValueError("No pinned registry archives in ledger")
    if not HEX.fullmatch(ledger.get("source_archive_sha256", "")):
        raise ValueError("No verified workspace archive SHA in ledger")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(lambda row: verify_unit(row, cache, offline), entries))
    verified = sum(r["verdict"] == "verified-archive" for r in rows)
    return {"status": "not-cleared", "archive_verification": "complete" if verified == len(rows) else "incomplete",
            "verified_archives": verified, "expected_archives": len(rows), "image": ledger["image"],
            "binary_path": ledger["binary_path"], "source_archive_sha256": ledger["source_archive_sha256"],
            "records": rows,
            "limits": "Registry archives for identified crates only. No legal decision or build/relink completeness."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--receipt", required=True, type=Path)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=6)
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    with args.receipt.open("x", encoding="utf-8") as receipt:
        result = verify_ledger(json.loads(args.ledger.read_text()), args.cache, args.offline, args.workers)
        json.dump(result, receipt, indent=2, sort_keys=True)
        receipt.write("\n")
    print(f"Verified {result['verified_archives']}/{result['expected_archives']} registry archives. Release: not-cleared.")
    if result["archive_verification"] != "complete":
        raise SystemExit(2)


if __name__ == "__main__":
    main()

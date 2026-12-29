"""Collect the Debian subset of an image's sources. Never approve image distribution."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

if __package__:
    from .inventory_sources import source_rows
    from .source_scope import read_identity
else:
    from inventory_sources import source_rows
    from source_scope import read_identity

ROOT = Path(__file__).resolve().parents[1]
PINS = ROOT / "deploy/debian-sources.tsv"
HEADER = "source_package\tsource_version\tdsc_sha256"
EVIDENCE = ("identity.txt", "debian-binary-source.tsv", "debian-copyright.tar.gz")
VENDOR = ("wkhtmltox", "1:0.12.6.1-3.bookworm")
SHA = re.compile(r"[0-9a-f]{64}")


def package(name, version):
    if not (re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", name)
            and re.fullmatch(r"(?:[0-9]+:)?[0-9][A-Za-z0-9.+~-]*", version)):
        raise ValueError(f"Invalid source name/version: {name!r} {version!r}")
    return name, version


def read_pins(path):
    header, *rows = path.read_text().splitlines()
    if header != HEADER or not rows:
        raise ValueError("Invalid Debian source lock")
    pins = {}
    for row in rows:
        name, version, digest = row.split("\t")
        key = package(name, version)
        if key in pins or not SHA.fullmatch(digest) or name == VENDOR[0]:
            raise ValueError(f"Invalid or duplicate Debian source pin: {name} {version}")
        pins[key] = digest
    return pins


def inventory(directory):
    image = read_identity(directory / "identity.txt")
    wanted = {package(n, v) for n, v, _ in source_rows(directory / "debian-binary-source.tsv")}
    # This package is installed from a vendor .deb. Never omit any other version by name.
    if VENDOR in wanted:
        with (directory / "vendor-qt/vendor-review.txt").open() as f:
            if [s.strip() for s in f if s.startswith("installed_vendor_version=")] != [
                    "installed_vendor_version=" + VENDOR[1]]:
                raise ValueError("Vendor review differs from installed wkhtmltox")
    debian = wanted - {VENDOR}
    if not debian:
        raise ValueError("No Debian sources found")
    return image, debian, sorted(wanted - debian)


def download(wanted, destination):
    # APT validates the signed archive indexes and exact payloads. Keep both
    # state and sources.list separate from the host, never unpack/build a package.
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "lists/partial").mkdir(parents=True)
        (work / "cache/archives/partial").mkdir(parents=True)
        sources = work / "sources.list"
        sources.write_text("".join(
            "deb-src [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] "
            f"https://deb.debian.org/{archive} {suite} main\n"
            for archive, suite in (("debian", "trixie"), ("debian", "trixie-updates"),
                                   ("debian-security", "trixie-security"))))
        apt = ["apt-get", "-o", f"Dir::Etc::sourcelist={sources}", "-o", "Dir::Etc::sourceparts=-",
               "-o", f"Dir::State::lists={work}/lists/", "-o", f"Dir::Cache={work}/cache/",
               "-o", "Dir::Cache::pkgcache=", "-o", "Dir::Cache::srcpkgcache=",
               "-o", "Acquire::Languages=none", "-o", "APT::Update::Error-Mode=any"]
        subprocess.run([*apt, "update"], cwd=work, stdout=sys.stderr, check=True)
        subprocess.run([*apt, "--only-source", "--download-only", "source",
                        *(f"{n}={v}" for n, v in sorted(wanted))],
                       cwd=destination, stdout=sys.stderr, check=True)


def digest(path):
    if path.is_symlink() or not path.is_file() or not path.stat().st_size:
        raise ValueError(f"Expected a nonempty regular file: {path}")
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def descriptor(name, version):
    return f"{name}_{version.split(':')[-1]}.dsc"


def check_files(directory, wanted, pins):
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Expected a source directory")
    payloads = {}
    descriptors = {descriptor(*key) for key in wanted}
    if len(descriptors) != len(wanted):
        raise ValueError("Ambiguous source filenames after removing Debian epochs")
    for key in sorted(wanted):
        path = directory / descriptor(*key)
        if digest(path) != pins[key]:
            raise ValueError(f"Unverified descriptor: {path.name}")
        # Older ASCII-armored signatures can have their own "Version:" header.
        # The pinned digest above covers the entire file including the signature.
        text = path.read_text(encoding="utf-8").partition("\n-----BEGIN PGP SIGNATURE-----")[0]
        for field, value in zip(("Source", "Version"), key):
            if re.findall(rf"^{field}: (.*)$", text, re.M) != [value]:
                raise ValueError(f"{field} mismatch: {path.name}")
        sections = re.findall(r"^Checksums-Sha256:\n((?:[ \t][^\n]+\n?)+)", text, re.M)
        if len(sections) != 1:
            raise ValueError(f"Expected SHA-256 list in {path.name}")
        seen = set()
        for row in sections[0].splitlines():
            sha, size, filename = row.split()
            if (not SHA.fullmatch(sha) or not re.fullmatch(r"[1-9][0-9]*", size)
                    or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+_~-]*", filename)
                    or filename in seen or filename.endswith(".dsc")):
                raise ValueError(f"Invalid source entry in {path.name}")
            seen.add(filename)
            expected = (int(size), sha)
            if payloads.setdefault(filename, expected) != expected:
                raise ValueError(f"Conflicting source entry: {filename}")
    if {p.name for p in directory.iterdir()} != descriptors | payloads.keys():
        raise ValueError("Missing or unexpected Debian source files")
    for filename, (size, sha) in payloads.items():
        path = directory / filename
        if digest(path) != sha or path.stat().st_size != size:
            raise ValueError(f"Source bytes differ: {filename}")
    return {"files": len(descriptors) + len(payloads),
            "bytes": sum(p.stat().st_size for p in directory.iterdir())}


def run(action, inputs, bundle=None, *, lock=PINS):
    image, wanted, vendor = inventory(inputs)
    pins = read_pins(lock)
    missing = sorted(wanted - pins.keys())
    result = {"image": image, "status": "not-cleared", "debian_sources": len(wanted),
              "vendor_review_required": vendor, "unlocked": missing, "verified": False}
    if action == "plan":
        return result
    if missing and action != "propose":
        raise ValueError(f"Missing reviewed source pins: {missing}")
    if bundle.is_symlink() or bundle.resolve().is_relative_to(ROOT):
        raise ValueError("Use a separate private directory outside the repository")
    files = bundle / "sources"
    if action in ("fetch", "propose"):
        bundle.mkdir(mode=0o700, exist_ok=False)
        files.mkdir()
        for name in EVIDENCE:
            digest(inputs / name)
            shutil.copyfile(inputs / name, bundle / name)
        download(wanted, files)
    for name in EVIDENCE:
        if digest(inputs / name) != digest(bundle / name):
            raise ValueError(f"Bundle belongs to different inventory: {name}")
    if action == "propose":
        # Fresh authenticated download only. Never replace the reviewed lock.
        pins = {k: digest(files / descriptor(*k)) for k in sorted(wanted)}
    result.update(check_files(files, wanted, pins))
    if action == "propose":
        (bundle / "proposed.tsv").write_text(HEADER + "\n" + "".join(
            f"{n}\t{v}\t{sha}\n" for (n, v), sha in pins.items()))
    else:
        result["verified"] = True
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "fetch", "verify", "propose"))
    parser.add_argument("inventory", type=Path)
    parser.add_argument("bundle", type=Path, nargs="?")
    args = parser.parse_args()
    if (args.action == "plan") != (args.bundle is None):
        parser.error("Provide a bundle directory for fetch, verify and propose only")
    try:
        print(json.dumps(run(args.action, args.inventory, args.bundle), indent=2))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc))

"""Build only the project's source package and pure Python wheel; no upload."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
from tarfile import open as open_tar
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
APP = "otkrytie"
REQUIRED = {
    "otkrytie/__init__.py",
    "otkrytie/hooks.py",
    "otkrytie/locale/ru.po",
    "otkrytie/modules.txt",
}


def version():
    value = runpy.run_path(str(ROOT / APP / "__init__.py"))["__version__"]
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:\.dev[1-9][0-9]*)?", value):
        raise ValueError("Unexpected app version")
    return value


def verify_packages(wheel, sdist):
    v = version()
    if wheel.name != f"{APP}-{v}-py3-none-any.whl" or sdist.name != f"{APP}-{v}.tar.gz":
        raise ValueError("Unexpected pure app package names")
    with ZipFile(wheel) as archive:
        names = set(archive.namelist())
        metadata = f"{APP}-{v}.dist-info"
        if not REQUIRED <= names or f"{metadata}/licenses/LICENSE" not in names:
            raise ValueError("App source, catalogue or license missing from the wheel")
        if any(not (p.startswith(f"{APP}/") or p.startswith(f"{metadata}/")) for p in names):
            raise ValueError("Non-app files in the wheel")
        if any(p.startswith(f"{APP}/public/") or p.endswith((".so", ".dll", ".pyc")) for p in names):
            raise ValueError("This app-only route does not build frontend bundles or native code")
        if b"License-Expression: GPL-3.0-only" not in archive.read(f"{metadata}/METADATA"):
            raise ValueError("Wrong app distribution license")
        if any(line.startswith(b"Requires-Dist:") for line in archive.read(f"{metadata}/METADATA").splitlines()):
            raise ValueError("This app-only wheel must not install additional distributions")
        module_files = {p: archive.read(p) for p in names if p.startswith(f"{APP}/") and not p.endswith("/")}
    with open_tar(sdist, "r:gz") as archive:
        prefix = f"{APP}-{v}/"
        members = {p.name.removeprefix(prefix): p for p in archive.getmembers() if p.isfile()}
        if not {"LICENSE", "pyproject.toml", "README.md"} <= members.keys():
            raise ValueError("Source package is missing build inputs/license")
        if any(not p.startswith(f"{APP}/") and p not in {"LICENSE", "README.md", "pyproject.toml", "PKG-INFO"}
               for p in members):
            raise ValueError("Non-app files in the source package")
        for name, raw in module_files.items():
            if name not in members or archive.extractfile(members[name]).read() != raw:
                raise ValueError(f"Wheel/source mismatch: {name}")


def build(out):
    from flit_core import buildapi

    subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "pyproject.toml", "README.md", "LICENSE", APP], check=True)
    # Canonical ZIP-compatible epoch: unchanged app bytes produce the same
    # archives across CI, Git history depth and unrelated merge commits.
    os.environ["SOURCE_DATE_EPOCH"] = "315532800"
    out.mkdir(parents=True, exist_ok=False)
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", "pyproject.toml", "README.md", "LICENSE", APP])
    with TemporaryDirectory(prefix="otkrytie-app-source-") as scratch:
        with open_tar(fileobj=io.BytesIO(snapshot)) as archive:
            archive.extractall(scratch, filter="data")
        previous = Path.cwd()
        try:
            os.chdir(scratch)
            wheel = out / buildapi.build_wheel(str(out))
            sdist = out / buildapi.build_sdist(str(out))
        finally:
            os.chdir(previous)
    verify_packages(wheel, sdist)
    hashes = []
    for path in sorted((sdist, wheel)):
        with path.open("rb") as handle:
            hashes.append(f"{hashlib.file_digest(handle, 'sha256').hexdigest()}  {path.name}")
    (out / "SHA256SUMS").write_text("\n".join(hashes) + "\n")
    print(json.dumps({"version": version(), "wheel": str(wheel), "source": str(sdist)}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="new local output directory")
    args = parser.parse_args()
    if Path.cwd().resolve() != ROOT:
        raise SystemExit("Run from the FrappeOtkrytie checkout root")
    build(args.out.resolve())

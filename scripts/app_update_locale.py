"""Content proof for the reviewed app-only locale routes. No network, extraction or code execution."""
import base64
import csv
import hashlib
import io
import json
import re
from zipfile import BadZipFile, ZipFile

from app_release_guard import require
from app_update_release import HISTORICAL, identity, relation

# Computed from each of the four immutable, published wheel files, not from
# their source trees. Keys are full wheel digests, not version labels.
PROFILE = "b8f812983250e8571cdb69b33a6a5a210e3ac2cb4f37168dd8640343de561241"
PROOFS = {
    "c6a9d5f7921cb2cfb77a5d0d909d578fc076e4e754da92cb2013a8ab16ae20e3": PROFILE,
    "eab2f139f4144cb987cfcb2bac980ed3d223fba0166cc3d552479fc494c3e3c6": PROFILE,
    "6aed7bf2b249dff976a6de3ee9c43e904caa9e65709da9d543b4d6c70a21fcbd": PROFILE,
    "0f0039322755e917c408c4bdad2b99540770b5a568964fb69bb756f566f59070": PROFILE,
}
# The image ID/labels alone don't detect a bind mount or edits to a running
# container. Include every materialized application file, version and PO too.
SOURCE_TREES = {
    "0.1.0.dev5": "dc1a5998eabf1fe9965e002cff3551999d39f68bbd6b9099ba430608e970f040",
    "0.1.0.dev6": "069b9db17b939e3a23e20b58dc9fc7daa6898de8b807681eb7550d564306660c",
    "0.1.0.dev7": "885d16b6e88b2dc0b1a8b725223372bb46dece0b88723f54945dff60f6238a4f",
    "0.1.0.dev8": "8a8b73c87c082eb0078fefb21a2448716877607eb02950ea9bf6ea540b9e01d2",
}
SOURCE_CHECK = """
import hashlib, importlib.metadata, importlib.util, json, otkrytie, pathlib
root = pathlib.Path("apps/otkrytie/otkrytie").absolute()
if root != root.resolve() or pathlib.Path(otkrytie.__file__).resolve() != root/"__init__.py":
    raise ValueError("Unexpected installed package location")
files = {}
for f in root.rglob("*"):
    if f.is_symlink(): raise ValueError("Linked package file")
    if f.is_dir(): continue
    if f.parent.name == "__pycache__" and f.suffix == ".pyc":
        src = pathlib.Path(importlib.util.source_from_cache(str(f)))
        if src.is_file() and not src.is_symlink(): continue
    if not f.is_file(): raise ValueError("Unexpected package entry")
    files[f.relative_to(root).as_posix()] = hashlib.sha256(f.read_bytes()).hexdigest()
tree = hashlib.sha256(json.dumps(files, sort_keys=True,separators=(",",":")).encode()).hexdigest()
if importlib.metadata.version("otkrytie") != otkrytie.__version__: raise ValueError("Package version differs")
print(tree)
"""
AUDITED_CORE = {"frappe":"16.67.1","erpnext":"16.64.0","education":"16.0.1","hrms":"16.61.0"}


def tree_hash(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def fingerprints(content, version):
    """All members and bytes significant except one PO, fixed version fields and their validated RECORD."""
    require(re.fullmatch(r"0\.1\.0\.dev[1-9]\d*", version), "Unknown wheel version")
    prefix = "otkrytie-" + version + ".dist-info/"
    hashes, record, app_files, listed = {}, {}, {}, {}
    with ZipFile(io.BytesIO(content)) as z:
        infos = z.infolist()
        require(0 < len(infos) <= 256 and sum(i.file_size for i in infos) < 16_000_000, "Unexpected wheel size")
        require(len({i.filename for i in infos}) == len(infos), "Duplicate wheel path")
        for i in infos:
            name = i.filename
            require((name.startswith("otkrytie/") or name.startswith(prefix)) and
                    all(re.fullmatch(r"[A-Za-z0-9_.-]+", part) and part not in (".", "..")
                        for part in name.split("/")) and i.external_attr >> 16 == 0o100644,
                    "Unexpected wheel path or mode")
            data = z.read(i)  # validates CRC
            if name.startswith("otkrytie/"):
                app_files[name.removeprefix("otkrytie/")] = hashlib.sha256(data).hexdigest()
            code = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            record[name] = ["sha256=" + code, str(len(data))]
            key = name.replace(prefix, "dist-info/", 1) if name.startswith(prefix) else name
            if key == "dist-info/RECORD":
                record[name] = ["", ""]
                rows = list(csv.reader(io.StringIO(data.decode("utf-8")), strict=True))
                require(all(len(r) == 3 for r in rows) and len({r[0] for r in rows}) == len(rows),
                        "Invalid wheel RECORD")
                listed = {r[0]: r[1:] for r in rows}
                continue
            if key == "otkrytie/__init__.py":
                expected = '"""School-specific extensions for Frappe Education."""\n\n__version__ = "' + version + '"\n'
                require(data == expected.encode(), "Unexpected code in version declaration")
                data = b"version-literal"
            elif key == "dist-info/METADATA":
                header, sep, body = data.partition(b"\n\n")
                lines = header.split(b"\n")
                versions = [n for n,line in enumerate(lines) if line.lower().startswith(b"version:")]
                require(sep and len(versions) == 1 and lines[versions[0]] == b"Version: " + version.encode(),
                        "Unexpected wheel metadata version")
                lines[versions[0]] = b"Version: <version>"
                data = b"\n".join(lines) + sep + body
            elif key == "otkrytie/locale/ru.po":
                data = b"approved-ru-catalog"
            hashes[key] = hashlib.sha256(data).hexdigest()
    require(prefix + "RECORD" in record and listed == record and
            {"otkrytie/__init__.py", "dist-info/METADATA", "otkrytie/locale/ru.po"} <= hashes.keys(),
            "Wheel RECORD or required members differ")
    return tree_hash(hashes), tree_hash(app_files)


def normalized(content, version):
    return fingerprints(content, version)[0]


def published_profile(ver, target, directory, upstream):
    """Classify exact bytes from the existing approved-release resolver; never trust version labels alone."""
    if upstream != AUDITED_CORE or not re.fullmatch(r"0\.1\.0\.dev[1-9]\d*", ver): return None
    if ver in HISTORICAL:
        require(target == identity(ver), "Locale route requires exact published target")
    content = (directory / f"otkrytie-{ver}-py3-none-any.whl").read_bytes()
    require(hashlib.sha256(content).hexdigest() == target[1], "Published target wheel proof differs")
    try:
        profile, tree = fingerprints(content, ver)
    except (BadZipFile, UnicodeError, csv.Error, ValueError):
        if ver in SOURCE_TREES: raise
        return None  # New authorized but unrecognised package shape: original full procedure.
    if ver in SOURCE_TREES:
        require(profile == PROOFS[target[1]] and tree == SOURCE_TREES[ver], "Published locale proof differs")
    return dict(schema=2, version=ver, revision=target[0], wheel=target[1], normalized=profile,
                tree=tree, upstream=dict(upstream))


def matching_prior_tree(old, installed, target_profile, previous):
    if target_profile is None:
        return None
    if old in SOURCE_TREES:
        require(installed == identity(old), "Locale route requires exact published source")
        profile = PROOFS[installed[1]]
        tree = SOURCE_TREES[old]
    else:
        # The caller supplies only a COMPLETE receipt for the actual running immutable image.
        # Capture a fresh profile even after a full schema-changing update, but ONLY after
        # validating the installed source files, recorded version and native compiled catalog.
        r = previous or {}
        if not (r.get("schema")==2 and r.get("version")==old and r.get("revision")==installed[0]
                and r.get("wheel")==installed[1] and r.get("upstream")==target_profile["upstream"]
                and all(re.fullmatch(r"[0-9a-f]{64}", r.get(k) or "") for k in ("tree","normalized"))):
            return None  # Legacy/manual receipts, unknown wheel or unverified profile.
        profile, tree = r["normalized"], r["tree"]
    return tree if profile == target_profile["normalized"] else None


def locale_route(old, ver, installed, target, directory, previous=None, upstream=None):
    if not relation(old, ver, installed=installed, target=target): return None
    target_profile = published_profile(ver,target,directory,upstream)
    prior_tree = matching_prior_tree(old,installed,target_profile,previous)
    return (prior_tree,target_profile) if prior_tree else None

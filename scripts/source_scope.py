"""Make source-coverage review useful without treating SPDX signals as clearance."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
from urllib.parse import unquote

if __package__:
    from .inventory_sources import source_rows
else:
    from inventory_sources import source_rows

RECIPROCAL = re.compile(r"\b(?:A?GPL|LGPL|MPL|EPL|CDDL|OSL|EUPL)(?:\b|-)", re.I)
META = ("package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "METADATA", "PKG-INFO",
        "WHEEL", "pyproject.toml", "Cargo.toml", "Cargo.lock")
KNOWN_LICENSE_UNCERTAIN = {"", "NOASSERTION", "NONE"}


def classify_relationships(spdx):
    """
    An evidence relationship to package.json establishes a package reference, not a
    shipped native payload. Conversely lack of a file mapping is not absence.
    """
    files = {item["SPDXID"]: item["fileName"].removeprefix("./").lstrip("/") for item in spdx["files"]}
    related = defaultdict(lambda: {"owned": set(), "evidence": set()})
    for rel in spdx["relationships"]:
        file_name = files.get(rel["relatedSpdxElement"])
        if file_name is None:
            continue
        kind = rel["relationshipType"]
        key = rel["spdxElementId"]
        if kind == "CONTAINS":
            related[key]["owned"].add(file_name)
        elif kind == "OTHER" and "evident-by" in rel.get("comment", ""):
            related[key]["evidence"].add(file_name)
    return related


def collect(spdx, native):
    related = classify_relationships(spdx)
    native_by_file = {r["path"].lstrip("/"): r["kind"] for r in native}
    packages = defaultdict(lambda: {"records": 0, "spdx_identifiers": set(), "licenses": set(),
                                   "evidence_files": set(), "mapped_nonmetadata": set(), "native_members": set()})
    for pkg in spdx["packages"]:
        purls = sorted({ref["referenceLocator"] for ref in pkg.get("externalRefs", [])
                        if ref.get("referenceType") == "purl"})
        key = purls[0] if purls else f"unmapped:{pkg['name']}@{pkg.get('versionInfo', 'UNKNOWN')}"
        x = packages[key]
        x["records"] += 1
        x["spdx_identifiers"].add(pkg["SPDXID"])
        license_id = pkg.get("licenseConcluded") or ""
        x["licenses"].add(pkg.get("licenseDeclared", "NOASSERTION") if license_id in KNOWN_LICENSE_UNCERTAIN
                          else license_id)
        evidence = related[pkg["SPDXID"]]
        owned = evidence["owned"]
        x["mapped_nonmetadata"].update(path for path in owned if PurePosixPath(path).name not in META)
        x["evidence_files"].update(evidence["evidence"])
        x["native_members"].update(path for path in owned if path in native_by_file)
        # For npm payload, a manifest beside an actual native file is corroboration;
        # do not attribute files in a nested dependency's node_modules to the parent.
        if key.startswith("pkg:npm/"):
            npm_name = unquote(key.removeprefix("pkg:npm/").rsplit("@", 1)[0])
            for loc in evidence["evidence"]:
                if not loc.endswith(f"/node_modules/{npm_name}/package.json"):
                    continue
                prefix = str(PurePosixPath(loc).parent) + "/"
                x["native_members"].update(path for path in native_by_file
                                           if path.startswith(prefix) and "/node_modules/" not in path[len(prefix):]
                                           and not path[len(prefix):].startswith("node_modules/"))
    results = []
    for key, unit in sorted(packages.items()):
        licenses = sorted(unit["licenses"])
        signal = ("reciprocal-term-observed" if any(RECIPROCAL.search(l) for l in licenses)
                  else "unasserted" if any(l in KNOWN_LICENSE_UNCERTAIN for l in licenses)
                  else "other-metadata-license")
        manifest_paths = {x for x in unit["evidence_files"] if PurePosixPath(x).name in META}
        native_references = unit["evidence_files"] & native_by_file.keys()
        if key.startswith("pkg:oci/"):
            runtime = "aggregate-image-scope"
            signal = "aggregate-not-a-license-decision"
        elif unit["native_members"]:
            runtime = "observed-native"
        elif unit["mapped_nonmetadata"]:
            runtime = "mapped-nonmetadata-files"
        elif native_references:
            runtime = "embedded-native-evidence"
        elif manifest_paths:
            runtime = "manifest-evidence-only"
        elif unit["evidence_files"]:
            runtime = "other-file-evidence-only"
        else:
            runtime = "unmapped-sbom-record"
        results.append({"unit": key, "raw_spdx_records": unit["records"], "runtime_evidence": runtime,
                        "license_signal": signal, "licenses": licenses,
                        "manifest_paths": sorted(manifest_paths),
                        "binary_evidence_paths": sorted(native_references),
                        "other_evidence_paths": sorted(unit["evidence_files"] - manifest_paths - native_references),
                        "native_paths": sorted(unit["native_members"]),
                        "mapped_nonmetadata_count": len(unit["mapped_nonmetadata"])})
    return results


def match_receipts(packages, dpkg_sources, receipt):
    if receipt.get("scope") != "partial-source-retrieval-receipts-not-approval":
        raise ValueError("Unknown source receipt scope")
    live = {x["unit"] for x in packages} | {f"deb-source:{name}@{ver}" for name, ver, _ in dpkg_sources}
    records = receipt["components"]
    return {"matched_retrieval_receipts": {key: records[key] for key in sorted(live & records.keys())},
            "unmatched_prior_receipts": sorted(records.keys() - live),
            "status": "not-cleared"}


def read_identity(path):
    scope = dict(l.split("=", 1) for l in path.read_text().splitlines())
    if not re.fullmatch("sha256:[0-9a-f]{64}", scope.get("image_config_id", "")):
        raise ValueError("Expected exact Docker config ID")
    if not re.fullmatch("[0-9a-f]{40}", scope.get("revision", "")):
        raise ValueError("Expected exact Git revision")
    return scope


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("inventory", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--receipts", type=Path, required=True)
    a = p.parse_args()
    a.out.mkdir(parents=False, exist_ok=False)
    image = read_identity(a.inventory / "identity.txt")
    native = json.loads((a.inventory / "native-files.json").read_text())
    if native["identity"] != image:
        raise ValueError("Native evidence belongs to another image")
    data = json.loads((a.inventory / "runtime.spdx.json").read_text())
    packages = collect(data, native["files"])
    dpkg_sources = list(source_rows(a.inventory / "debian-binary-source.tsv"))
    receipts = match_receipts(packages, dpkg_sources, json.loads(a.receipts.read_text()))
    with (a.inventory / "runtime.spdx.json").open("rb") as src:
        stamp = {"image": image, "spdx_sha256": hashlib.file_digest(src, "sha256").hexdigest()}
    directly_mapped = {path for x in packages if x["runtime_evidence"] != "aggregate-image-scope"
                       for path in x["native_paths"]}
    result = {**stamp, "status": "not-cleared",
              "summary": {"raw_spdx_records": len(data["packages"]), "unique_runtime_units": len(packages),
                          "duplicate_records": len(data["packages"])-len(packages),
                          "deb_source_units": len(dpkg_sources), "native_files_scanned": len(native["files"]),
                          "matching_partial_receipts": len(receipts["matched_retrieval_receipts"]),
                          "native_files_mapped_outside_image_aggregate": len(directly_mapped),
                          "native_files_without_direct_package_mapping": sum(
                              1 for r in native["files"] if r["path"].lstrip("/") not in directly_mapped),
                          "runtime_evidence": Counter(x["runtime_evidence"] for x in packages),
                          "license_signals": Counter(x["license_signal"] for x in packages)},
              "limits": [
                  "Unmapped/manifest-only does not mean unused, absent or exempt from conditions.",
                  "An embedded-native-evidence record points at a host binary; it is not a separate verified executable or a clearance.",
                  "Native scan covers selected accessible runtime directories and named extensions, not nested bundles.",
                  "No archive/relinking coverage or distribution clearance is asserted."
              ]}
    (a.out / "summary.json").write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")
    (a.out / "receipt-matches.json").write_text(json.dumps(receipts, sort_keys=True, indent=2)+"\n")
    (a.out / "packages.json").write_text(json.dumps(packages, sort_keys=True, indent=2)+"\n")
    print(json.dumps(result["summary"], sort_keys=True))


if __name__ == "__main__":
    main()

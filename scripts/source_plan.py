"""Read-only exact-image source-coverage planner. It never contacts a registry or publishes."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import unquote

from inventory_sources import source_rows


HASH = re.compile(r"[0-9a-f]{64}")
RUNTIME_ID = re.compile(r"sha256:[0-9a-f]{64}")
RECIPROCAL = re.compile(r"\b(?:A?GPL|LGPL|MPL|EPL|CDDL|OSL|EUPL)(?:\b|-)", re.IGNORECASE)
PERMISSIVE = {
    "0BSD", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "CC0-1.0", "ISC",
    "MIT", "Python-2.0", "PSF-2.0", "Unlicense", "Zlib",
}
SPECIAL_DEB = {"wkhtmltox": "wkhtmltopdf/vendor-package"}


def canonical_sha(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=True, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def usage_candidate(spdx):
    if RECIPROCAL.search(spdx):
        return "source-candidate"
    # Ambiguous/compound expressions and license references remain for review.
    if spdx in PERMISSIVE:
        return "notice-candidate"
    return "review-required"


def identity(path):
    fields = dict(line.split("=", 1) for line in path.read_text().splitlines())
    if not RUNTIME_ID.fullmatch(fields.get("image_config_id", "")):
        raise ValueError("Missing exact Docker image config ID")
    if not re.fullmatch("[0-9a-f]{40}", fields.get("revision", "")):
        raise ValueError("Missing exact source revision")
    return fields


def runtime_units(inventory):
    units = {}
    for name, ver, url in source_rows(inventory / "debian-binary-source.tsv"):
        provider = SPECIAL_DEB.get(name, "debian-snapshot")
        scope = {"kind": provider, "name": name, "version": ver,
                 "candidate": "source-candidate" if name in SPECIAL_DEB else "review-required"}
        if provider == "debian-snapshot":
            scope["lookup"] = url
        units[f"{provider}:{name}@{ver}"] = scope
    # SPDX provides supplementary evidence for things found outside dpkg as well.
    data = json.loads((inventory / "runtime.spdx.json").read_text())
    for item in data["packages"]:
        version = item.get("versionInfo") or "UNKNOWN"
        name = item["name"]
        purls = sorted({x["referenceLocator"] for x in item.get("externalRefs", [])
                        if x.get("referenceType") == "purl"})
        license_id = item.get("licenseConcluded") or item.get("licenseDeclared") or "NOASSERTION"
        if license_id in {"NOASSERTION", "NONE"}:
            license_id = item.get("licenseDeclared") or "NOASSERTION"
        key = purls[0] if purls else f"spdx:{name}@{version}"
        # Native distro packages are tracked at exact source-package granularity above.
        if key.startswith("pkg:deb/"):
            continue
        scope = {
            "kind": "spdx-runtime", "name": name, "version": version,
            "candidate": usage_candidate(license_id), "licenses": [license_id],
        }
        if key in units:
            scope["licenses"] = sorted(set(scope["licenses"]) | set(units[key]["licenses"]))
            scope["candidate"] = usage_candidate(" AND ".join(scope["licenses"]))
        units[key] = scope
    return dict(sorted(units.items()))


def require_file(root, desc):
    name, sha = desc.get("file", ""), desc.get("sha256", "")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,160}", name) or not HASH.fullmatch(sha):
        raise ValueError("Invalid evidence filename or SHA-256")
    p = root / name
    if p.is_symlink() or not p.is_file():
        raise ValueError(f"Missing ordinary evidence file: {name}")
    with p.open("rb") as fd:
        if hashlib.file_digest(fd, "sha256").hexdigest() != sha:
            raise ValueError(f"Evidence changed: {name}")
    return name


def plan(inventory, policy, evidence_root):
    docker_id = identity(inventory / "identity.txt")
    units = runtime_units(inventory)
    fingerprint = canonical_sha(units)
    decisions = policy.get("components", {})
    pending = list(sorted(set(units) - set(decisions)))
    unexpected = list(sorted(set(decisions) - set(units)))
    declared = policy.get("runtime_manifest_sha256", "")
    same_inventory = declared == fingerprint
    complete = (policy.get("status") == "reviewed" and same_inventory and
                policy.get("extra_native_files_reviewed") is True and not pending and not unexpected)
    verified_files = set()
    # A partial catalog can aid review but cannot make output ready.
    if complete:
        for key, decision in decisions.items():
            if not isinstance(decision.get("notice"), dict):
                raise ValueError(f"No accompanying notice for {key}")
            verified_files.add(require_file(evidence_root, decision["notice"]))
            disposition = decision.get("disposition")
            if disposition == "source-required":
                if not decision.get("corresponding_source"):
                    raise ValueError(f"No source material for {key}")
                for src in decision["corresponding_source"]:
                    verified_files.add(require_file(evidence_root, src))
            elif disposition == "notice-only":
                if units[key]["candidate"] == "source-candidate":
                    raise ValueError(f"A reciprocal source candidate cannot be downgraded to notice-only: {key}")
                if units[key]["candidate"] == "review-required" and not decision.get("reason_reviewed"):
                    raise ValueError(f"Unresolved coverage cannot be treated as notice-only: {key}")
            else:
                raise ValueError(f"Unknown disposition for {key}")
    return {"status": "verified-materials" if complete else "blocked",
            "identity": docker_id, "runtime_manifest_sha256": fingerprint,
            "unreviewed_units": pending, "unexpected_units_in_manifest": unexpected,
            "runtime_units": units, "verified_materials": sorted(verified_files)}

def publication_sequence(plan_output, *, image_id, revision, preview_tag):
    """Describe writes without doing them. Any real promoter must preserve this order."""
    if plan_output["status"] != "verified-materials":
        raise ValueError("Cannot form release plan while corresponding source materials are blocked")
    if plan_output["identity"] != {"image_config_id": image_id, "revision": revision}:
        raise ValueError("A different image cannot inherit this source decision")
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+-dev\.[1-9][0-9]*", preview_tag):
        raise ValueError("Not an exact preview tag")
    return [
        {"action": "upload-source-first", "public_release": preview_tag,
         "image_binding": image_id, "materials": plan_output["verified_materials"]},
        {"action": "verify-anonymous-source-archive-and-sha256", "public_release": preview_tag},
        {"action": "recheck-tested-local-image-id", "image_id": image_id},
        {"action": "push-single-amd64-manifest", "image_id": image_id,
         "destination": f"ghcr.io/teenkode/frappeotkrytie:{preview_tag}"},
        {"action": "verify-image-config-id-and-anonymous-pull", "image_id": image_id},
    ]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("inventory", type=Path)
    p.add_argument("policy", type=Path)
    p.add_argument("--materials", type=Path, required=True)
    p.add_argument("--require-complete", action="store_true")
    a = p.parse_args()
    plan_output = plan(a.inventory, json.loads(a.policy.read_text()), a.materials)
    print(json.dumps(plan_output, indent=2, sort_keys=True))
    if a.require_complete and plan_output["status"] != "verified-materials":
        raise SystemExit(2)

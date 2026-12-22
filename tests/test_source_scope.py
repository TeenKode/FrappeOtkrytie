from io import BytesIO
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from scripts.native_files import classify_byte_prefix
from scripts.source_scope import collect, match_receipts


class SourceScopeTests(unittest.TestCase):
    def test_nested_module_is_not_attributed_to_parent(self):
        fixtures = [
            {"SPDXID": "F1", "fileName": "/app/node_modules/parent/package.json"},
            {"SPDXID": "F2", "fileName": "/app/node_modules/parent/node_modules/child/package.json"},
        ]
        def package(ident, name, license_id="NOASSERTION"):
            return {"SPDXID": ident, "name": name, "licenseDeclared": license_id,
                    "externalRefs": [{"referenceType": "purl", "referenceLocator": f"pkg:npm/{name}@1"}]}
        def evidence(package_id, file_id):
            return {"spdxElementId": package_id, "relatedSpdxElement": file_id,
                    "relationshipType": "OTHER", "comment": "evident-by: package manifest"}
        output = collect({
            "packages": [package("P1", "parent"), package("P2", "child", "LGPL-3.0-only"),
                         package("P3", "child", "LGPL-3.0-only")],
            "files": fixtures, "relationships": [evidence("P1", "F1"), evidence("P2", "F2"), evidence("P3", "F2")]
        }, [{"path": "/app/node_modules/parent/node_modules/child/bin.wasm", "kind": "wasm"}])
        rows = {r["unit"]: r for r in output}
        self.assertEqual(rows["pkg:npm/parent@1"]["runtime_evidence"], "manifest-evidence-only")
        self.assertEqual(rows["pkg:npm/child@1"]["runtime_evidence"], "observed-native")
        self.assertEqual(rows["pkg:npm/child@1"]["raw_spdx_records"], 2)
        self.assertEqual(rows["pkg:npm/child@1"]["license_signal"], "reciprocal-term-observed")

    def test_no_direct_file_is_unmapped_not_exempt(self):
        rows = collect({"packages": [{"SPDXID": "p", "name": "orphan"}], "files": [],
                        "relationships": []}, [])
        self.assertEqual(rows[0]["runtime_evidence"], "unmapped-sbom-record")
        self.assertEqual(rows[0]["license_signal"], "unasserted")

    def test_native_scanner_marks_real_magic_not_only_extension(self):
        self.assertEqual(classify_byte_prefix(BytesIO(b"\x7fELF")), "ELF")
        self.assertEqual(classify_byte_prefix(BytesIO(b"\x00asm")), "wasm")
        self.assertIsNone(classify_byte_prefix(BytesIO(b".wasm text")))
        self.assertIsNone(classify_byte_prefix(BytesIO(b"MZ" + bytes(62))))
        self.assertEqual(classify_byte_prefix(BytesIO(b"MZ"+bytes(58)+(64).to_bytes(4,"little")+b"PE\0\0")), "PE")


    def test_receipts_bind_versions_without_claiming_clearance(self):
        matched = match_receipts([{"unit": "pkg:pypi/test@2"}], [("bash", "5.2", "unused")], {
            "scope": "partial-source-retrieval-receipts-not-approval",
            "components": {
                "pkg:pypi/test@1": {"evidence": "outdated"},
                "pkg:pypi/test@2": {"evidence": "retrieval only"},
                "deb-source:bash@5.2": {"evidence": "dsc checked"},
            },
        })
        self.assertEqual(matched["status"], "not-cleared")
        self.assertEqual(matched["unmatched_prior_receipts"], ["pkg:pypi/test@1"])
        self.assertEqual(set(matched["matched_retrieval_receipts"]), {"pkg:pypi/test@2", "deb-source:bash@5.2"})


    def test_vendor_shell_path_executes_under_nounset(self):
        root = Path(__file__).resolve().parents[1]
        with TemporaryDirectory() as td:
            staging = Path(td)
            utils = staging / "bin"
            utils.mkdir()
            fixtures = {
                "docker": """#!/bin/sh
case "$1" in
  create) echo 'fixture-cid' ;;
  cp) printf '%s' 'synthetic-not-vendor-bytes' > "$3" ;;
  run) echo '1:0.12.6.1-3.bookworm' ;;
  rm) exit 0 ;;
  *) exit 4 ;;
esac
""",
                "readelf": """#!/bin/sh
printf 'fixture (NEEDED) shared library [libc.so.6]\n'
""",
            }
            for exe, body in fixtures.items():
                path = utils / exe
                path.write_text(body)
                path.chmod(0o700)
            out = staging / "report"
            subprocess.run(
                ["bash", str(root / "scripts/vendor_qt_audit.sh"), "fixture:image", str(out)],
                cwd=root, check=True, env={**os.environ, "PATH": f"{utils}{os.pathsep}{os.environ['PATH']}"},
            )
            report = dict(line.split("=", 1) for line in (out / "vendor-review.txt").read_text().splitlines())
            self.assertEqual(report["status"], "review-required")
            self.assertEqual(report["installed_vendor_version"], "1:0.12.6.1-3.bookworm")
            self.assertEqual(report["vendor_executable_sha256_matched"], "false")
            self.assertEqual(report["vendor_library_sha256_matched"], "false")
            self.assertEqual(report["dynamic_qt_dependency_observed"], "false")
            self.assertEqual(report["relinking_materials_reviewed"], "false")


    def test_oci_parent_and_embedded_evidence_do_not_become_owning_packages(self):
        doc = {"packages": [
                    {"name": "image", "SPDXID": "C", "externalRefs": [
                        {"referenceType": "purl", "referenceLocator": "pkg:oci/image@sha256:0"}]},
                    {"name": "embedded", "SPDXID": "P", "externalRefs": [
                        {"referenceType": "purl", "referenceLocator": "pkg:cargo/embedded@1.0"}]},
                    {"name": "nvm", "SPDXID": "N", "externalRefs": [
                        {"referenceType": "purl", "referenceLocator": "pkg:npm/nvm@1"}]},
                ], "files": [{"SPDXID": "F", "fileName": "/usr/local/bin/uv"},
                             {"SPDXID": "M", "fileName": "/home/frappe/.nvm/package.json"}],
                "relationships": [
                    {"relationshipType": "CONTAINS", "spdxElementId": "C", "relatedSpdxElement": "F"},
                    {"relationshipType": "OTHER", "comment": "evident-by: binary",
                     "spdxElementId": "P", "relatedSpdxElement": "F"},
                    {"relationshipType": "OTHER", "comment": "evident-by: metadata",
                     "spdxElementId": "N", "relatedSpdxElement": "M"},
                ]}
        packages = collect(doc, [{"path": "/usr/local/bin/uv", "kind": "ELF"},
                                 {"path": "/home/frappe/.nvm/versions/node/v1/bin/node", "kind": "ELF"}])
        by_name = {r["unit"]: r for r in packages}
        self.assertEqual(by_name["pkg:oci/image@sha256:0"]["runtime_evidence"], "aggregate-image-scope")
        self.assertEqual(by_name["pkg:cargo/embedded@1.0"]["runtime_evidence"], "embedded-native-evidence")
        self.assertEqual(by_name["pkg:cargo/embedded@1.0"]["native_paths"], [])
        self.assertEqual(by_name["pkg:npm/nvm@1"]["runtime_evidence"], "manifest-evidence-only")

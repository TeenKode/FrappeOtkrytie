from io import BytesIO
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

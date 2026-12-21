import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from source_plan import plan, publication_sequence, usage_candidate


class SourcePlanTests(unittest.TestCase):
    def fixture(self, d):
        root = Path(d)
        (root / "identity.txt").write_text(f"image_config_id=sha256:{'a' * 64}\nrevision={'b' * 40}\n")
        (root / "debian-binary-source.tsv").write_text(
            "wkhtmltox\t1:0.12.6.1-3.bookworm\twkhtmltox\t1:0.12.6.1-3.bookworm\n")
        (root / "runtime.spdx.json").write_text(json.dumps({"packages": [{
            "name": "permissive", "versionInfo": "1.2.3", "licenseDeclared": "MIT",
            "externalRefs": [{"referenceType": "purl", "referenceLocator": "pkg:pypi/permissive@1.2.3"}],
        }]}))
        return root

    def test_wkhtmltox_is_not_looked_up_as_debian_source(self):
        with TemporaryDirectory() as d:
            r = self.fixture(d)
            p = plan(r, {"status": "blocked"}, r)
            self.assertEqual(p["status"], "blocked")
            self.assertTrue(any(k.startswith("wkhtmltopdf/vendor-package:wkhtmltox@") for k in p["unreviewed_units"]))
            self.assertEqual(p["runtime_units"]["pkg:pypi/permissive@1.2.3"]["candidate"], "notice-candidate")
            self.assertEqual(usage_candidate("GPL-3.0-only"), "source-candidate")
            self.assertEqual(usage_candidate("MIT AND LicenseRef-Custom"), "review-required")

    def test_complete_candidate_verifies_content_without_network(self):
        with TemporaryDirectory() as d:
            r = self.fixture(d)
            metadata = plan(r, {"status": "blocked"}, r)
            (r / "vendor-source.tar.gz").write_bytes(b"example synthetic archive bytes")
            (r / "notices.txt").write_text("example approved notices")
            def info(name):
                return {"file": name, "sha256": hashlib.sha256((r / name).read_bytes()).hexdigest()}
            p = {"status": "reviewed", "runtime_manifest_sha256": metadata["runtime_manifest_sha256"],
                 "extra_native_files_reviewed": True, "components": {
                     k: {"disposition": "source-required" if "wkhtml" in k else "notice-only",
                         "notice": info("notices.txt"), "corresponding_source": [info("vendor-source.tar.gz")]}
                     for k in metadata["runtime_units"]}}
            frozen = plan(r, p, r)
            self.assertEqual(frozen["status"], "verified-materials")
            preview = publication_sequence(frozen, image_id="sha256:" + "a" * 64,
                                           revision="b" * 40, preview_tag="v0.1.0-dev.1")
            self.assertEqual([step["action"] for step in preview],
                             ["upload-source-first", "verify-anonymous-source-archive-and-sha256",
                              "recheck-tested-local-image-id", "push-single-amd64-manifest",
                              "verify-image-config-id-and-anonymous-pull"])
            with self.assertRaisesRegex(ValueError, "different image"):
                publication_sequence(frozen, image_id="sha256:" + "d" * 64, revision="b" * 40,
                                     preview_tag="v0.1.0-dev.1")
            (r / "vendor-source.tar.gz").write_bytes(b"modified")
            with self.assertRaisesRegex(ValueError, "changed"):
                plan(r, p, r)
            p["runtime_manifest_sha256"] = "c" * 64
            self.assertEqual(plan(r, p, r)["status"], "blocked")

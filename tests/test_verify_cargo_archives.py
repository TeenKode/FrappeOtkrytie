import hashlib
import io
import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.pack_verified_uv_sources import pack
from scripts.verify_cargo_archives import registry_location, verify_ledger, verify_unit


class VerifyCargoArchiveTests(unittest.TestCase):
    def test_offline_archive_checks_licenses_and_bundle_sources(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            name, ver = "sample", "1.2.3+meta"
            workspace = root / "workspace.tar.gz"
            workspace.write_bytes(b"exact synthetic workspace")
            source = root / f"{name}-{ver}.crate"
            with tarfile.open(source, "w:gz") as archive:
                for rel, value in {
                    "Cargo.toml": '[package]\nname="sample"\nversion="1.2.3+meta"\nlicense="MPL-2.0"\n',
                    "MPL-2.0.txt": "license fixture",
                }.items():
                    data = value.encode()
                    member = tarfile.TarInfo(f"{name}-{ver}/{rel}")
                    member.size = len(data)
                    archive.addfile(member, io.BytesIO(data))
            def sha(path):
                return hashlib.sha256(path.read_bytes()).hexdigest()
            ledger = {"image": {"image_config_id": "synthetic"}, "binary_path": "/bin/sample",
                      "source_archive_sha256": sha(workspace), "resolved": {
                          f"{name}@{ver}": {"kind": "registry-source-addressed", "archive": registry_location(name, ver),
                                           "crate_sha256": sha(source)}}}
            with patch("scripts.verify_cargo_archives.urlopen", side_effect=AssertionError("network in offline mode")):
                report = verify_ledger(ledger, root, offline=True, workers=1)
                self.assertEqual(report["status"], "not-cleared")
                self.assertEqual(report["archive_verification"], "complete")
                self.assertIn("MPL-2.0.txt", report["records"][0]["attribution_files"])
                receipt = root / "receipt.json"
                receipt.write_text(json.dumps(report))
                one, two = root / "one.tar.gz", root / "two.tar.gz"
                pack(receipt, workspace, root, one)
                pack(receipt, workspace, root, two)
                self.assertEqual(one.read_bytes(), two.read_bytes())
                self.assertEqual(one.stat().st_mode & 0o777, 0o600)
                with tarfile.open(one) as bundle:
                    status = bundle.extractfile("evidence/STATUS.txt").read()
                    self.assertIn(b"may contain pregenerated objects", status)
                    self.assertIn(b"not a Frappe image", status)
                source.write_bytes(b"tampered")
                self.assertEqual(verify_ledger(ledger, root, offline=True, workers=1)["verified_archives"], 0)
                with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
                    pack(receipt, workspace, root, root / "should-not-appear.tar.gz")
                self.assertFalse((root / "should-not-appear.tar.gz").exists())

    def test_refuses_unrelated_archive_origin(self):
        with TemporaryDirectory() as d:
            row = verify_unit(("name@1.0", {"archive": "https://untrusted.invalid/not-a-crate",
                                            "crate_sha256": "f"*64}), Path(d), False)
            self.assertEqual(row["verdict"], "unresolved")

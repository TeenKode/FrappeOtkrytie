import hashlib
import io
import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest

from scripts.embedded_cargo_review import inspect


class EmbeddedCargoReviewTests(unittest.TestCase):
    def test_archive_pin_workspace_and_registry_match_and_review_remains_open(self):
        with TemporaryDirectory() as d:
            d = Path(d)
            (d / "summary.json").write_text('{"image":{"image_config_id":"synthetic"}}')
            (d / "packages.json").write_text(json.dumps([
                {"unit": "pkg:cargo/work@1.2.3", "binary_evidence_paths": ["usr/local/bin/uv"]},
                {"unit": "pkg:cargo/contrib@3.4.5%2Bmeta", "binary_evidence_paths": ["usr/local/bin/uv"]},
                {"unit": "pkg:cargo/missing@0.1.0", "binary_evidence_paths": ["usr/local/bin/uv"]},
            ]))
            source = d / "source.tar.gz"
            with tarfile.open(source, "w:gz") as archive:
                docs = {
                    "Cargo.toml": '[workspace.package]\nversion="1.2.3"\n',
                    "uv-work/Cargo.toml": '[package]\nname="work"\nversion.workspace = true\n',
                    "Cargo.lock": '''[[package]]
name = "work"
version = "1.2.3"
[[package]]
name = "contrib"
version = "3.4.5+meta"
source = "registry+https://github.com/rust-lang/crates.io-index"
checksum = "''' + "a" * 64 + '"\n',
                }
                for name, blob in docs.items():
                    data = blob.encode()
                    member = tarfile.TarInfo("root/" + name)
                    member.size = len(data)
                    archive.addfile(member, io.BytesIO(data))
            checksum = hashlib.sha256(source.read_bytes()).hexdigest()
            output = inspect(d, source, checksum, "/usr/local/bin/uv")
            self.assertEqual(output["status"], "not-cleared")
            self.assertEqual(output["resolved"]["work@1.2.3"]["manifest"], "uv-work/Cargo.toml")
            self.assertEqual(output["resolved"]["contrib@3.4.5+meta"]["crate_sha256"], "a"*64)
            self.assertIn("%2Bmeta.crate", output["resolved"]["contrib@3.4.5+meta"]["archive"])
            self.assertIn("missing@0.1.0", output["unresolved"])
            with self.assertRaisesRegex(ValueError, "checksum"):
                inspect(d, source, "b"*64, "/usr/local/bin/uv")

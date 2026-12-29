"""Small signed-index fixtures. No package installation, network or root access."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import debian_sources as ds


class DebianSources(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.inv = root / "inventory"
        self.inv.mkdir()
        (self.inv / "identity.txt").write_text("image_config_id=sha256:" + "a"*64 + "\nrevision=" + "b"*40 + "\n")
        (self.inv / "debian-copyright.tar.gz").write_bytes(b"fixture notices")
        self.table = self.inv / "debian-binary-source.tsv"
        self.table.write_text("demo-bin\t1:2.0-1+b1\tdemo\t1:2.0-1\ndemo-dev\t1:2.0-1\tdemo\t1:2.0-1\n")
        self.bundle = root / "bundle"
        self.files = self.bundle / "sources"
        self.lock = root / "pins.tsv"
        self.payload = b"synthetic data"
        self.filename = "demo_2.0.orig.tar.gz"
        self.dsc = "demo_2.0-1.dsc"
        self.entry = f" {hashlib.sha256(self.payload).hexdigest()} {len(self.payload)} {self.filename}\n"
        self.text = ("-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA512\n\n"
                     "Format: 3.0 (quilt)\nSource: demo\nVersion: 1:2.0-1\nChecksums-Sha256:\n"
                     + self.entry + "\n-----BEGIN PGP SIGNATURE-----\nVersion: GnuPG v2\n")
        self.pin(self.text)

    def pin(self, text):
        sha = hashlib.sha256(text.encode()).hexdigest()
        self.lock.write_text(f"{ds.HEADER}\ndemo\t1:2.0-1\t{sha}\n")

    def download(self, wanted, destination):
        self.assertEqual(wanted, {("demo", "1:2.0-1")})
        (destination / self.filename).write_bytes(self.payload)
        (destination / self.dsc).write_text(self.text)

    def fetch(self, action="fetch"):
        with patch.object(ds, "download", self.download):
            return ds.run(action, self.inv, self.bundle, lock=self.lock)

    def verify(self):
        return ds.run("verify", self.inv, self.bundle, lock=self.lock)

    def test_fetch_and_offline_review_use_source_version_including_epoch(self):
        result = self.fetch()
        self.assertEqual(result["status"], "not-cleared")
        self.assertEqual((result["debian_sources"], result["files"]), (1, 2))
        self.assertTrue(result["verified"])
        with patch.object(ds, "download", side_effect=AssertionError):
            self.assertEqual(result, self.verify())
        with self.assertRaises(FileExistsError):
            self.fetch()

    def test_missing_pin_is_visible_and_fetch_stops_before_network(self):
        self.table.write_text("other\t3\tother\t3\n")
        with patch.object(ds, "download", side_effect=AssertionError):
            plan = ds.run("plan", self.inv, lock=self.lock)
            self.assertFalse(plan["verified"])
            self.assertEqual(plan["unlocked"], [("other", "3")])
            with self.assertRaisesRegex(ValueError, "Missing reviewed"):
                ds.run("fetch", self.inv, self.bundle, lock=self.lock)
        self.assertFalse(self.bundle.exists())

    def test_proposal_never_overwrites_approved_hash_or_marks_verified(self):
        self.pin("another descriptor")
        before = self.lock.read_bytes()
        result = self.fetch("propose")
        self.assertFalse(result["verified"])
        self.assertTrue((self.bundle / "proposed.tsv").is_file())
        self.assertEqual(before, self.lock.read_bytes())
        with self.assertRaisesRegex(ValueError, "descriptor"):
            self.verify()

    def test_wrong_image_binary_mapping_or_notices(self):
        self.fetch()
        for filename in ds.EVIDENCE:
            with self.subTest(filename=filename):
                file = self.bundle / filename
                original = file.read_bytes()
                file.write_bytes(original + b"x")
                with self.assertRaisesRegex(ValueError, "different inventory"):
                    self.verify()
                file.write_bytes(original)

    def test_missing_added_corrupt_symlink_or_changed_descriptor(self):
        self.fetch()
        file = self.files / self.filename
        for data in (b"X"*len(self.payload), self.payload + b"x"):
            file.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "bytes differ"):
                self.verify()
        file.unlink()
        with self.assertRaisesRegex(ValueError, "Missing or unexpected"):
            self.verify()
        outside = self.bundle / self.filename
        outside.write_bytes(self.payload)
        file.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "regular file"):
            self.verify()
        file.unlink()
        file.write_bytes(self.payload)
        extra = self.files / "other"
        extra.write_bytes(b"untracked")
        with self.assertRaisesRegex(ValueError, "Missing or unexpected"):
            self.verify()
        extra.unlink()
        (self.files / self.dsc).write_text(self.text + "extra")
        with self.assertRaisesRegex(ValueError, "descriptor"):
            self.verify()

    def test_invalid_descriptor_even_when_digest_matches(self):
        self.fetch()
        for old, new in (("Source: demo", "Source: other"), ("Version: 1:", "Version: "),
                         ("Checksums-Sha256:", "Checksums-Sha1:"), (self.entry, self.entry * 2),
                         (self.filename, "../outside"), (self.filename, self.dsc)):
            with self.subTest(new=new):
                text = self.text.replace(old, new)
                self.pin(text)
                (self.files / self.dsc).write_text(text)
                with self.assertRaises(ValueError):
                    self.verify()

    def test_vendor_requires_separate_matching_evidence(self):
        vendor, version = ds.VENDOR
        with self.table.open("a") as out:
            out.write(f"{vendor}\t{version}\t{vendor}\t{version}\n")
        report = self.inv / "vendor-qt/vendor-review.txt"
        report.parent.mkdir()
        report.write_text("installed_vendor_version=other\n")
        with self.assertRaisesRegex(ValueError, "Vendor review"):
            self.fetch()
        report.write_text(f"installed_vendor_version={version}\n")
        self.assertEqual(self.fetch()["vendor_review_required"], [ds.VENDOR])
        self.table.write_text(self.table.read_text().replace(version, "2.0"))
        self.assertEqual(ds.run("plan", self.inv, lock=self.lock)["unlocked"], [(vendor, "2.0")])

    def test_input_validation_and_exact_apt_commands(self):
        self.assertGreater(len(ds.read_pins(ds.PINS)), 0)
        with self.lock.open("a") as out:
            out.write("demo\t1:2.0-1\t" + "0"*64 + "\n")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            ds.read_pins(self.lock)
        for key in (("--config", "1"), ("demo", "1/other"), ("demo", "1=2")):
            with self.assertRaises(ValueError):
                ds.package(*key)
        with patch.object(ds.subprocess, "run") as apt:
            ds.download({("demo", "1:2.0-1")}, self.bundle)
        update, fetch = apt.call_args_list
        self.assertEqual(update.args[0][-1], "update")
        self.assertEqual(fetch.args[0][-4:], ["--only-source", "--download-only", "source", "demo=1:2.0-1"])
        self.assertTrue(all(call.kwargs["check"] for call in apt.call_args_list))

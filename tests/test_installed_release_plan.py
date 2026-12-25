import json
from pathlib import Path
import subprocess
import sys
import unittest

from scripts.installed_release_plan import previous_release


class InstalledReleasePlanTests(unittest.TestCase):
    def test_preserve_previous_install_fixture(self):
        record = previous_release("0.1.0.dev2")
        self.assertEqual(record["tag"], "app-v0.1.0-dev.1")
        self.assertEqual(record["source_revision"], "465ec7a97960112ea3d84f97c14aa71040831543")
        self.assertEqual(record["wheel_sha256"], "b4dc1cfa98c94fc95c54cad8b5295fb06dfae9d2d5f9b27a2df10d18c10c01d5")

    def test_dev3_fixture_pins_published_dev2_bytes(self):
        record = {
            "candidate_version": "0.1.0.dev3",
            "previous_version": "0.1.0.dev2",
            "tag": "app-v0.1.0-dev.2",
            "source_revision": "84c93dd4b2f06a7da1904b062c5138862ce4f0b9",
            "wheel": "otkrytie-0.1.0.dev2-py3-none-any.whl",
            "wheel_sha256": "5c49012ebb5a0afc1a2b11c49e9b89941ec7ab5025a6f646f8da35b8486b081b",
        }
        self.assertEqual(previous_release("0.1.0.dev3"), record)
        helper = Path(__file__).resolve().parents[1] / "scripts" / "installed_release_plan.py"
        output = subprocess.check_output([sys.executable, str(helper), "0.1.0.dev3"], text=True)
        self.assertEqual(json.loads(output), record)

    def test_dev4_fixture_pins_both_public_dev3_package_files(self):
        expected = {
            "candidate_version": "0.1.0.dev4",
            "previous_version": "0.1.0.dev3",
            "tag": "app-v0.1.0-dev.3",
            "source_revision": "3a3221caf5ec2ee700d2ec531ac51c7524c98402",
            "wheel": "otkrytie-0.1.0.dev3-py3-none-any.whl",
            "wheel_sha256": "b4d7ac6e4e488354a04f85352019873e7fa22de63b46c37e30a5901cbeb74728",
            "source_archive": "otkrytie-0.1.0.dev3.tar.gz",
            "source_archive_sha256": "41f7d65222083095d5d7e02cd7e6b4c44bdc0a3a6915db084ff1cc038e3d8fee",
        }
        self.assertEqual(previous_release("0.1.0.dev4"), expected)
        helper = Path(__file__).resolve().parents[1] / "scripts" / "installed_release_plan.py"
        output = subprocess.check_output([sys.executable, str(helper), "0.1.0.dev4"], text=True)
        self.assertEqual(json.loads(output), expected)

    def test_dev5_fixture_pins_both_public_dev4_package_files(self):
        expected = {
            "candidate_version": "0.1.0.dev5",
            "previous_version": "0.1.0.dev4",
            "tag": "app-v0.1.0-dev.4",
            "source_revision": "2109a99826ea5eb22dd787e3509dc8c4b2a733b5",
            "wheel": "otkrytie-0.1.0.dev4-py3-none-any.whl",
            "wheel_sha256": "573751fbd87bd297a58325c01ba05392da19c17ea3e9367a8280ac019b4e139a",
            "source_archive": "otkrytie-0.1.0.dev4.tar.gz",
            "source_archive_sha256": "814c7505bf3006dae3a6c838504f7a20b09c14b2475b60e76329044a0ccaa1fe",
        }
        self.assertEqual(previous_release("0.1.0.dev5"), expected)
        helper = Path(__file__).resolve().parents[1] / "scripts" / "installed_release_plan.py"
        output = subprocess.check_output([sys.executable, str(helper), "0.1.0.dev5"], text=True)
        self.assertEqual(json.loads(output), expected)

    def test_dev6_fixture_pins_both_public_dev5_package_files(self):
        expected = {
            "candidate_version": "0.1.0.dev6",
            "previous_version": "0.1.0.dev5",
            "tag": "app-v0.1.0-dev.5",
            "source_revision": "c7981179d56f1eb3f5b3730c12c0384cb96ab254",
            "wheel": "otkrytie-0.1.0.dev5-py3-none-any.whl",
            "wheel_sha256": "c6a9d5f7921cb2cfb77a5d0d909d578fc076e4e754da92cb2013a8ab16ae20e3",
            "source_archive": "otkrytie-0.1.0.dev5.tar.gz",
            "source_archive_sha256": "f87857c0cbb90b6fab3e14af3a16c22df57a31f5a278de91ed0e2324aad5868c",
        }
        self.assertEqual(previous_release("0.1.0.dev6"), expected)
        helper = Path(__file__).resolve().parents[1] / "scripts" / "installed_release_plan.py"
        output = subprocess.check_output([sys.executable, str(helper), "0.1.0.dev6"], text=True)
        self.assertEqual(json.loads(output), expected)

    def test_dev7_fixture_pins_both_public_dev6_package_files(self):
        expected = {
            "candidate_version": "0.1.0.dev7",
            "previous_version": "0.1.0.dev6",
            "tag": "app-v0.1.0-dev.6",
            "source_revision": "ab863d0ce4c2c0e5cbf36ef9173bed1a0a6ca2ac",
            "wheel": "otkrytie-0.1.0.dev6-py3-none-any.whl",
            "wheel_sha256": "eab2f139f4144cb987cfcb2bac980ed3d223fba0166cc3d552479fc494c3e3c6",
            "source_archive": "otkrytie-0.1.0.dev6.tar.gz",
            "source_archive_sha256": "0fcc25e33f8c5a4e2ad33a8b1419da83ba8974a1bb69e5edd60a32b13945495c",
        }
        self.assertEqual(previous_release("0.1.0.dev7"), expected)
        helper = Path(__file__).resolve().parents[1] / "scripts" / "installed_release_plan.py"
        output = subprocess.check_output([sys.executable, str(helper), "0.1.0.dev7"], text=True)
        self.assertEqual(json.loads(output), expected)

    def test_dev8_fixture_pins_both_public_dev7_package_files(self):
        expected = {
            "candidate_version": "0.1.0.dev8",
            "previous_version": "0.1.0.dev7",
            "tag": "app-v0.1.0-dev.7",
            "source_revision": "9d009bce31208b969a937208d8e5215c71687940",
            "wheel": "otkrytie-0.1.0.dev7-py3-none-any.whl",
            "wheel_sha256": "6aed7bf2b249dff976a6de3ee9c43e904caa9e65709da9d543b4d6c70a21fcbd",
            "source_archive": "otkrytie-0.1.0.dev7.tar.gz",
            "source_archive_sha256": "a45d1df997121030e835e9be8cc7dcec5de36c291a0be71d01704806b9bf63f8",
        }
        self.assertEqual(previous_release("0.1.0.dev8"), expected)
        helper = Path(__file__).resolve().parents[1] / "scripts" / "installed_release_plan.py"
        output = subprocess.check_output([sys.executable, str(helper), "0.1.0.dev8"], text=True)
        self.assertEqual(json.loads(output), expected)

    def test_dev9_fixture_pins_all_public_dev8_package_files(self):
        expected = {
            "candidate_version": "0.1.0.dev9",
            "previous_version": "0.1.0.dev8",
            "tag": "app-v0.1.0-dev.8",
            "source_revision": "3cb2490749deefb2d47d517be7568e19b3893a5d",
            "wheel": "otkrytie-0.1.0.dev8-py3-none-any.whl",
            "wheel_sha256": "0f0039322755e917c408c4bdad2b99540770b5a568964fb69bb756f566f59070",
            "source_archive": "otkrytie-0.1.0.dev8.tar.gz",
            "source_archive_sha256": "d88664d3d198cff01e5b587ddf39547788144f2043ed2d56cacab707d305eff2",
            "checksum_manifest_sha256": "3a635dcd523bd897f90a27be3944d369d980661e146dfcc2b87a98ce37106470",
        }
        self.assertEqual(previous_release("0.1.0.dev9"), expected)
        helper = Path(__file__).resolve().parents[1] / "scripts" / "installed_release_plan.py"
        output = subprocess.check_output([sys.executable, str(helper), "0.1.0.dev9"], text=True)
        self.assertEqual(json.loads(output), expected)

    def test_dev10_fixture_pins_all_public_dev9_package_files(self):
        expected = {
            "candidate_version": "0.1.0.dev10",
            "previous_version": "0.1.0.dev9",
            "tag": "app-v0.1.0-dev.9",
            "source_revision": "c8cf3b1ff28f6910bd11ee7fd55ad8e76bd97c36",
            "wheel": "otkrytie-0.1.0.dev9-py3-none-any.whl",
            "wheel_sha256": "0be5927318fdaee683d95e10897e34b6980816e58c3cadefb0a9e7e4287f3b01",
            "source_archive": "otkrytie-0.1.0.dev9.tar.gz",
            "source_archive_sha256": "efeb7bb4f7c69e8f2f735f0ef4b3a5f71f6cf7024aa50ecbcbd7ab14c74082b6",
            "checksum_manifest_sha256": "914cbcb399b285301d78d3077f740d56b79fa7307d6edcafca48751accc7e024",
        }
        self.assertEqual(previous_release("0.1.0.dev10"), expected)
        helper = Path(__file__).resolve().parents[1] / "scripts" / "installed_release_plan.py"
        output = subprocess.check_output([sys.executable, str(helper), "0.1.0.dev10"], text=True)
        self.assertEqual(json.loads(output), expected)

    def test_unreviewed_versions_do_not_guess_predecessors(self):
        for candidate in ("", "0.1.0", "0.1.0.dev1", "0.1.0.dev11"):
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                previous_release(candidate)

"""Keep the previous localization bytes and app packaging contract intact."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from flit_core import buildapi
from otkrytie import hooks, __version__


ROOT = Path(__file__).resolve().parents[1]
MARKER = b"\n#. Otkrytie dev9 native school intake\n"
INTEGRITY_MARKER = b"\n#. Otkrytie dev11 read-only people integrity\n"
RELATIONSHIPS_MARKER = b"\n#. Otkrytie dev10 internal school relationships\n"
REGISTRY_NAVIGATION_MARKER = b"\n#. Otkrytie dev14 native registry navigation\n"
ENCODING_MARKER = b"\n#. Otkrytie dev16 encoding repair\n"
SHORTCUT_MARKER = b"\n#. Otkrytie registry shortcuts\n"
DRAFT_MARKER = b"\n#. Otkrytie draft enrollments\n"


class SchoolFoundationIntegration(unittest.TestCase):
    def test_dev8_catalogue_bytes_survive_and_hooks_match(self):
        data = (ROOT / "otkrytie/locale/ru.po").read_bytes()
        data, email = data.split(b"\n#. Otkrytie student email\n")
        self.assertEqual(email.count(b'msgid "'), 1)
        verified_dev21 = data.replace(("Project-Id-Version: Otkrytie "+__version__).encode(),
                                      b"Project-Id-Version: Otkrytie 0.1.0.dev21", 1)
        self.assertEqual(hashlib.sha256(verified_dev21).hexdigest(),
                         "dbdb5775575518723395a3e8822c63ef9db58f6d5d34f745d12e817fe39fef8d")
        data, rooms = data.split(b"\n#. Otkrytie school rooms\n")
        self.assertEqual(rooms.count(b'msgid "'), 7)
        verified_dev19 = data.replace(("Project-Id-Version: Otkrytie "+__version__).encode(),
                                      b"Project-Id-Version: Otkrytie 0.1.0.dev19", 1)
        self.assertEqual(hashlib.sha256(verified_dev19).hexdigest(),
                         "cd3e0342d68b7d0173e62fb97bb9864790aed9d0b29777b179addf1d37935519")
        data, drafts = data.split(DRAFT_MARKER)
        self.assertEqual(drafts.count(b'msgid "'), 1)
        verified_dev17 = data.replace(("Project-Id-Version: Otkrytie "+__version__).encode(),
                                      b"Project-Id-Version: Otkrytie 0.1.0.dev17", 1)
        self.assertEqual(hashlib.sha256(verified_dev17).hexdigest(),
                         "1a6687d6fd0815c90d4ec259c19f0a9be3d081a612f8156c6eac212b3aebc3e9")
        data, shortcuts = data.split(SHORTCUT_MARKER)
        self.assertEqual(len([line for line in shortcuts.splitlines() if line.startswith(b"msgid ")]), 8)
        verified_dev16 = data.replace(("Project-Id-Version: Otkrytie "+__version__).encode(),
                                      b"Project-Id-Version: Otkrytie 0.1.0.dev16", 1)
        self.assertEqual(hashlib.sha256(verified_dev16).hexdigest(),
                         "6bb573385915b8e78958189845347ef144425bdfbd3a2d4885a082c389913ef6")
        self.assertEqual(data.count(ENCODING_MARKER), 25)
        data, repair = data.split(ENCODING_MARKER, 1)
        self.assertEqual(len([line for line in repair.splitlines() if line.startswith(b"msgid ")]), 25)
        verified_dev15 = data.replace(("Project-Id-Version: Otkrytie "+__version__).encode(),
                                      b"Project-Id-Version: Otkrytie 0.1.0.dev15", 1)
        self.assertEqual(hashlib.sha256(verified_dev15).hexdigest(),
                         "203248bed679ab22dea649ed4344a69558755316e3c25864698d105ec51175be")
        self.assertEqual(data.count(REGISTRY_NAVIGATION_MARKER), 1)
        data, navigation = data.split(REGISTRY_NAVIGATION_MARKER)
        self.assertEqual(len([line for line in navigation.splitlines() if line.startswith(b"msgid ")]), 8)
        verified_dev13 = data.replace(("Project-Id-Version: Otkrytie "+__version__).encode(),
                                      b"Project-Id-Version: Otkrytie 0.1.0.dev13", 1)
        self.assertEqual(hashlib.sha256(verified_dev13).hexdigest(),
                         "27d4452ba6795187c92bef7530ad660df4230232e54f93c4000bf4d2d92b2e4c")
        self.assertEqual(data.count(INTEGRITY_MARKER), 1)
        data, integrity = data.split(INTEGRITY_MARKER)
        self.assertEqual(len([line for line in integrity.splitlines() if line.startswith(b"msgid ")]), 2)
        data = data.replace(("Project-Id-Version: Otkrytie "+__version__).encode(),
                            b"Project-Id-Version: Otkrytie 0.1.0.dev10", 1)
        self.assertEqual(data.count(RELATIONSHIPS_MARKER), 1)
        dev9, relationships = data.split(RELATIONSHIPS_MARKER)
        self.assertEqual(dev9.count(b"Project-Id-Version: Otkrytie 0.1.0.dev10"), 1)
        verified_dev9 = dev9.replace(b"Project-Id-Version: Otkrytie 0.1.0.dev10",
                                     b"Project-Id-Version: Otkrytie 0.1.0.dev9", 1)
        self.assertEqual(hashlib.sha256(verified_dev9).hexdigest(),
                         "ee81b2746f49fca542f9556d512ff56af6fbe5b8b9dd24bbf034bd2839ccce25")
        self.assertEqual(verified_dev9.count(MARKER), 1)
        prior, new = verified_dev9.split(MARKER)
        prior = prior.replace(b"Project-Id-Version: Otkrytie 0.1.0.dev9", b"Project-Id-Version: Otkrytie 0.1.0.dev8", 1)
        self.assertEqual(hashlib.sha256(prior).hexdigest(),
                         "6f651a036f7421afbff975438128883f12fdd38eb1ef40c0bca6b194171d8473")
        self.assertEqual(len([line for line in new.splitlines() if line.startswith(b"msgid ")]), 31)
        self.assertEqual(len([line for line in relationships.splitlines() if line.startswith(b"msgid ")]), 11)
        self.assertEqual(hooks.doc_events, {
            "Location": {
                "before_validate": "otkrytie.school_foundation.rooms.check_room",
                "on_trash": "otkrytie.school_foundation.rooms.protect_link",
                "before_rename": "otkrytie.school_foundation.rooms.protect_link",
            },
            "Student Group": {"before_validate": "otkrytie.school_foundation.relationships.check_class_teacher"},
            "Student": {"before_validate": "otkrytie.school_foundation.education.check_student"},
            "Education Settings": {"before_validate": "otkrytie.school_foundation.education.check_settings"},
        })
        self.assertEqual(hooks.before_uninstall, [
            "otkrytie.school_foundation.education.before_uninstall",
            "otkrytie.school_foundation.relationships.before_uninstall",
            "otkrytie.school_foundation.rooms.before_uninstall",
        ])
        self.assertFalse(hasattr(hooks, "after_install"))
        self.assertFalse(hasattr(hooks, "after_migrate"))

    def test_wheel_contains_new_runtime_modules(self):
        with TemporaryDirectory() as output:
            wheel = Path(output) / buildapi.build_wheel(output)
            with ZipFile(wheel) as archive:
                for module in ("__init__.py", "staff.py", "education.py", "education_restricted.py", "relationships.py",
                               "integrity.py", "import_csv.py", "family_import.py", "year_move.py", "year_move_review.py",
                               "year_move_history.py", "rooms.py"):
                    path = "otkrytie/school_foundation/" + module
                    self.assertEqual(archive.read(path), (ROOT / path).read_bytes())

import gettext
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

from babel.messages import mofile, pofile
from flit_core import buildapi
from scripts.prepare_build import LOCK, ROOT, once, render


class FoundationTests(unittest.TestCase):
    def test_wheel_contains_native_resources(self):
        with TemporaryDirectory() as d:
            wheel = Path(d, buildapi.build_wheel(d))
            with zipfile.ZipFile(wheel) as z:
                self.assertTrue({"otkrytie/hooks.py", "otkrytie/modules.txt", "otkrytie/patches.txt",
                                 "otkrytie/locale/ru.po", "otkrytie/otkrytie/__init__.py"} <= set(z.namelist()))
                self.assertEqual(z.read("otkrytie/modules.txt").decode().strip(), "Otkrytie")
                metadata = next(name for name in z.namelist() if name.endswith("/METADATA"))
                self.assertIn(b"License-Expression: GPL-3.0-only", z.read(metadata))
                license_path = next(name for name in z.namelist() if name.endswith("/licenses/LICENSE"))
                self.assertEqual(z.read(license_path), (ROOT / "LICENSE").read_bytes())

    def test_catalog_compiles_and_leaves_shared_hr_terms_alone(self):
        with (ROOT / "otkrytie/locale/ru.po").open("rb") as src:
            catalog = pofile.read_po(src, abort_invalid=True)
        from otkrytie import __version__
        self.assertIn(("Project-Id-Version", f"Otkrytie {__version__}"), catalog.mime_headers)
        self.assertEqual(str(catalog.locale), "ru")
        from scripts.locale_acceptance.literal_percent import errors
        self.assertEqual(list(errors(catalog)), [])
        self.assertFalse(any(m.fuzzy for m in catalog if m.id))
        self.assertGreaterEqual(len(catalog), 4)
        mo = io.BytesIO()
        mofile.write_mo(mo, catalog)
        ru = gettext.GNUTranslations(io.BytesIO(mo.getvalue()))
        self.assertEqual(ru.gettext("Student Email Address"), "Электронная почта обучающегося")
        self.assertEqual(ru.pgettext("Student", "Joining Date"), "Дата зачисления")
        self.assertEqual(ru.pgettext("Student", "Date of Leaving"), "Дата выбытия")
        self.assertEqual(ru.pgettext("Employee", "Joining Date"), "Joining Date")
        for shared in ("Joining Date", "Date of Leaving", "Employee", "Designation"):
            self.assertEqual(ru.gettext(shared), shared)

    def test_lock_versions_agree(self):
        import tomllib
        from otkrytie import hooks
        metadata = tomllib.loads((ROOT / "pyproject.toml").read_text())
        self.assertEqual(set(LOCK["apps"]), set(metadata["tool"]["bench"]["frappe-dependencies"]))
        self.assertEqual(["erpnext", "education", "hrms"], hooks.required_apps)
        self.assertEqual(hooks.app_name, metadata["project"]["name"])
        self.assertEqual(hooks.app_name, "otkrytie")
        for pin in LOCK["apps"].values():
            self.assertRegex(pin["tag"], r"^v16\.\d+\.\d+$")
            self.assertRegex(pin["commit"], r"^[0-9a-f]{40}$")
        for image in LOCK["images"].values():
            self.assertRegex(image, r"@sha256:[0-9a-f]{64}$")

    def test_upstream_drift_is_an_error(self):
        with self.assertRaises(ValueError):
            once("not our template", "expected hook", "new")
        with self.assertRaises(ValueError):
            once("hook hook", "hook", "new")
        with self.assertRaises(ValueError):
            render("not an official recipe", LOCK)


    def test_preview_gate_is_blocked_and_tags_are_explicit(self):
        from scripts.release_gate import tag_for, validate_approval
        from otkrytie import __version__
        self.assertEqual(tag_for("0.1.0.dev1"), "v0.1.0-dev.1")
        self.assertEqual(tag_for("0.1.0.dev2"), "v0.1.0-dev.2")
        self.assertRegex(tag_for(__version__), r"^v\d+\.\d+\.\d+-dev\.\d+$")
        with self.assertRaises(ValueError):
            tag_for("0.1.0")
        with self.assertRaises(ValueError):
            validate_approval({"status": "blocked"}, "a" * 40, tag_for(__version__), "a" * 40)
        t = tag_for(__version__)
        a = {"tag": t, "source_url":
             f"https://github.com/TeenKode/FrappeOtkrytie/releases/download/{t}/corresponding-source.tar.gz",
             "source_sha256": "a" * 64, "original_code_licensed": True,
             "complete_image_notices_reviewed": True, "durable_source_access_reviewed": True}
        record = {"status": "approved", "approval": a}
        with self.assertRaises(ValueError):
            validate_approval(record, "a" * 40, t, "b" * 40)
        self.assertEqual(validate_approval(record, "a" * 40, t, "a" * 40), a)
        a["complete_image_notices_reviewed"] = "true"
        with self.assertRaises(ValueError):
            validate_approval(record, "a" * 40, t, "a" * 40)


    def test_debian_source_index_deduplicates_exact_sources_and_versions(self):
        from scripts.inventory_sources import source_rows
        with TemporaryDirectory() as d:
            f = Path(d, "dpkg.tsv")
            f.write_text("liba:amd64\t1:2.3-4+b1\tpkg-a\t1:2.3-4\n"
                         "a-bin\t1:2.3-4+b1\tpkg-a\t1:2.3-4\n"
                         "other\t5.1\tother\t5.1\n")
            self.assertEqual(list(source_rows(f)), [
                ("other", "5.1", "https://snapshot.debian.org/package/other/5.1/"),
                ("pkg-a", "1:2.3-4", "https://snapshot.debian.org/package/pkg-a/1%3A2.3-4/"),
            ])
            f.write_text("unknown\t1\t\t\n")
            with self.assertRaises(ValueError):
                list(source_rows(f))

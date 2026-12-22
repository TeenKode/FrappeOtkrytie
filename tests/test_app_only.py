import os
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from scripts.build_app_package import build, version
from scripts.verify_app_overlay import evaluate


class AppOnlyTests(unittest.TestCase):
    def test_two_app_artifacts_reproducible_and_not_a_full_image(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            build(out / "one")
            build(out / "two")
            self.assertEqual(set(p.name for p in (out / "one").iterdir()),
                             {f"otkrytie-{version()}.tar.gz", f"otkrytie-{version()}-py3-none-any.whl", "SHA256SUMS"})
            for p in (out / "one").iterdir():
                with self.subTest(name=p.name):
                    self.assertEqual(p.read_bytes(), (out / "two" / p.name).read_bytes())
                    self.assertLess(os.stat(p).st_size, 1_000_000)
            with ZipFile(out / "one" / f"otkrytie-{version()}-py3-none-any.whl") as wheel:
                self.assertIn("otkrytie/locale/ru.po", wheel.namelist())
                metadata = next(name for name in wheel.namelist() if name.endswith(".dist-info/METADATA"))
                self.assertIn(f"Version: {version()}".encode(), wheel.read(metadata).splitlines())
                self.assertNotIn("frappe/__init__.py", wheel.namelist())

    def test_overlay_gate_keeps_base_layers_and_versions(self):
        upstream = [{"app": app, "version": "16.3", "commit": "abc", "branch": "none"}
                    for app in ("frappe", "erpnext", "education", "hrms")]
        new = upstream + [{"app": "otkrytie", "version": version()}]
        evaluate(upstream, new, [["base-a", "base-b"], ["base-a", "base-b", "app"]], version())
        with self.assertRaisesRegex(ValueError, "versions|version"):
            evaluate(upstream, [dict(new[0], version="17.0")] + new[1:],
                     [["base-a", "base-b"], ["base-a", "base-b", "app"]], version())
        with self.assertRaisesRegex(ValueError, "layers"):
            evaluate(upstream, new, [["base-a", "base-b"], ["other-base", "app"]], version())

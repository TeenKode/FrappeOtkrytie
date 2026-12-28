"""Exercise the native import harness guards without connecting to a site."""
import os
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import Mock, patch

from otkrytie import __version__


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
CASES = (("family_import_smoke.py", []), ("registry_start_smoke.py", ["ru-technical"]),
         ("year_move_smoke.py", []))
SITE = "school-smoke.localhost"


class ImportSmoke(unittest.TestCase):
    def invoke(self, script, args, expected, *, site=SITE, disposable="1"):
        modules = {key: Mock() for key in (
            "frappe", "frappe.core.doctype.data_import.data_import",
            "frappe.core.doctype.data_import.exporter", "otkrytie.school_foundation.education",
            "otkrytie.school_foundation.family_import", "otkrytie.school_foundation.registry_start",
            "frappe.utils", "frappe.utils.csvutils", "otkrytie.school_foundation.year_move",
        )}
        self.init = modules["frappe"].init
        self.init.side_effect = SystemExit("reached fixture")
        env = {"OTKRYTIE_DISPOSABLE_TEST": disposable, "SITES_PATH": "sites"}
        if expected is not None:
            env["OTKRYTIE_EXPECTED_VERSION"] = expected
        with patch.dict(sys.modules, modules), patch.dict(os.environ, env, clear=True), \
                patch.object(sys, "argv", [script, site, *args]), self.assertRaises(SystemExit) as exit_:
            runpy.run_path(str(SCRIPTS / script), run_name="__main__")
        return str(exit_.exception)

    def test_only_the_current_candidate_reaches_the_disposable_site(self):
        for script, args in CASES:
            with self.subTest(script=script):
                self.assertEqual(self.invoke(script, args, __version__), "reached fixture")
                self.init.assert_called_once_with(site=SITE, sites_path="sites")
                for wrong in (None, __version__ + ".other"):
                    self.invoke(script, args, wrong)
                    self.init.assert_not_called()
                self.invoke(script, args, __version__, site="another.localhost")
                self.init.assert_not_called()
                self.invoke(script, args, __version__, disposable="0")
                self.init.assert_not_called()

    def test_clean_site_runs_each_import_once_after_secretary_setup(self):
        smoke = (SCRIPTS / "smoke.sh").read_text().splitlines()
        previous = next(i for i, line in enumerate(smoke) if "secretary_fixture.py" in line)
        for script, args in CASES:
            command = " ".join(["run_import_smoke", script, *args])
            self.assertEqual(smoke.count(command), 1)
            self.assertGreater(smoke.index(command), previous)
            previous = smoke.index(command)

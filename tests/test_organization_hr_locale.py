import csv
import gettext
import io
import json
import unittest

from babel.messages import mofile, pofile
from scripts.frappe_admin_locale_inventory import BUSINESS_SNAPSHOT, COLUMNS, PO, ROOT, catalog_keys, format_tsv


class OrganizationHRLocaleTests(unittest.TestCase):
    def test_inventory_exhausts_local_catalog_and_only_company_crosses_app_boundaries(self):
        with BUSINESS_SNAPSHOT.open(encoding="utf-8", newline="") as f:
            reader = csv.reader(f, delimiter="\t")
            self.assertEqual(tuple(next(reader)), COLUMNS)
            rows = [tuple(row) for row in reader]
        scope = catalog_keys(profile="organization-hr")
        self.assertEqual(format_tsv(sorted(set(rows))), BUSINESS_SNAPSHOT.read_text())
        self.assertEqual({(matched_context, source) for _, _, _, source, _, matched_context, _ in rows}, scope.keys())
        outside = {(matched_context, src) for path, _, _, src, _, matched_context, _ in rows
                   if not path.startswith(("erpnext/", "hrms/"))}
        self.assertEqual(outside, {("", "Company")})
        for _, _, _, src, _, matched_context, ru in rows:
            self.assertEqual(scope[(matched_context, src)], ru)

    def test_company_and_native_contexts_are_consistent_in_ru_and_en(self):
        with PO.open("rb") as f:
            cat = pofile.read_po(f, abort_invalid=True)
        out = io.BytesIO()
        mofile.write_mo(out, cat)
        ru = gettext.GNUTranslations(io.BytesIO(out.getvalue()))
        en = gettext.NullTranslations()
        self.assertEqual(ru.gettext("Company"), "Организация")
        self.assertEqual(en.gettext("Company"), "Company")
        for context in ("Department", "Shift Assignment", "Fee Category Default", "Fee Structure"):
            self.assertEqual(ru.pgettext(context, "Company"), "Организация")
            self.assertEqual(en.pgettext(context, "Company"), "Company")
        self.assertEqual(ru.gettext("Academics User"), "Academics User")
        self.assertIsNone(cat.get("Department"))
        self.assertIsNone(cat.get("Employee"))
        status_help = ru.gettext("Status must be In Progress or Stuck")
        self.assertIn("In Progress", status_help)
        self.assertIn("Stuck", status_help)

    def test_exact_all_app_missing_metadata_delta(self):
        path = ROOT / "docs" / "localization"
        before = json.loads((path / "native-locale-frappe-admin.json").read_text())
        after = json.loads((path / "native-locale-organization-hr.json").read_text())
        self.assertEqual(before["revisions"], after["revisions"])
        self.assertEqual(before["visible_metadata_rows"], after["visible_metadata_rows"])
        for app, count in (("frappe", 0), ("erpnext", 154), ("hrms", 65), ("education", 1)):
            self.assertEqual(before["apps"][app]["visible_metadata"]["missing"]
                             - after["apps"][app]["visible_metadata"]["missing"], count)
        self.assertEqual(after["static_gates"]["visible_placeholder_mismatch"], 0)
        self.assertEqual(after["static_gates"]["visible_effective_catalog_conflict"], 0)


if __name__ == "__main__":
    unittest.main()

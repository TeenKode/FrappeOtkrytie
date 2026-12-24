import csv
import gettext
import io
import json
import re
import unittest

from babel.messages import mofile, pofile

from scripts.frappe_admin_locale_inventory import COLUMNS, PO, ROOT, STAFF_NAV_SNAPSHOT, catalog_keys


class StaffNavigationLocaleTests(unittest.TestCase):
    def test_exact_reviewed_scoped_table_and_plain_identifiers(self):
        keys = catalog_keys(profile="staff-navigation")
        self.assertEqual(len(keys), 121)
        counts = {a: 0 for a in ("education", "erpnext", "frappe", "hrms")}
        observed = set()
        with STAFF_NAV_SNAPSHOT.open(encoding="utf-8", newline="") as f:
            rows = csv.DictReader(f, delimiter="\t")
            self.assertEqual(tuple(rows.fieldnames or []), COLUMNS)
            for r in rows:
                key = (r["catalog_context"], r["source"])
                observed.add(key)
                self.assertEqual(r["disposition"], "visible_metadata")
                self.assertEqual(keys[key], r["russian"])
                counts[r["path"].split("/")[0]] += 1
                # Preserve placeholders exactly and documentation links verbatim.
                for literal in re.findall(r"https?://[^\s)]+|\{\{.*?\}\}|/desk/<[^>]+>", r["source"]):
                    self.assertIn(literal, r["russian"])
        self.assertEqual(observed, keys.keys())
        self.assertEqual(counts, {"education": 3, "erpnext": 10, "frappe": 69, "hrms": 41})

        with PO.open("rb") as f:
            c = pofile.read_po(f, abort_invalid=True)
        out = io.BytesIO()
        mofile.write_mo(out, c)
        ru = gettext.GNUTranslations(io.BytesIO(out.getvalue()))
        self.assertEqual(ru.pgettext("Payment Entry", "Receive"), "Получение")
        # Subcontracting uses this as a button *group*, and the mail UI as an
        # incoming-mail status column. Neither is a one-shot "get" action.
        self.assertEqual(ru.gettext("Receive"), "Приём")
        self.assertNotEqual(ru.gettext("Receive"),ru.pgettext("Payment Entry","Receive"))
        self.assertEqual(gettext.NullTranslations().gettext("Receive"),"Receive")
        self.assertEqual(ru.pgettext("Sidebar Item Type", "Always Visible"), "Всегда виден")
        self.assertEqual(ru.gettext("Always Visible"), "Always Visible")
        self.assertEqual(ru.pgettext("Program Enrollment", "School House"), "Школьный дом")
        self.assertFalse(any(k[1] == "Nationality" for k in keys))
        self.assertNotIn(("", "Dock"), keys)
        self.assertEqual(ru.gettext("Workspace Manager"), "Workspace Manager")

    def test_exact_classified_scope_does_not_claim_full_runtime_coverage(self):
        docs = ROOT / "docs/localization"
        before = json.loads((docs / "native-locale-common-native-work.json").read_text())
        after = json.loads((docs / "native-locale-staff-navigation.json").read_text())
        self.assertEqual(before["visible_metadata_rows"], after["visible_metadata_rows"])
        self.assertEqual(before["revisions"], after["revisions"])
        self.assertEqual(before["reviewed_non_prose"], after["reviewed_non_prose"])
        actual = {k: v["visible_metadata"]["missing"] for k, v in after["apps"].items()}
        self.assertEqual(actual, {"education": 3, "erpnext": 404, "frappe": 517, "hrms": 168})
        self.assertEqual(after["static_gates"]["visible_missing"], 1092)
        for gate in after["static_gates"].keys() - {"visible_missing"}:
            self.assertEqual(after["static_gates"][gate], before["static_gates"][gate])

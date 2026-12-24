import csv
import gettext
import io
import json
import re
import unittest
from collections import Counter
from string import Formatter

from babel.messages import mofile, pofile
from scripts.frappe_admin_locale_inventory import COLUMNS, OPERATIONS_SNAPSHOT, PO, ROOT, catalog_keys, format_tsv


def format_fields(text):
    return Counter(name for _, name, _, _ in Formatter().parse(text) if name is not None)


class SchoolOperationsLocaleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with PO.open("rb") as f:
            cls.catalog = pofile.read_po(f, abort_invalid=True)
        mo = io.BytesIO()
        mofile.write_mo(mo, cls.catalog)
        cls.ru = gettext.GNUTranslations(io.BytesIO(mo.getvalue()))
        cls.en = gettext.NullTranslations()

    def test_snapshot_tracks_exact_reviewed_source_calls(self):
        with OPERATIONS_SNAPSHOT.open(encoding="utf-8", newline="") as f:
            reader = csv.reader(f, delimiter="\t")
            self.assertEqual(tuple(next(reader)), COLUMNS)
            rows = [tuple(row) for row in reader]
        keys = catalog_keys(profile="school-operations")
        self.assertEqual(len(keys), 126)
        self.assertEqual(format_tsv(sorted(set(rows))), OPERATIONS_SNAPSHOT.read_text())
        self.assertEqual({(matched, src) for _, _, _, src, _, matched, _ in rows}, keys.keys())
        for path, reference, kind, text, context, matched, ru in rows:
            with self.subTest(path=path, reference=reference, source=text):
                self.assertTrue(path.startswith(("frappe/", "erpnext/", "hrms/")))
                self.assertIn(kind, ("visible_metadata", "code_candidate"))
                self.assertIn(matched, ("", context))
                self.assertEqual(keys[(matched, text)], ru)
                self.assertEqual(format_fields(text), format_fields(ru))
                self.assertEqual(re.findall(r"<[^>]+>", text), re.findall(r"<[^>]+>", ru))

    def test_native_contexts_ru_en_and_untranslated_identifiers(self):
        names = {
            ("Notification Type", "Type Name"): "Название типа",
            ("Print Format", "Receipt 58 mm"): "Чек 58 мм",
            ("Print Settings", "Print the PDF"): "Печатать сформированный PDF",
            ("System Settings", "Classic"): "Классическая панель",
            ("Holiday List Assignment", "Assignment Starts From"): "Дата начала назначения",
        }
        for (ctx, text), ru in names.items():
            with self.subTest(ctx=ctx, source=text):
                self.assertEqual(self.ru.pgettext(ctx, text), ru)
                self.assertEqual(self.en.pgettext(ctx, text), text)
                self.assertEqual(self.ru.pgettext("Student", text), text)
                self.assertIsNone(self.catalog.get(text))
        for ctx in ("Accounts Settings", "Buying Settings", "Selling Settings", "Stock Settings"):
            self.assertEqual(self.ru.pgettext(ctx, "Document Naming"), "Нумерация документов")
        self.assertEqual(self.ru.gettext("Document Naming"), "Нумерация документов")
        sample = ("Provide a list of allowed Doctypes for file uploads. Each line should contain one allowed "
                  "Doctype. If unset, uploads to all doctypes are allowed. Example: <br>User<br>Item<br>Quotation")
        self.assertTrue(self.ru.pgettext("System Settings", sample).endswith("<br>User<br>Item<br>Quotation"))
        for raw in ("PlutoPrint", "wkhtmltopdf", "Insights", "Typst", "Document Naming Settings", "INV-.YYYY.-"):
            self.assertIsNone(self.catalog.get(raw))
        # These two Number Card names also have genuine display labels in HRMS.
        # Their raw names and filters are checked against the installed source in
        # the cross-app verifier, never rewritten through the translated labels.
        for raw,ru in {
            "Number of Employees on Leave (Today)":"Одобренные заявления на отпуск, действующие сегодня",
            "Number of Employees on Leave (This Month)":"Одобренные заявления на отпуск с началом в этом месяце"
        }.items():
            self.assertEqual(self.ru.gettext(raw),ru)
            self.assertEqual(gettext.NullTranslations().gettext(raw),raw)

    def test_missing_delta_for_same_sources_and_separate_dynamic_gates(self):
        path = ROOT / "docs" / "localization"
        before = json.loads((path / "native-locale-organization-hr.json").read_text())
        after = json.loads((path / "native-locale-school-operations.json").read_text())
        self.assertEqual(before["revisions"], after["revisions"])
        self.assertEqual(before["visible_metadata_rows"], after["visible_metadata_rows"])
        self.assertEqual(before["visible_distinct_app_source_context_keys"],
                         after["visible_distinct_app_source_context_keys"])
        for app, metadata_count, code_count in (
            ("frappe", 50, 27), ("erpnext", 10, 2), ("hrms", 66, 3), ("education", 0, 0),
        ):
            for group, count in (("visible_metadata", metadata_count), ("code_candidates", code_count)):
                self.assertEqual(before["apps"][app][group]["missing"] - after["apps"][app][group]["missing"], count)
        self.assertEqual(after["static_gates"]["visible_missing"], 2112)
        for gate in ("dynamic_candidates", "unwrapped_candidates", "visible_no_cyrillic_review"):
            self.assertEqual(before["static_gates"][gate], after["static_gates"][gate])
        for gate in ("flat_key_collisions", "visible_placeholder_mismatch", "visible_effective_catalog_conflict"):
            self.assertEqual(after["static_gates"][gate], 0)


if __name__ == "__main__":
    unittest.main()

from collections import Counter
import csv
import gettext
import io
import json
import re
from string import Formatter
import unittest

from babel.messages import mofile, pofile
from scripts.frappe_admin_locale_inventory import COLUMNS, COMMON_WORK_SNAPSHOT, PO, ROOT, catalog_keys, format_tsv


class CommonNativeWorkLocaleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with PO.open("rb") as f:
            cls.catalog = pofile.read_po(f, abort_invalid=True)
        mo = io.BytesIO()
        mofile.write_mo(mo, cls.catalog)
        cls.ru = gettext.GNUTranslations(io.BytesIO(mo.getvalue()))
        cls.en = gettext.NullTranslations()

    def test_all_new_keys_have_exact_pinned_occurrences_with_required_tokens(self):
        with COMMON_WORK_SNAPSHOT.open(encoding="utf-8", newline="") as f:
            reader = csv.reader(f, delimiter="\t")
            self.assertEqual(tuple(next(reader)), COLUMNS)
            rows = [tuple(row) for row in reader]
        keys = catalog_keys(profile="common-native-work")
        self.assertEqual(len(keys), 262)
        self.assertEqual(format_tsv(sorted(set(rows))), COMMON_WORK_SNAPSHOT.read_text())
        self.assertEqual({(matched, src) for _, _, _, src, _, matched, _ in rows}, keys.keys())
        for path, ref, kind, text, context, matched, ru in rows:
            with self.subTest(path=path, reference=ref):
                self.assertTrue(path.startswith(("frappe/", "erpnext/", "hrms/")))
                self.assertIn(kind, ("visible_metadata", "code_candidate"))
                self.assertIn(matched, ("", context))
                self.assertEqual(keys[(matched, text)], ru)
                self.assertEqual(
                    Counter(name for _, name, _, _ in Formatter().parse(text) if name is not None),
                    Counter(name for _, name, _, _ in Formatter().parse(ru) if name is not None),
                )
                required = r"<[^>]+>|https?://[^\s)]+|\{\{[^}]+\}\}"
                self.assertEqual(re.findall(required, text), re.findall(required, ru))

    def test_ru_does_not_replace_business_data_or_en_originals(self):
        for ctx in (
            "POS Invoice Item", "Purchase Invoice Item", "Sales Invoice Item", "Purchase Order Item",
            "Supplier Quotation Item", "Quotation Item", "Sales Order Item", "Delivery Note Item",
            "Purchase Receipt Item",
        ):
            phrase = "Additional Discount per Stock Unit"
            self.assertEqual(self.ru.pgettext(ctx, phrase), "Дополнительная скидка на складскую единицу")
            self.assertEqual(self.en.pgettext(ctx, phrase), phrase)
        for ctx, source, translated in (
            ("Web Form", "Key required", "Требуется ключ"),
            ("Job Offer", "Ready to Send", "Готово к отправке"),
            ("Project", "Expected Start date", "Плановая дата начала"),
            ("Custom Workspace", "Inherit", "Как в приложении"),
        ):
            with self.subTest(context=ctx, source=source):
                self.assertEqual(self.ru.pgettext(ctx, source), translated)
                self.assertEqual(self.en.pgettext(ctx, source), source)
                self.assertEqual(self.ru.pgettext("Student", source), source)
        for raw in ("Africa/Abidjan", "Poland", "UTC", "Syscohada - Plan Comptable", "1:1", "Workspace Manager",
                    "chart_of_accounts", "mapped_additional_discount_amount"):
            self.assertIsNone(self.catalog.get(raw))
        self.assertIn("Saturday, Sunday", self.ru.pgettext("Job Offer", "Comma separated, for example: Saturday, Sunday"))

    def test_exact_prose_only_delta_does_not_count_exclusions_as_translated(self):
        path = ROOT / "docs" / "localization"
        before = json.loads((path / "native-locale-classified-baseline.json").read_text())
        after = json.loads((path / "native-locale-common-native-work.json").read_text())
        for key in ("schema", "revisions", "visible_metadata_rows", "visible_distinct_app_source_context_keys",
                    "reviewed_non_prose"):
            self.assertEqual(before[key], after[key])
        for app, metadata_count, code_count in (
            ("frappe", 50, 37), ("erpnext", 80, 37), ("hrms", 66, 16), ("education", 0, 0),
        ):
            for group, count in (("visible_metadata", metadata_count), ("code_candidates", code_count)):
                self.assertEqual(before["apps"][app][group]["missing"] - after["apps"][app][group]["missing"], count)
        self.assertEqual(after["static_gates"]["visible_missing"], 1215)
        for gate in set(after["static_gates"]) - {"visible_missing"}:
            self.assertEqual(before["static_gates"][gate], after["static_gates"][gate])


if __name__ == "__main__":
    unittest.main()

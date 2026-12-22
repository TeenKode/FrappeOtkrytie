import csv
import gettext
import io
import json
import unittest

from babel.messages import mofile, pofile
from scripts.frappe_admin_locale_inventory import COLUMNS, PO, ROOT, SNAPSHOT, catalog_keys, format_tsv


class FrappeAdminLocaleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with PO.open("rb") as f:
            cls.catalog = pofile.read_po(f, abort_invalid=True)
        mo = io.BytesIO()
        mofile.write_mo(mo, cls.catalog)
        cls.ru = gettext.GNUTranslations(io.BytesIO(mo.getvalue()))
        with SNAPSHOT.open(encoding="utf-8", newline="") as f:
            rows = csv.reader(f, delimiter="\t")
            if tuple(next(rows)) != COLUMNS:
                raise ValueError("Unknown scoped inventory field order")
            cls.rows = [tuple(row) for row in rows]

    def test_every_scoped_catalog_key_has_a_pinned_occurrence(self):
        keys = catalog_keys()
        self.assertEqual(format_tsv(sorted(set(self.rows))), SNAPSHOT.read_text())
        self.assertEqual({(matched_context, source) for _, _, _, source, _, matched_context, _
                          in self.rows}, keys.keys())
        for path, reference, kind, text, context, matched_context, ru in self.rows:
            with self.subTest(path=path, reference=reference, source=text):
                self.assertTrue(path.startswith("frappe/"))
                self.assertIn(kind, {"visible_metadata", "code_candidate"})
                self.assertIn(matched_context, ("", context))
                self.assertEqual(keys[(matched_context, text)], ru)

    def test_import_mode_attachment_type_and_context_stay_native(self):
        selections = {
            ("Data Import", "Insert or Update Records"): "Создать или обновить записи",
            ("Data Import Value Mapping", "Map To"): "Заменить на",
            ("Custom Field", "Attachment Gallery"): "Галерея вложений",
            ("Customize Form Field", "Vue Component"): "Компонент Vue",
            ("Custom Field", "Include in Import Template"): "Включать в шаблон импорта",
        }
        for (ctx, text), ru in selections.items():
            with self.subTest(doctype=ctx, source=text):
                self.assertEqual(self.ru.pgettext(ctx, text), ru)
                self.assertEqual(self.ru.gettext(text), text)
                self.assertEqual(self.ru.pgettext("Student", text), text)
        self.assertEqual(self.ru.gettext("Import settings"), "Настройки импорта")
        self.assertEqual(self.ru.gettext("Users who have this role."), "Пользователи, которым назначена эта роль.")
        self.assertEqual(self.ru.gettext("Academics User"), "Academics User")
        self.assertEqual(self.ru.gettext("Education Manager"), "Education Manager")
        self.assertEqual(self.ru.gettext(".csv, .xlsx"), ".csv, .xlsx")
        self.assertEqual(self.ru.gettext('"{0}" is not valid. Use duration format: d h m s').format("1h+"),
                         "«1h+» недопустимо. Формат длительности: d h m s.")

    def test_all_app_snapshot_changes_are_confined_to_frappe(self):
        snapshots = ROOT / "docs" / "localization"
        before = json.loads((snapshots / "native-locale-education-static.json").read_text())
        after = json.loads((snapshots / "native-locale-frappe-admin.json").read_text())
        self.assertEqual(before["revisions"], after["revisions"])
        self.assertEqual(before["visible_metadata_rows"], after["visible_metadata_rows"])
        self.assertEqual(after["static_gates"]["visible_placeholder_mismatch"], 0)
        self.assertEqual(after["static_gates"]["visible_effective_catalog_conflict"], 0)
        for app in before["apps"]:
            if app != "frappe":
                self.assertEqual(before["apps"][app], after["apps"][app])
        metadata_delta = (before["apps"]["frappe"]["visible_metadata"]["missing"]
                          - after["apps"]["frappe"]["visible_metadata"]["missing"])
        code_delta = (before["apps"]["frappe"]["code_candidates"]["missing"]
                      - after["apps"]["frappe"]["code_candidates"]["missing"])
        self.assertEqual(metadata_delta, 34)
        self.assertEqual(code_delta, 205)


if __name__ == "__main__":
    unittest.main()

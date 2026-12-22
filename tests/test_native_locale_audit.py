from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from dataclasses import replace
import json

from scripts.native_locale_audit import Catalogue, Source, classify_reviewed_non_prose, structured, read_python, read_html


def source(text, ctx="", kind="visible_metadata", normalize=False):
    return Source("hrms", "HR", "form", "attendance.json", "company", text, ctx, kind, normalize)


class NativeLocaleAuditTests(unittest.TestCase):
    def test_effective_context_before_plain_with_global_last_layer(self):
        c = Catalogue()
        c.add("Site", "", "Сайт", "frappe", "mo")
        c.add("Site", "Employer", "Площадка", "erpnext", "mo")
        c.add("Site", "", "Участок", "hrms", "mo")
        self.assertEqual(c.resolve(source("Site", "Employer"))[1].text, "Площадка")
        self.assertEqual(c.resolve(source("Site", "Attendance"))[1].text, "Участок")
        self.assertIn("catalog_disagreement", c.resolve(source("Site"))[2])

    def test_flattening_and_real_empty_csv_override_are_not_hidden(self):
        c = Catalogue()
        c.add("Package", "Module", "Пакет", "frappe", "mo")
        c.add("Package:Module", "", "Модуль", "erpnext", "csv")
        self.assertIn("flat_key_collision", c.resolve(source("Package", "Module"))[2])
        c.add("Package", "", "Набор", "frappe", "mo")
        c.add("Package", "", "", "erpnext", "csv")
        self.assertEqual(c.resolve(source("Package"))[0], "missing")

    def test_placeholder_gate_does_not_block_explicit_reordering(self):
        c = Catalogue()
        c.add("Transfer {0} to {1}", "", "В {1} перевести {0}", "frappe", "mo")
        self.assertEqual(c.resolve(source("Transfer {0} to {1}"))[0], "inherited")
        c.add("Transfer {0} to {1}", "", "Перевести {0}", "hrms", "mo")
        self.assertEqual(c.resolve(source("Transfer {0} to {1}"))[0], "placeholder_mismatch")
        self.assertEqual(c.resolve(source("EUR", kind="internal_id"))[0], "excluded")

    def test_native_metadata_keeps_storage_option_and_scope_separate(self):
        rows = []
        def add(surface, ref, value, ctx="", disposition="visible_metadata", normalize=False):
            if value:
                rows.append((surface, ref, value, ctx, disposition))
        structured({"name": "Attendance", "fields": [
            {"fieldname": "status", "fieldtype": "Select", "label": "Status", "options": "OPEN\n25"},
            {"fieldname": "company", "fieldtype": "Link", "label": "Company", "options": "Company"},
            {"fieldname": "markup", "fieldtype": "HTML", "label": "anchor", "options": "<h3>Open</h3>"},
        ]}, "form", add)
        self.assertIn(("form", "fields/status/option", "OPEN", "Attendance", "visible_metadata"), rows)
        self.assertIn(("form", "fields/status/option", "25", "Attendance", "internal_id"), rows)
        self.assertIn(("form", "fields/company/linked_id", "Company", "", "internal_id"), rows)
        self.assertIn(("form", "fields/company/label", "Company", "Attendance", "visible_metadata"), rows)
        self.assertIn(("form", "fields/markup/html_options", "<h3>Open</h3>", "", "code_candidate"), rows)

    def test_reviewed_non_prose_is_source_specific_and_never_claimed_as_translated(self):
        tz_opt = Source("frappe", "Core", "portal_form", "frappe/core/web_form/edit_profile/edit_profile.json",
                        "web_form_fields/time_zone/option", "Poland")
        account = Source("erpnext", "Accounts", "form",
                         "erpnext/accounts/doctype/account/chart_of_accounts/verified/chart.json",
                         "name", "Name of chart")
        ratio = Source("frappe", "public", "code_client", "frappe/public/js/frappe/file_uploader/ImageCropper.vue",
                       "line:100", "1:1", "Image Cropper", "code_candidate")
        product = Source("frappe", "Core", "form", "frappe/core/doctype/system_settings/system_settings.json",
                         "fields/dashboards/option", "Insights", "System Settings")
        catalogue = Catalogue()
        for case, kind in ((tz_opt, "standard_timezone_id"), (account, "account_chart_id"), (ratio, "raw_ratio_id"),
                           (product, "neutral_product_name")):
            with self.subTest(source=case.path, text=case.text):
                masked = classify_reviewed_non_prose(case)
                self.assertEqual(masked, replace(case, disposition=kind))
                self.assertEqual(catalogue.resolve(masked)[0], "excluded")
                self.assertEqual(catalogue.resolve(case)[0], "missing")
        near_cases = (
            replace(tz_opt, reference="web_form_fields/time_zone/label", text="Time Zone"),
            replace(tz_opt, path="frappe/core/web_form/other/other.json"),
            replace(account, reference="fields/foo/label"),
            replace(account, path="erpnext/accounts/doctype/account/account.json"),
            replace(ratio, context="Image Resize"),
            replace(product, text="Classic"),
        )
        for unrelated in near_cases:
            self.assertEqual(classify_reviewed_non_prose(unrelated), unrelated)

    def test_classified_summary_links_same_source_and_catalogue_to_history(self):
        d = Path(__file__).resolve().parents[1] / "docs" / "localization"
        before = json.loads((d / "native-locale-school-operations.json").read_text())
        after = json.loads((d / "native-locale-classified-baseline.json").read_text())
        self.assertEqual(before["schema"], 1)
        self.assertEqual(after["schema"], 2)
        self.assertEqual(before["revisions"], after["revisions"])
        self.assertEqual(before["catalog_counts"], after["catalog_counts"])
        counter = after["reviewed_non_prose"]["by_kind"]
        self.assertEqual(counter["standard_timezone_id"], 598)
        self.assertEqual(counter["raw_ratio_id"], 3)
        self.assertEqual(counter["account_chart_id"], 98)
        self.assertEqual(counter["neutral_product_name"], 5)
        visible_removed = sum(v for k, v in counter.items() if k != "raw_ratio_id")
        self.assertEqual(before["visible_metadata_rows"] - after["visible_metadata_rows"], visible_removed)
        self.assertEqual(before["static_gates"]["visible_missing"] - after["static_gates"]["visible_missing"],
                         visible_removed)
        for app in after["apps"]:
            self.assertEqual(before["apps"][app]["visible_metadata"].get("app_local"),
                             after["apps"][app]["visible_metadata"].get("app_local"))

    def test_diagnostics_dynamic_and_raw_are_not_measured_visible(self):
        rows = []
        def add(surface, ref, value, ctx="", disposition="visible_metadata", normalize=False):
            if value:
                rows.append((surface, value, ctx, disposition, normalize))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "ctrl.py"
            path.write_text('frappe.throw(_("Check", context="Stock"))\n'
                            'frappe.log_error(_("Disk"))\n_("Hello " + name)\n', encoding="utf-8")
            read_python(path, add, {})
        read_html('<h3>Print label</h3><script>__add("Internal debug")</script>', add, "print_template")
        self.assertIn(("validation", "Check", "Stock", "code_candidate", True), rows)
        self.assertIn(("diagnostic", "Disk", "", "observability", True), rows)
        self.assertIn(("code_python", "<computed>", "", "dynamic", True), rows)
        self.assertIn(("print_template", "Print label", "", "unwrapped_candidate", False), rows)
        self.assertEqual(len(rows), 4)


if __name__ == "__main__":
    unittest.main()

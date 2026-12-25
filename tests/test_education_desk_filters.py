import collections
import csv
import gettext
from hashlib import sha256
import io
import json
import re
import unittest
from otkrytie import __version__

from babel.messages import mofile, pofile
from scripts.frappe_admin_locale_inventory import (COLUMNS, EDU_FILTERS_SNAPSHOT, PO, ROOT, catalog_keys)
from scripts.native_locale_audit import PLACEHOLDER, structured


class EducationDeskFiltersTests(unittest.TestCase):
    def test_filter_id_and_caption_are_separate_from_personal_text(self):
        def scan(doc):
            rows = []
            structured(doc, "form", lambda *args: rows.append(args) if args[2] else None)
            return rows
        stock = dict(doctype="List Filter", name="Asset-In Use", filter_name="In Use", is_standard=1)
        self.assertEqual(scan(stock), [("navigation", "name", "Asset-In Use", "", "internal_id"),
                                       ("navigation", "filter_name", "In Use", "", "visible_metadata")])
        self.assertEqual(scan({**stock, "is_standard": 0})[-1][-1], "source_data")
        self.assertIn(("form", "name", "List Filter", "", "visible_metadata"),
                      scan({"name": "List Filter", "doctype": "DocType"}))

    def test_previous_po_bytes_survive_and_new_keys_compile_in_context(self):
        before = ROOT / "docs/localization/native-locale-staff-navigation.json"
        marker = b"\n#. Otkrytie education messages and Desk filters\n"
        data = PO.read_bytes()
        self.assertIn(marker, data)
        # The only allowed header changes are this package's version and the
        # source catalogue date; otherwise Babel embeds local build time in MO.
        old_header = b'"Project-Id-Version: Otkrytie 0.1.0.dev6\\n"'
        new_header = b'"Project-Id-Version: Otkrytie 0.1.0.dev7\\n"\n"POT-Creation-Date: 2026-12-23 08:34+0000\\n"'
        # Restore the historical dev7 header before verifying exact dev6 bytes.
        current_header = new_header.replace(b"0.1.0.dev7", __version__.encode())
        self.assertEqual(data.count(current_header), 1)
        previous = data.split(marker, 1)[0].replace(current_header, new_header, 1)
        self.assertEqual(previous.count(new_header), 1)
        self.assertEqual(sha256(previous.replace(new_header, old_header, 1)).hexdigest(),
                         json.loads(before.read_text())["catalog_counts"]["otkrytie"]["po_sha256"])
        keys = catalog_keys(profile="education-desk-filters")
        with EDU_FILTERS_SNAPSHOT.open(newline="", encoding="utf8") as f:
            reader = csv.DictReader(f, delimiter="\t")
            self.assertEqual(tuple(reader.fieldnames), COLUMNS)
            rows = list(reader)
        self.assertEqual(len(keys), 74)
        self.assertEqual(set(keys), {(r["catalog_context"],r["source"]) for r in rows})
        self.assertEqual(collections.Counter((r["path"].split("/")[0],r["disposition"]) for r in rows),
                         {("education","code_candidate"):47, ("frappe","code_candidate"):1,
                          ("frappe","visible_metadata"):31, ("erpnext","visible_metadata"):1})
        with PO.open("rb") as f:
            buf = io.BytesIO(); mofile.write_mo(buf, pofile.read_po(f, abort_invalid=True))
        ru = gettext.GNUTranslations(io.BytesIO(buf.getvalue()))
        for (ctx, msg), translation in keys.items():
            self.assertEqual(ru.pgettext(ctx,msg) if ctx else ru.gettext(msg), translation)
            self.assertCountEqual(PLACEHOLDER.findall(msg), PLACEHOLDER.findall(translation))
            self.assertEqual(re.findall(r"</?\w+>",msg), re.findall(r"</?\w+>",translation))
        self.assertEqual(ru.gettext("In Use"), "Используется")
        self.assertEqual(ru.gettext("Asset-In Use"), "Asset-In Use")
        self.assertEqual(ru.gettext("Server Name"), "Server Name")
        self.assertEqual(ru.pgettext("System Settings","Server Name"), "Имя сервера")
        self.assertEqual(ru.gettext("Student {0} - {1} appears Multiple times in row {2} & {3}").format("S","X",2,5),
                         "Обучающийся S (X) указан дважды: в строках 2 и 5")

    def test_pinned_inventory_separates_reclassification_from_new_translations(self):
        folder = ROOT / "docs/localization"
        old, before, after = (json.loads((folder/name).read_text()) for name in (
            "native-locale-staff-navigation.json", "native-locale-filters-before-dev7.json",
            "native-locale-education-desk-filters.json"))
        self.assertEqual(old["catalog_counts"],before["catalog_counts"])
        for snap in (before, after):
            self.assertEqual(old["revisions"],snap["revisions"])
            self.assertEqual(snap["visible_metadata_rows"], 21736)
            self.assertFalse(snap["runtime_coverage_known"])
            for gate in old["static_gates"].keys() - {"visible_missing"}:
                self.assertEqual(old["static_gates"][gate],snap["static_gates"][gate])
        self.assertEqual([d["static_gates"]["visible_missing"] for d in (old,before,after)],[1092,987,955])
        self.assertEqual(before["apps"]["education"]["code_candidates"]["missing"],91)
        self.assertEqual(after["apps"]["education"]["code_candidates"]["missing"],44)
        self.assertEqual(old["apps"]["hrms"],after["apps"]["hrms"])

"""Offline checks for site conflicts, ownership and changes to an optional room link."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from otkrytie import hooks


class Row(dict):
    __getattr__ = dict.get


class RoomsTest(unittest.TestCase):
    def setUp(self):
        f = self.f = Mock()
        f.db.db_type = "mariadb"
        f.db.exists.return_value = False
        f.db.get_value.return_value = None
        f.db.sql.return_value = []
        f.get_hooks.return_value = {"Location": {k: [v] for k, v in hooks.doc_events["Location"].items()}}
        f.get_all.return_value = []
        f.PermissionError = PermissionError
        f.throw.side_effect = PermissionError
        self.meta = f.get_meta.return_value
        self.meta.get_field.side_effect = lambda name: (Row(options="Location") if name == "parent_location"
                                                       else f.db.get_value.return_value)
        base = Mock(MODULE="Otkrytie")
        base._match.side_effect = lambda row, fields: row == fields
        base._stop.side_effect = ValueError
        file = Path(__file__).resolve().parents[1] / "otkrytie/school_foundation/rooms.py"
        spec = spec_from_file_location("otkrytie.school_foundation.rooms", file)
        self.r = module_from_spec(spec)
        with patch.dict(sys.modules, {"frappe": f, "frappe.utils": SimpleNamespace(cint=int),
                                      "otkrytie.school_foundation.education": base}):
            spec.loader.exec_module(self.r)

    def installed(self):
        self.f.db.get_value.return_value = Row(self.r.FIELD)
        self.f.db.sql.return_value = [("varchar(140)", "YES")]
        self.f.db.get_column_index.return_value = True

    def test_only_one_optional_unique_link(self):
        r = self.r
        self.assertEqual(r.rooms_plan()["location_room"], "available")
        self.f.get_doc.return_value.insert.side_effect = self.installed
        for _ in range(2):
            self.assertEqual(r.enable_rooms("APPLY")["location_room"], "already_present")
        self.f.get_doc.assert_called_once_with({"doctype": "Custom Field", **r.FIELD})
        self.assertEqual([r.FIELD[k] for k in ("dt", "options", "reqd", "unique", "no_copy")],
                         ["Location", "Room", 0, 1, 1])

    def test_alternative_links_detected_in_both_directions_and_across_schemas(self):
        for source, target in (("Room", "Location"), ("Location", "Room")):
            self.f.get_all.side_effect = [[Row(parent=source, options=target)], []]
            with self.assertRaises(ValueError):
                self.r.enable_rooms("APPLY")
        self.f.get_all.side_effect = [[Row(parent="Map", options="Room")], [Row(dt="Map", options="Location")]]
        with self.assertRaises(ValueError):
            self.r.enable_rooms("APPLY")
        self.f.get_doc.assert_not_called()

    def test_refuse_orphan_column_missing_index_or_missing_hook(self):
        self.f.db.sql.return_value = [("varchar(140)", "YES")]
        with self.assertRaises(ValueError):
            self.r.enable_rooms("APPLY")
        self.installed()
        self.f.db.get_column_index.return_value = False
        with self.assertRaises(ValueError):
            self.r.enable_rooms("APPLY")
        self.f.db.get_column_index.return_value = True
        del self.f.get_hooks.return_value["Location"]["on_trash"]
        with self.assertRaises(ValueError):
            self.r.enable_rooms("APPLY")
        self.f.get_doc.assert_not_called()

    def doc(self, old, new, group=0):
        k = self.r.ROOM
        return Row({k: new}, is_group=group, meta=self.meta,
                   get_doc_before_save=lambda: Row({k: old}) if old else None)

    def test_assignment_replacement_clear_and_unchanged(self):
        self.installed()
        self.f.has_permission.side_effect = lambda dt, action, doc: (dt, action, doc) == ("Room", "read", "A")
        for old, new in [(None, "B"), ("A", "B"), ("B", "A"), ("B", "")]:
            with self.assertRaises(PermissionError):
                self.r.check_room(self.doc(old, new))
        for old, new in [(None, "A"), ("A", None), ("B", "B")]:
            self.r.check_room(self.doc(old, new))
        with self.assertRaises(ValueError):
            self.r.check_room(self.doc("A", "A", group=1))

    def test_preserve_populated_link_on_delete_merge_and_uninstall(self):
        self.installed()
        r, doc = self.r, self.doc("A", "A")
        r.protect_link(doc, "before_rename", "old", "new", False)
        with self.assertRaises(ValueError):
            r.protect_link(doc, "before_rename", "old", "new", True)
        with self.assertRaises(ValueError):
            r.protect_link(doc, "on_trash")
        self.f.db.exists.return_value = True
        with self.assertRaises(ValueError):
            r.before_uninstall()

    def test_unconfigured_and_foreign_sites_unchanged(self):
        self.meta.has_field.return_value = False
        self.r.check_room(self.doc(None, None))
        self.f.db.get_value.assert_not_called()
        self.meta.has_field.return_value = True
        self.f.db.get_value.return_value = Row(module="Other")
        self.r.check_room(self.doc(None, "B", group=1))
        self.r.protect_link(self.doc("B", "B"), "on_trash")
        self.f.has_permission.assert_not_called()

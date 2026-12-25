from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from otkrytie import hooks


def load(frappe):
    path = Path(__file__).resolve().parents[1] / "otkrytie/school_foundation/guardian_view.py"
    spec = spec_from_file_location("guardian_view", path)
    mod = module_from_spec(spec)
    with patch.dict(sys.modules, {"frappe": frappe}):
        spec.loader.exec_module(mod)
    return mod


class GuardianProjection(unittest.TestCase):
    def setUp(self):
        self.st = SimpleNamespace(session=SimpleNamespace(user="Reader"), local=SimpleNamespace(message_log=["earlier"]),
                                  flags=SimpleNamespace(), PermissionError=PermissionError)
        self.mod = load(self.st)

    def test_extension_keeps_authorization_source_and_save_controller(self):
        klass = self.mod.ReadableGuardianStudents
        self.assertEqual(hooks.extend_doctype_class, {"Guardian": [
            "otkrytie.school_foundation.guardian_view.ReadableGuardianStudents"]})
        self.assertFalse({"__setup__", "onload", "load_students", "validate", "has_permission"} & vars(klass).keys())

    def test_custom_title_respects_field_level_mask_and_password(self):
        meta = Mock()
        meta.get_field.return_value = SimpleNamespace(permlevel=2, fieldtype="Data")
        meta.get_permlevel_access.return_value = [0]
        meta.get_masked_fields.return_value = []
        self.assertFalse(self.mod._visible(meta, "custom_title"))
        meta.get_permlevel_access.return_value = [0, 2]
        self.assertTrue(self.mod._visible(meta, "custom_title"))
        meta.get_masked_fields.return_value = [SimpleNamespace(fieldname="custom_title")]
        self.assertFalse(self.mod._visible(meta, "custom_title"))
        meta.get_field.return_value = SimpleNamespace(permlevel=0, fieldtype="Password")
        self.assertFalse(self.mod._visible(meta, "custom_title"))

    def test_denial_retains_original_exception_but_not_hidden_row_message(self):
        st = self.st
        class Native:
            def check_permission(self, ptype, permlevel):
                st.local.message_log.append("restricted child")
                raise PermissionError()
        class TestGuardian(self.mod.ReadableGuardianStudents, Native):
            pass
        with self.assertRaises(PermissionError):
            TestGuardian().check_permission()
        self.assertEqual(st.local.message_log, ["earlier"])
        self.assertTrue(st.flags.disable_traceback)

    def test_admin_retains_native_list_exactly(self):
        self.st.session.user = "Administrator"
        doc = self.mod.ReadableGuardianStudents()
        doc.students = [{"student": "2"}, {"student": "2"}, {"student": "1"}]
        original = doc.students
        doc._project_students()
        self.assertIs(original, doc.students)

    def test_unsaved_copy_does_not_inherit_authoritative_family(self):
        class Native:
            name = None
            def as_dict(self, **kwargs):
                return {"students": [{"student": "other"}], "visible": 1}
        class Copy(self.mod.ReadableGuardianStudents, Native):
            pass
        self.assertEqual(Copy().as_dict(no_nulls=True), {"students": [], "visible": 1})

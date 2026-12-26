import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch


def load(fr, email, staff):
    path = Path(__file__).resolve().parents[1] / "otkrytie/school_foundation/registry_start.py"
    spec = importlib.util.spec_from_file_location("fake_registry.registry_start", path)
    mod = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {
        "frappe": fr, "frappe.utils": SimpleNamespace(cint=lambda x: int(x or 0)),
        "fake_registry.education": SimpleNamespace(email_plan=email),
        "fake_registry.staff": SimpleNamespace(inspect_staff=staff),
    }):
        spec.loader.exec_module(mod)
    return mod


class Field(dict):
    __getattr__ = dict.get


class Meta:
    def __init__(self, fields):
        self.fields = [Field(fieldname=f, fieldtype=ft, options=opts, reqd=1) for f, ft, opts in fields]
        self.allow_import = 1

    def get_field(self, name):
        return next((f for f in self.fields if f.fieldname == name), None)


class RegistryStart(unittest.TestCase):
    def setUp(self):
        self.email = Mock(return_value={"mode": "active", "skip_user_creation": True,
                                        "customer_created_or_updated": True, "email_unique": True})
        self.staff = Mock(return_value={"native_schema_mismatches": [], "employee_naming": "Naming Series",
                                        "required": ["first_name"], "conditional_required": ["relieving_date"],
                                        "employee_number": {}, "naming_series": {}, "auto_user_default": False})
        self.metas = {
            "Student": Meta([("first_name", "Data", None), ("last_name", "Data", None),
                             ("joining_date", "Date", None), ("guardians", "Table", "Student Guardian")]),
            "Guardian": Meta([("guardian_name", "Data", None)]),
            "Student Guardian": Meta([("guardian", "Link", "Guardian"), ("relation", "Select", "Mother\nFather\nOthers")]),
            "Employee": Meta([("first_name", "Data", None)]),
        }
        self.fr = ModuleType("frappe")
        self.fr.get_meta = Mock(side_effect=lambda dt, **kwargs: self.metas[dt])
        self.mod = load(self.fr, self.email, self.staff)

    def test_configuration_only_summary(self):
        r = self.mod.inspect_registry()
        self.assertEqual(r["status"], "configuration_checked")
        self.assertEqual(r["forms"]["Employee"]["conditional_required"], ["relieving_date"])
        self.assertTrue(r["student_email"]["customer_created_or_updated"])
        self.email.assert_called_once_with()

    def test_denial_fails_before_any_other_reads(self):
        self.email.side_effect = PermissionError()
        with self.assertRaises(PermissionError):
            self.mod.inspect_registry()
        self.fr.get_meta.assert_not_called()
        self.staff.assert_not_called()

    def test_actionable_configuration_findings(self):
        self.email.return_value.update(mode="not_enabled", skip_user_creation=False)
        self.staff.return_value.update(employee_naming="unset_or_unrecognized",
                                       native_schema_mismatches=["Employee.first_name"])
        self.metas["Guardian"].allow_import = 0
        self.metas["Student Guardian"].get_field("guardian")["options"] = "User"
        self.metas["Student Guardian"].get_field("relation")["options"] = "Mother"
        r = self.mod.inspect_registry()
        self.assertEqual(r["status"], "review_required")
        self.assertEqual(r["issues"], ["automatic_student_account_creation_enabled", "internal_email_mode_not_enabled",
                                       "unknown_employee_naming", "field_schema_mismatch", "native_import_not_enabled"])
        self.assertEqual(r["schema_mismatches"], ["Employee.first_name", "Student Guardian.guardian", "Student Guardian.relation"])

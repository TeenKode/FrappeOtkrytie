"""No site or personal data needed; optional real-site check is documented."""
import csv
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from otkrytie.school_foundation import staff


class Field(dict):
    def __getattr__(self, key):
        return self.get(key)


class Meta:
    def __init__(self, fields):
        self.fields = fields

    def get_field(self, key):
        return next((f for f in self.fields if f.fieldname == key), None)


class StaffPreflightTest(unittest.TestCase):
    def setUp(self):
        self.meta = {
            dt: Meta([Field(fieldname=k, fieldtype=t, options=o) for k, (t, o) in fields.items()])
            for dt, fields in staff.NATIVE.items()
        }

    def call(self, naming):
        # This stub exposes *only* metadata and one allowable HR Settings read.
        def setting(dt, field):
            self.assertEqual((dt, field), ("HR Settings", "emp_created_by"))
            return naming

        api = SimpleNamespace(get_meta=self.meta.__getitem__, db=SimpleNamespace(get_single_value=setting))
        with patch.dict("sys.modules", frappe=api):
            return staff.inspect_staff()

    def test_number_and_series_settings(self):
        number = self.meta["Employee"].get_field("employee_number")
        series = self.meta["Employee"].get_field("naming_series")
        number.update(hidden=1, reqd=0)
        series.update(hidden=0, reqd=1)
        self.meta["Employee"].get_field("create_user_automatically")["default"] = "0"
        first = self.call("Naming Series")
        self.assertTrue(first["employee_number"]["hidden"])
        self.assertFalse(first["auto_user_default"])
        self.assertIn("naming_series", first["required"])
        self.assertEqual(first["native_schema_mismatches"], [])

        number.update(hidden=0, reqd=1)
        series.update(hidden=1, reqd=0)
        second = self.call("Employee Number")
        self.assertFalse(second["employee_number"]["hidden"])
        self.assertIn("employee_number", second["required"])
        self.assertNotIn("naming_series", second["required"])

    def test_local_overrides_are_reported_not_rewritten(self):
        self.meta["Employee"].get_field("department")["options"] = "Something Else"
        self.meta["Employee"].get_field("first_name")["mandatory_depends_on"] = "eval:doc.status"
        self.meta["Employee"].get_field("create_user_automatically")["default"] = 1
        self.meta["Employee"].fields.append(Field(fieldname="custom_required", reqd="1"))
        self.meta["Employee Education"].fields = []
        first = self.call(None)
        self.assertEqual(first, self.call(None))
        self.assertEqual(first["employee_naming"], "unset_or_unrecognized")
        self.assertIn("custom_required", first["required"])
        self.assertTrue(first["auto_user_default"])
        self.assertIn("first_name", first["conditional_required"])
        self.assertIn("Employee.department", first["native_schema_mismatches"])
        self.assertIn("Employee Education.qualification", first["native_schema_mismatches"])
        self.assertEqual(staff.FIELDS, {})

    def test_example_is_one_synthetic_employee_without_account_or_identifiers(self):
        path = Path(__file__).resolve().parents[1] / "docs/school-foundation/staff-synthetic.csv"
        with path.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            rows = list(reader)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["last_name"], "Учебная")
        self.assertEqual(rows[0]["middle_name"], "")
        self.assertEqual(rows[0]["create_user_automatically"], "0")
        self.assertFalse({"name", "user_id", "employee_number", "personal_email"} & set(rows[0]))
        self.assertTrue(set(rows[0]) <= staff.NATIVE["Employee"].keys())

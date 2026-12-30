"""Offline contract tests. Fake metadata only; DB/roles covered by the separate native suite."""
from contextlib import ExitStack
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace as Obj, ModuleType
import unittest
from unittest.mock import MagicMock, patch


class Row(dict):
    __getattr__ = dict.get
    set = dict.__setitem__


class Rejected(Exception):
    pass


def reject(msg, *args):
    raise Rejected(msg)


class TestEducation(unittest.TestCase):
    def setUp(self):
        f = self.f = ModuleType("frappe")
        u = ModuleType("frappe.utils")
        u.cint = lambda val: int(val or 0)
        u.validate_email_address = lambda val: val if "@" in val and "." in val else ""
        f.db = MagicMock()
        f.db.db_type = "mariadb"
        f.db.get_single_value.return_value = 1
        f.db.get_column_index.return_value = Row(Key_name="student_email_id")
        self.nullable=[("YES",)]
        self.orphan=False
        f.db.sql.side_effect=lambda sql,*a,**kw: self.nullable if "IS_NULLABLE" in sql else ([("varchar(140)",)] if self.dept or self.orphan else [])
        f.db.exists.return_value = False
        f.session = Obj(user="Administrator")
        f.conf = Row(maintenance_mode=1)
        f._ = lambda msg: msg
        f.throw = reject
        f.PermissionError = Rejected
        f.clear_cache = MagicMock()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(sys.modules, {"frappe": f, "frappe.utils": u}))
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("edu_test_target", root / "otkrytie/school_foundation/education.py")
        self.e = e = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(e)
        for app, ver in e.PINS.items():
            self.stack.enter_context(patch.dict(sys.modules, {app: Obj(__version__=ver)}))
        f.get_installed_apps = lambda: [*e.PINS, "otkrytie"]
        self.hooks = {"Student": {"before_validate": [e.PREFIX+"check_student"]},
                      "Education Settings": {"before_validate": [e.PREFIX+"check_settings"]}}
        f.get_hooks = lambda *args, **kwargs: self.hooks
        self.record = self.dept = None
        self.other_setters = []
        self.extra_fields = []
        self.email = Row(fieldtype="Data", reqd=1, unique=1)
        def fetch(dt, filters, fields, **kw):
            return self.record if dt == "Property Setter" else self.dept
        f.db.get_value.side_effect = fetch
        f.get_all = lambda *a, **kw: self.other_setters + ([e.SETTER] if self.record else [])
        def getmeta(dt, **kwargs):
            fields = [Row(fieldname="program", options="Program"), *self.extra_fields]
            if self.dept:
                fields += [self.dept]
            return Obj(fields=fields, get_field=lambda k:
                       self.email if k == e.EMAIL else next((x for x in fields if x.fieldname==k), None))
        f.get_meta = getmeta
        self.writes = []
        def get_doc(*args, **kwargs):
            if isinstance(args[0], str):
                def delete():
                    self.writes.append("delete"); self.record=None; self.email.reqd=1
                    self.email["reqd"] = 1
                return Obj(delete=delete)
            row = Row(args[0])
            def insert():
                self.writes.append(row.doctype)
                if row.doctype == "Property Setter":
                    self.record=row
                    self.email["reqd"]=0
                else:
                    self.dept=row
            return Obj(flags=Obj(), insert=insert)
        f.get_doc = get_doc

    def test_plan_read_only(self):
        self.assertEqual(self.e.email_plan()["mode"], "not_enabled")
        self.assertEqual(self.e.department_plan()["enrollment_department"], "available")
        self.assertFalse(self.writes)

    def test_email_reversible_repeat(self):
        e = self.e
        self.assertEqual(e.enable_email_mode("APPLY")["mode"], "active")
        e.enable_email_mode("APPLY")
        self.assertEqual(self.writes, ["Property Setter"])
        self.assertTrue(self.email.unique)
        e.disable_email_mode("APPLY")
        self.assertEqual(self.writes, ["Property Setter", "delete"])

    def test_foreign_setter_not_touched_even_same_value(self):
        self.record=Row({**self.e.SETTER_VALUES, "module":"Other"})
        self.email["reqd"]=0
        with self.assertRaises(Rejected): self.e.enable_email_mode("APPLY")
        self.assertEqual(self.writes, [])

    def test_settings_and_missing_hook(self):
        self.f.db.get_single_value.return_value=0
        with self.assertRaises(Rejected): self.e.enable_email_mode("APPLY")
        self.f.db.get_single_value.return_value=1
        del self.hooks["Student"]
        with self.assertRaises(Rejected): self.e.enable_email_mode("APPLY")
        self.assertFalse(self.writes)

    def test_wrong_schema_refused(self):
        for key in ["unique", "reqd"]:
            self.email[key]=0
            with self.assertRaises(Rejected): self.e.enable_email_mode("APPLY")
            self.email[key]=1
        self.f.db.get_column_index.return_value=None
        with self.assertRaises(Rejected): self.e.enable_email_mode("APPLY")
        self.f.db.get_column_index.return_value=True
        self.nullable=[("NO",)]
        with self.assertRaises(Rejected): self.e.enable_email_mode("APPLY")
        self.assertFalse(self.writes)

    def test_both_clis_require_maintenance_confirmation_and_admin(self):
        for fn in (self.e.enable_email_mode, self.e.enable_department_field):
            for arg in (None, False, "yes"):
                with self.assertRaises(Rejected): fn(arg)
            self.f.conf["maintenance_mode"]=0
            with self.assertRaises(Rejected): fn("APPLY")
            self.f.conf["maintenance_mode"]=1
            self.f.session.user="Academic Tester"
            with self.assertRaises(Rejected): fn("APPLY")
            self.f.session.user="Administrator"
        self.assertFalse(self.writes)

    def test_student_mode_does_not_touch_default_empty_or_account_link(self):
        doc=Row(student_email_id="", user="preexisting-user")
        self.e.check_student(doc)
        self.assertEqual(doc.student_email_id,"")
        self.e.enable_email_mode("APPLY")
        for empty in (None, "", "   "):
            doc["student_email_id"]=empty
            self.e.check_student(doc)
            self.assertIsNone(doc.student_email_id)
            self.assertEqual(doc.user,"preexisting-user")
        doc["student_email_id"]="pupil@example.invalid"
        self.e.check_student(doc)
        self.assertEqual(doc.student_email_id,"pupil@example.invalid")
        for value in ["wrong", "a@example.invalid,b@example.invalid", "X <a@example.invalid>"]:
            doc["student_email_id"]=value
            with self.assertRaises(Rejected) as err: self.e.check_student(doc)
            self.assertNotIn(value,str(err.exception))

    def test_personal_email_compared_only_with_selected_visible_guardians(self):
        lookup = self.f.get_list = MagicMock(return_value=[
            Row(email_address=None), Row(email_address=" Family@Example.test "),
        ])
        doc = Row(student_email_id="family@example.test", guardians=[
            Row(guardian="g2"), Row(guardian="g1"), Row(guardian="g1"), Row(guardian=None),
        ])
        self.e.check_student(doc)
        self.e.enable_email_mode("APPLY")
        lookup.assert_not_called()
        with self.assertRaisesRegex(Rejected, "guardian's email") as error:
            self.e.check_student(doc)
        self.assertNotIn("example.test", str(error.exception).lower())
        lookup.assert_called_once_with("Guardian", filters={"name": ["in", ["g1", "g2"]]},
                                       fields=["email_address"], limit=2)
        doc["student_email_id"] = " child@example.test "
        self.e.check_student(doc)
        self.assertEqual(doc.student_email_id, "child@example.test")
        lookup.reset_mock()
        doc["student_email_id"] = " "
        self.e.check_student(doc)
        self.assertIsNone(doc.student_email_id)
        doc.update(student_email_id="family@example.test", guardians=[])
        self.e.check_student(doc)
        lookup.assert_not_called()

    def test_skip_drift_blocks_before_upstream_validation(self):
        self.e.enable_email_mode("APPLY")
        with self.assertRaises(Rejected): self.e.check_settings(Row(user_creation_skip=0))
        self.f.db.get_single_value.return_value=0
        for val in (None,"pupil@example.invalid"):
            with self.assertRaises(Rejected): self.e.check_student(Row(student_email_id=val))
        with self.assertRaises(Rejected): self.e.before_uninstall()

    def test_disable_preserves_internal_students(self):
        self.e.enable_email_mode("APPLY")
        self.f.db.exists.return_value=True
        with self.assertRaises(Rejected): self.e.disable_email_mode("APPLY")
        self.assertEqual(self.writes,["Property Setter"])

    def test_modified_owner_setter_blocks_saves(self):
        self.e.enable_email_mode("APPLY")
        self.record["value"]="1"
        with self.assertRaises(Rejected): self.e.check_student(Row(student_email_id=""))
        with self.assertRaises(Rejected): self.e.enable_email_mode("APPLY")
        self.assertEqual(self.writes,["Property Setter"])

    def test_department_reentry_conflict_or_alternate_link(self):
        e=self.e
        self.extra_fields.append(Row(fieldname="existing_dept",fieldtype="Link",options="Department"))
        with self.assertRaises(Rejected): e.enable_department_field("APPLY")
        self.assertFalse(self.writes)
        self.extra_fields.clear()
        self.orphan=True
        with self.assertRaises(Rejected): e.enable_department_field("APPLY")
        self.orphan=False
        e.enable_department_field("APPLY"); e.enable_department_field("APPLY")
        self.assertEqual(self.writes,["Custom Field"])
        self.assertEqual(self.dept.fieldname,"custom_otkrytie_department")
        for key, value in (("module","Other"),("permlevel",1),("options","Branch")):
            old=self.dept[key]
            self.dept[key]=value
            with self.assertRaises(Rejected): e.enable_department_field("APPLY")
            self.dept[key]=old
        self.assertEqual(self.writes,["Custom Field"])

if __name__ == "__main__":
    unittest.main()

"""Synthetic contracts. Native ACL/HTTP/import behavior is independently exercised."""
import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace as Obj
import unittest
from unittest.mock import patch

class Row(dict):
    __getattr__=dict.get

class Halt(Exception):
    pass

def reject(*_):
    raise Halt()

class RelationshipsTest(unittest.TestCase):
    def setUp(self):
        self.f=f=ModuleType("frappe")
        self.row=None; self.extra_group=[]; self.extra_guardian=[]; self.extra_employee=[]
        self.ddl=[]; self.orphan=False; self.setter=False; self.index=False
        self.extra_defs={}; self.reference_access=set(); self.allowed=True; self.register_exists=False
        self.guard_enabled=True; self.register_conflict=False; self.hook_available=True
        f._=lambda x:x; f.throw=reject; f.PermissionError=Halt
        f.db=Obj(db_type="mariadb",
                 get_value=lambda *a, **kw: self.row if a[0] == "Custom Field" else None,
                 exists=lambda dt, *a, **kw:self.setter if dt=="Property Setter" else False,
                 sql=lambda *a: [("varchar(140)",)] if self.row or self.orphan else [],
                 get_column_index=lambda *a,**kw:self.index)
        def getmeta(dt,**kwargs):
            fields=[]
            if dt=="Student Group":
                fields=[Row(fieldname="batch",options="Student Batch Name"),
                        Row(fieldname="academic_year",options="Academic Year"),*self.extra_group]
                if self.row: fields.append(self.row)
            elif dt=="Guardian": fields=self.extra_guardian
            elif dt=="Employee": fields=self.extra_employee
            return Obj(fields=fields,get_field=lambda k:next((d for d in fields if d.fieldname==k),None))
        f.get_meta=getmeta
        f.get_hooks=lambda *a,**kw: {"Student Group":{"before_validate":[self.r.HOOK]}} if self.hook_available else {}
        f.get_all=lambda dt,**kw:self.extra_defs.get(dt,[])
        f.clear_cache=lambda **kw:None
        f.has_permission=lambda dt, ptype, doc: (ptype,doc) in self.reference_access
        def getdoc(payload):
            def insert():
                self.ddl.append(payload["doctype"])
                if payload["doctype"]=="Custom Field": self.row=Row(payload)
                else: self.register_exists=True
            return Obj(insert=insert)
        f.get_doc=getdoc
        base=ModuleType("synthetic.edu.education")
        base.MODULE="Otkrytie"
        base._baseline=lambda: None if self.allowed else reject()
        base._write_guard=lambda confirm: None if confirm=="APPLY" and self.guard_enabled else reject()
        base._match=lambda row, vals: all(row.get(k)==v for k,v in vals.items())
        base._stop=reject
        rbase=ModuleType("synthetic.edu.education_restricted")
        rbase.COMMON={"module":base.MODULE,"track_changes":0}
        rbase.PERM={"role":"Administrator","read":1}
        rbase.NOT_PUBLIC={"reqd":1,"no_copy":1,"print_hide":1,"in_global_search":0}
        rbase._physical=lambda dt:self.register_exists
        def state(dt,schema):
            if self.register_conflict: reject()
            return "admin_only" if self.register_exists else "available"
        rbase._state=state
        p=Path(__file__).resolve().parents[1]/"otkrytie/school_foundation/relationships.py"
        s=importlib.util.spec_from_file_location("synthetic.edu.relationships",p)
        self.r=importlib.util.module_from_spec(s)
        with patch.dict(sys.modules,{"frappe":f,"synthetic.edu.education":base,
                                    "synthetic.edu.education_restricted":rbase}):
            s.loader.exec_module(self.r)

    def test_plan_activation_repeat(self):
        r=self.r
        self.assertEqual(r.relationships_plan()["class_teacher"],"available")
        self.assertFalse(self.ddl)
        with self.assertRaises(Halt): r.enable_relationships()
        self.assertFalse(self.ddl)
        self.assertEqual(r.enable_relationships("APPLY")["guardian_employee_link"],"admin_only")
        self.assertEqual(r.enable_relationships("APPLY")["class_teacher"],"already_present")
        self.assertEqual(self.ddl,["Custom Field","DocType"])
        self.assertEqual(r.TEACHER_FIELD["options"],"Employee")
        self.assertEqual(r.TEACHER_FIELD["no_copy"],1)
        self.assertEqual(r.TEACHER_FIELD["unique"],0)
        self.assertTrue(all(x["print_hide"] for x in r.SCHEMA[r.REGISTER]))

    def test_conflict_preflights_both_before_first_write(self):
        r=self.r
        self.register_conflict=True
        with self.assertRaises(Halt): r.enable_relationships("APPLY")
        self.register_conflict=False
        self.extra_guardian.append(Row(fieldname="legacy",options="Employee"))
        with self.assertRaises(Halt): r.enable_relationships("APPLY")
        self.extra_guardian.clear()
        self.extra_employee.append(Row(fieldname="legacy",options="Guardian"))
        with self.assertRaises(Halt): r.enable_relationships("APPLY")
        self.extra_employee.clear()
        self.extra_defs={"DocField":[Row(parent="Other Register", options="Guardian")],
                         "Custom Field":[Row(dt="Other Register", options="Employee")]}
        with self.assertRaises(Halt): r.enable_relationships("APPLY")
        self.assertFalse(self.ddl)

    def test_orphan_and_dangling_setter(self):
        self.orphan=True
        with self.assertRaises(Halt): self.r.enable_relationships("APPLY")
        self.orphan=False; self.setter=True
        with self.assertRaises(Halt): self.r.enable_relationships("APPLY")
        self.setter=False
        self.hook_available=False
        with self.assertRaises(Halt): self.r.enable_relationships("APPLY")
        self.assertFalse(self.ddl)

    def test_metadata_conflict_and_other_employee_link_never_overwritten(self):
        r=self.r
        self.extra_group.append(Row(fieldname="existing_employee",options="Employee"))
        with self.assertRaises(Halt): r.enable_relationships("APPLY")
        self.extra_group.clear()
        r.enable_relationships("APPLY")
        for key,val in (("module","Foreign"),("options","Instructor"),("unique",1)):
            old=self.row[key];self.row[key]=val
            with self.assertRaises(Halt): r.enable_relationships("APPLY")
            self.row[key]=old
        self.index=True
        with self.assertRaises(Halt): r.enable_relationships("APPLY")
        self.assertEqual(self.ddl,["Custom Field","DocType"])

    def _doc(self,before,after,has=True):
        r=self.r
        old=Row({r.TEACHER:before}) if before is not None else None
        return Obj(meta=Obj(has_field=lambda name:has),get=lambda name:after,
                   get_doc_before_save=lambda:old)

    def test_new_change_clear_require_target_employee_access(self):
        r=self.r
        r.check_class_teacher(self._doc(None,"e",has=False))
        r.enable_relationships("APPLY")
        r.check_class_teacher(self._doc("e1","e1")) # ordinary roster edit
        r.check_class_teacher(self._doc(None,None))
        for a,b in ((None,"e1"),("e1","e2"),("e1",None)):
            with self.assertRaises(Halt):r.check_class_teacher(self._doc(a,b))
        self.reference_access.add(("select","e2"))
        with self.assertRaises(Halt):r.check_class_teacher(self._doc("e1","e2"))
        self.reference_access.add(("read","e1"))
        r.check_class_teacher(self._doc("e1","e2"))
        r.check_class_teacher(self._doc("e1",None))
        r.check_class_teacher(self._doc(None,"e2"))

    def test_permission_not_granted_and_guardian_not_assumed_unique_employee(self):
        r=self.r
        self.assertEqual(r.SCHEMA[r.REGISTER][0]["unique"],1)
        self.assertEqual(r.SCHEMA[r.REGISTER][1]["unique"],0)
        self.assertEqual(r.relationships_plan()["permission_grants"],0)
        self.assertNotIn("Instructor",str(r.TEACHER_FIELD))
        self.assertFalse(self.ddl)

if __name__=="__main__":unittest.main()

"""Isolated synthetic SQLite contract for the exact read-only Bench entrypoint.

The native Frappe clean-site canary lives in scripts/people_integrity_smoke.py.
No real records or site credentials are used here.
"""
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
from types import ModuleType, SimpleNamespace as NS
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
REGISTER = "Otkrytie Guardian Employee Link"
PATH = ROOT / "otkrytie/school_foundation/integrity.py"

class Denied(Exception):
    pass

class Field(dict):
    __getattr__ = dict.get

class IntegrityTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.session = NS(user="Administrator")
        self.register = "available"
        self.reads = []
        self.bad_schema = None
        self.queries = []
        self.db.set_trace_callback(self.queries.append)
        f = ModuleType("frappe")
        f.get_meta = self.meta
        f.get_all = self.read
        f.session = self.session
        def baseline():
            if self.session.user != "Administrator":
                raise Denied("Administrator required.")
        def stop(message):
            raise Denied(message)
        base = ModuleType("synthetic.edu.education")
        base._baseline, base._stop = baseline, stop
        reg = ModuleType("synthetic.edu.education_restricted")
        def state(*args):
            if self.register == "conflict":
                raise Denied("Unverified register.")
            return self.register
        reg._state = state
        rel = ModuleType("synthetic.edu.relationships")
        rel.REGISTER, rel.SCHEMA = REGISTER, {}
        spec = importlib.util.spec_from_file_location("synthetic.edu.integrity", PATH)
        self.m = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"frappe": f, "synthetic.edu.education": base,
                    "synthetic.edu.education_restricted": reg, "synthetic.edu.relationships": rel}):
            spec.loader.exec_module(self.m)
        for dt, fields in self.m.PEOPLE_FIELDS.items():
            self.db.execute(f'CREATE TABLE "{dt}" (name TEXT PRIMARY KEY, '+", ".join(f'"{k}" TEXT' for k in fields)+")")
        self.db.execute('CREATE TABLE "Student Guardian" (name TEXT PRIMARY KEY, parent TEXT, parenttype TEXT, parentfield TEXT, guardian TEXT, guardian_name TEXT)')
        self.db.execute(f'CREATE TABLE "{REGISTER}" (name TEXT PRIMARY KEY, guardian TEXT, employee TEXT)')
        self.people()

    def meta(self, dt, cached=False):
        fields = self.m.PEOPLE_FIELDS.get(dt, {})
        values = {k:Field(fieldtype=v) for k,v in fields.items()}
        if dt=="Student":
            values["guardians"]=Field(fieldtype="Table",options="Student Guardian")
        if dt=="Student Guardian":
            values.update(guardian=Field(fieldtype="Link",options="Guardian"),guardian_name=Field(fieldtype="Data"),relation=Field(fieldtype="Select"))
        if self.bad_schema and self.bad_schema[0]==dt:
            values[self.bad_schema[1]]=None
        structure = {"istable": dt == "Student Guardian"}
        if self.bad_schema == (dt,"virtual_table"):
            structure["is_virtual"] = 1
        return NS(get_field=values.get, get=structure.get)

    def read(self, dt, *, fields, order_by, limit_page_length):
        assert dt in set(self.m.PEOPLE_FIELDS)|{"Student Guardian",REGISTER}
        assert order_by=="name asc" and limit_page_length==0
        self.reads.append((dt, tuple(fields)))
        columns=", ".join(f'"{name}"' for name in fields)
        return [dict(r) for r in self.db.execute(f'SELECT {columns} FROM "{dt}" ORDER BY name')]

    def add(self, dt, values):
        cols=", ".join(f'"{k}"' for k in values)
        self.db.execute(f'INSERT INTO "{dt}" ({cols}) VALUES ({",".join("?" for _ in values)})',tuple(values.values()))

    def people(self):
        for n,birth in (("s1","2014-03-01"),("s2","2014-03-01"),("s3","2015-03-01"),("s4",None)):
            self.add("Student",dict(name=n,first_name="FakeChild",last_name="ExampleSurname",date_of_birth=birth))
        self.add("Guardian",dict(name="g1",guardian_name="ExampleSurname FakeParent",date_of_birth="1985-06-02",email_address="secret1@example.invalid",mobile_number="+1(202)555-0100"))
        self.add("Guardian",dict(name="g2",guardian_name="FakeParent ExampleSurname",date_of_birth="1985-06-02",email_address="secret1@example.invalid",mobile_number="1 202 555 0100"))
        self.add("Guardian",dict(name="g3",guardian_name="FakeParent ExampleSurname",date_of_birth="1986-01-01",email_address="other@example.invalid"))
        # Same contact but different name is not a candidate.
        self.add("Guardian",dict(name="g4",guardian_name="Other Adult",mobile_number="+1 202 555 0100"))
        self.add("Guardian",dict(name="g5",guardian_name="Fresh Guardian"))
        self.add("Employee",dict(name="e1",first_name="FakeParent",last_name="ExampleSurname",date_of_birth="1985-06-02",personal_email="secret1@example.invalid",cell_number="+1 (202) 555-0100"))
        self.add("Employee",dict(name="e2",first_name="FakeParent",last_name="ExampleSurname",date_of_birth="1985-06-02"))
        self.edge("r1","s1","g1")
        self.edge("r2","s2","g1")  # one guardian shared by two children, valid
        self.edge("r3","s1","g1")  # duplicate pair on same Student
        self.edge("r4","s3","g2",label="Stale cached name")
        self.edge("r5","missing","g1")
        self.edge("r6","s3","missing")
        self.edge("r7","s1","g3",parenttype="Other")
        self.edge("r8","s1","g3",parentfield="not_guardians")

    def edge(self,n,parent,guardian,label="ExampleSurname FakeParent",parenttype="Student",parentfield="guardians"):
        self.add("Student Guardian",dict(name=n,parent=parent,parenttype=parenttype,parentfield=parentfield,
                 guardian=guardian,guardian_name=label))

    def assert_no_comparison_values(self, result):
        body=json.dumps(result,ensure_ascii=False)
        for value in ("ExampleSurname","FakeChild","FakeParent","1985-06-02","2014-03-01",
                      "secret1@example.invalid","other@example.invalid", "2025550100","Stale cached name"):
            self.assertNotIn(value,body)

    def test_counts_only_and_exact_read_only_queries(self):
        before=self.db.total_changes
        self.queries.clear()
        result=self.m.review_people()
        issues=result["issues"]
        self.assertEqual(self.db.total_changes,before)
        self.assertTrue(self.queries and all(x.lstrip().upper().startswith("SELECT ") for x in self.queries))
        self.assertEqual({dt for dt,_ in self.reads},set(self.m.PEOPLE_FIELDS)|{"Student Guardian"})
        self.assertEqual(issues["duplicate_student_guardian"]["count"],1)
        self.assertEqual(issues["broken_student_guardian"]["count"],4)
        self.assertEqual(issues["stale_guardian_label"]["count"],1)
        self.assertEqual(issues["student_without_guardian"]["count"],1)
        self.assertEqual(issues["guardian_without_student"]["count"],3)
        self.assertEqual(issues["possible_duplicate_student"]["count"],1)
        self.assertEqual(issues["possible_duplicate_guardian"]["count"],1)
        self.assertEqual(issues["possible_duplicate_employee"]["count"],1)
        self.assertEqual(issues["possible_guardian_employee"]["count"],2)
        self.assertTrue(all(not i["examples"] for i in issues.values()))
        self.assert_no_comparison_values(result)
        modified=len(self.queries)
        self.assertEqual(result,self.m.review_people())
        self.assertGreater(len(self.queries),modified)

    def test_permission_or_invalid_options_fail_before_data_reads(self):
        for actor in ("Guest","secretary@test.invalid","system-manager@test.invalid"):
            self.session.user=actor
            with self.assertRaises(Denied):
                self.m.review_people(50,"REVIEW")
        self.session.user="Administrator"
        for options in (dict(max_examples=1),dict(max_examples=True,confirm="REVIEW"),
                        dict(max_examples=51,confirm="REVIEW"),dict(max_examples=-1,confirm="REVIEW"),
                        dict(max_examples="1",confirm="REVIEW")):
            with self.assertRaises(Denied):
                self.m.review_people(**options)
        self.bad_schema=("Student","guardians")
        with self.assertRaisesRegex(Denied,"metadata"):
            self.m.review_people()
        self.bad_schema=("Student Guardian","virtual_table")
        with self.assertRaisesRegex(Denied,"metadata"):
            self.m.review_people()
        self.bad_schema=None
        self.register="conflict"
        with self.assertRaisesRegex(Denied,"Unverified"):
            self.m.review_people()
        self.assertFalse(self.reads)

    def test_explicit_review_is_bounded_and_names_evidence_not_values(self):
        result=self.m.review_people(1,"REVIEW")
        self.assert_no_comparison_values(result)
        issues=result["issues"]
        row=issues["possible_duplicate_guardian"]["examples"][0]
        self.assertEqual(row["evidence"],["birth_date","email","phone"])
        self.assertEqual({r["id"] for r in row["records"]},{"g1","g2"})
        self.assertTrue(all(len(i["examples"])<=1 for i in issues.values()))
        # Large groups remain bounded even when all are possible candidates.
        for n in range(40):
            self.add("Student",dict(name="larger"+str(n),first_name="Larger",last_name="Group",date_of_birth="2014-05-01"))
        a=self.m.review_people(50,"REVIEW")["issues"]["possible_duplicate_student"]["examples"]
        big=next(x for x in a if x["record_count"]==40)
        self.assertEqual(len(big["records"]),20)

    def test_confirmed_links_suppress_only_single_exact_pair_and_flags_review(self):
        self.register="admin_only"
        self.add(REGISTER,dict(name="l1",guardian="g1",employee="e1"))
        self.add(REGISTER,dict(name="l2",guardian="g2",employee="e1"))
        self.add(REGISTER,dict(name="l3",guardian="g3",employee="e2"))
        self.add(REGISTER,dict(name="l4",guardian="missing",employee="e2"))
        self.add(REGISTER,dict(name="l5",guardian="g2",employee="e2"))
        r=self.m.review_people(50,"REVIEW")["issues"]
        self.assertEqual(r["broken_guardian_employee"]["count"],1)
        self.assertEqual(r["multiple_employee_links_for_guardian"]["count"],1)
        self.assertEqual(r["multiple_guardians_for_employee"]["count"],2)
        self.assertEqual(r["confirmed_link_birth_date_differs"]["count"],1)
        self.assertGreater(r["possible_guardian_employee"]["count"],0)
        # Isolate a known, exact one-to-one candidate. It is not a new suggestion.
        report=self.m._Report(10)
        people={dt:{} for dt in self.m.PEOPLE_FIELDS}
        people["Guardian"]={"x":{"guardian_name":"Fake Adult","date_of_birth":"1975-01-02"}}
        people["Employee"]={"y":{"first_name":"Adult","last_name":"Fake","date_of_birth":"1975-01-02"}}
        self.m._duplicates(report,people,{("x","y")})
        self.assertEqual(report.issues["possible_guardian_employee"]["count"],0)

    def test_normalization_is_conservative_and_no_name_only_matching(self):
        self.assertFalse(self.m._name("Student",{"first_name":"Only"}))
        self.assertFalse(self.m._keys("Guardian",{"guardian_name":"Two Names"}))
        self.assertEqual(self.m._phone("+7 (123) 456-78-90"),"71234567890")
        self.assertEqual(self.m._phone("8 123 456 78 90"),"81234567890")
        self.assertFalse(self.m._phone("123;456789"))
        self.assertFalse(self.m._email("Fake <x@example.test>"))
        self.assertFalse(self.m._birth("invalid"))

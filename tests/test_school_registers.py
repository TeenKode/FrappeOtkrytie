"""Pure synthetic register preparation/ACL lifecycle. No Frappe site is contacted."""
from copy import deepcopy
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace, ModuleType
import unittest
from unittest.mock import patch

class Row(dict):
    __getattr__=dict.get

class Halt(Exception):
    pass

def halt(*args):
    raise Halt()

class RegisterTest(unittest.TestCase):
    def setUp(self):
        f=self.f=ModuleType("frappe")
        self.foreign=set(); self.tables=set(); self.docs={}; self.writes=0; self.data=False
        def exists(dt, filt):
            if dt=="DocType": return filt in self.docs
            if dt in self.docs: return self.data
            return (dt,str(filt)) in self.foreign
        f.db=SimpleNamespace(db_type="mariadb",exists=exists,
            get_column_index=lambda tab,field,unique=False: unique and tab[3:] in self.tables,
            sql=lambda sql,values: [(1,)] if values[0][3:] in self.tables else [])
        def get_doc(*args):
            if len(args)==2: return self.docs[args[1]]
            d=Row(deepcopy(args[0])); d['fields']=[Row(x) for x in d.fields]; d['permissions']=[Row(x) for x in d.permissions]
            def insert():
                if not d.permissions: raise AssertionError("No fallback System Manager row permitted")
                self.docs[d.name]=d
                self.tables.add(d.name)
                self.writes+=1
            return SimpleNamespace(insert=insert)
        f.get_doc=get_doc
        f.clear_cache=lambda **kw: None
        base=ModuleType("synthetic.edu.education")
        base._baseline=lambda: None
        base._stop=halt
        base._write_guard=lambda c: None if c=="APPLY" else halt()
        loader=importlib.util.spec_from_file_location("synthetic.edu.education_restricted",Path(__file__).resolve().parents[1]/"otkrytie/school_foundation/education_restricted.py")
        self.r = importlib.util.module_from_spec(loader)
        with patch.dict(sys.modules, {"frappe": f,"synthetic.edu.education":base}):
            loader.loader.exec_module(self.r)

    def test_only_references_and_named_administrator(self):
        r=self.r
        self.assertEqual(r.restricted_plan()["registers"],{r.FILE:"available",r.ORDER:"available"})
        with self.assertRaises(Halt): r.enable_registers()
        result=r.enable_registers("APPLY")
        self.assertEqual(result["registers"],{r.FILE:"admin_only",r.ORDER:"admin_only"})
        self.assertEqual(self.writes,2)
        for dt,doc in self.docs.items():
            self.assertEqual(dict(doc.permissions[0]),r.PERM)
            self.assertEqual([x.fieldname for x in doc.fields if x.get("in_list_view")],[r.SCHEMA[dt][0]["fieldname"]])
            self.assertEqual(doc.fields[0]["unique"],1)
            self.assertTrue(all(not x["in_global_search"] and x["print_hide"] for x in doc.fields))
            self.assertFalse(doc.track_changes)
        r.enable_registers("APPLY")
        self.assertEqual(self.writes,2)

    def test_preflights_second_table_before_writing_first(self):
        self.tables.add(self.r.ORDER)
        with self.assertRaises(Halt): self.r.enable_registers("APPLY")
        self.assertEqual(self.writes,0)

    def test_permission_drift_not_replaced(self):
        self.r.enable_registers("APPLY")
        self.docs[self.r.ORDER].permissions.append(Row(role="System Manager",read=1))
        with self.assertRaises(Halt): self.r.enable_registers("APPLY")
        self.assertEqual(len(self.docs[self.r.ORDER].permissions),2)
        self.assertEqual(self.writes,2)

    def test_preserves_populated_register_on_uninstall(self):
        self.r.enable_registers("APPLY")
        self.r.guard_register_removal()
        self.data=True
        with self.assertRaises(Halt): self.r.guard_register_removal()

    def test_refuses_share_even_without_table(self):
        self.foreign.add(("DocShare",str({"share_doctype":self.r.ORDER})))
        with self.assertRaises(Halt): self.r.enable_registers("APPLY")
        self.assertFalse(self.writes)

if __name__=="__main__":
    unittest.main()

"""Run with pinned Frappe/Education importable and pinned app checkout on sys.path.

No Bench, site, data or network needed. Executes actual upstream normalizer,
Student user/customer branches, before_validate hooks, and role default filtering
against synthetic in-memory doubles. Not a substitute for a MariaDB site test.
"""
import inspect
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch

import frappe
import education
import erpnext
import hrms
from frappe.model.document import Document
from education.education.doctype.student.student import Student
from otkrytie.school_foundation import education as app


def main():
    assert {a.__name__:a.__version__ for a in (frappe, erpnext, education, hrms)} == app.PINS
    db=sqlite3.connect(":memory:")
    db.execute("create table probe (student_email_id varchar(140) unique null)")
    def converted(value):
        field=frappe._dict(fieldtype="Data", unique=1, reqd=0,not_nullable=0)
        doc=SimpleNamespace(meta=SimpleNamespace(_fields={"student_email_id":field},
                            get_valid_fields=lambda:["student_email_id"]),flags=frappe._dict())
        doc.student_email_id=value
        return Document.get_valid_dict(doc)["student_email_id"]
    for zero in (None,""," "):
        value=converted(zero)
        assert value is None
        db.execute("insert into probe values (?)",(value,))
    value=converted("learner@example.invalid")
    assert value=="learner@example.invalid"
    db.execute("insert into probe values (?)",(value,))
    try:
        db.execute("insert into probe values (?)",(value,))
    except sqlite3.IntegrityError:
        pass
    else: raise AssertionError("Unique constraint lost.")
    assert db.execute("select count(*) from probe where student_email_id is null").fetchone()==(3,)
    assert "user_creation_skip" in inspect.getsource(Student.validate_user)
    assert ".run_method(\"before_validate\")" in inspect.getsource(Document.run_before_save_methods)
    fake_db=SimpleNamespace(get_single_value=lambda *a,**kw: 1)
    with patch.object(frappe, "db", fake_db), patch.object(frappe,"get_doc") as getdoc:
        Student.validate_user(SimpleNamespace(student_email_id=None))
        Student.validate_user(SimpleNamespace(student_email_id=value))
        getdoc.assert_not_called()
    mock_customer=SimpleNamespace(name="SYN-CUSTOMER")
    new_customer=SimpleNamespace(insert=lambda:mock_customer)
    def build_doc(payload):
        assert payload["customer_name"]=="Тестовая запись"
        assert "student_email_id" not in payload and "email_id" not in payload
        return new_customer
    db_fake=SimpleNamespace(set_value=lambda *args:None)
    with (patch.object(frappe,"get_doc",build_doc),patch.object(frappe,"db",db_fake),
          patch.object(frappe, "msgprint"),patch.object(Student.create_customer.__globals__["frappe"],"_",lambda x:x),
          patch.dict(Student.create_customer.__globals__,{"_":lambda x:x})):
        Student.create_customer(SimpleNamespace(student_name="Тестовая запись", customer_group="Student",
                                                image=None, name="SYNTHETIC"))
    with (patch.object(app, "_our_mode", return_value=True), patch.object(app, "_skip_enabled",return_value=True),
          patch.object(app, "_stop",side_effect=ValueError("invalid"))):
        for value in ("kid@example.invalid", "n+1@example.invalid", None, "", " "):
            doc=type("Doc",(dict,),{"set":dict.__setitem__})(student_email_id=value)
            app.check_student(doc)
            assert doc["student_email_id"] == (value.strip() or None if value is not None else None)
        for invalid in ("unknown", "a@example.invalid,b@example.invalid", "X <a@example.invalid>"):
            doc=type("Doc",(dict,),{"set":dict.__setitem__})(student_email_id=invalid)
            try: app.check_student(doc)
            except ValueError: pass
            else: raise AssertionError("Invalid value was accepted.")
    print("Pinned 4 versions; native Frappe serializer: three nulls, unique nonblank in SQLite; native Student no-account/no-email and Customer branches: OK. No Bench/MariaDB site was used.")

if __name__=="__main__": main()

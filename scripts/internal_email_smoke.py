"""Check the optional mode on disposable CI schools only. Print no record values."""
import hashlib
import json
import sys

import frappe
from otkrytie.school_foundation import education


def digest(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def accounts():
    return digest([frappe.get_all(dt, pluck="name", order_by="name asc") for dt in ("User", "Email Queue")])


def enable():
    plan = education.email_plan()
    assert plan["skip_user_creation"] and plan["mode"] == "not_enabled"
    active = education.enable_email_mode("APPLY")
    assert active["mode"] == "active" and education.enable_email_mode("APPLY") == active
    frappe.db.commit()


def check_cards():
    assert education.email_plan()["mode"] == "active"
    # Student.user is the native portal link. Customer is a separate ERPNext record.
    rows = frappe.db.sql("SELECT name, `user`, customer FROM tabStudent WHERE student_email_id IS NULL")
    assert len(rows) == 4 and len({customer for _, _, customer in rows}) == 4
    assert all(not user and customer and frappe.db.exists("Customer", customer) for _, user, customer in rows)
    for sid, _, _ in rows:
        student = frappe.get_doc("Student", sid)
        if student.student_applicant:
            assert frappe.db.count("Program Enrollment", {"student": sid, "docstatus": 1}) == 1
        else:
            assert student.last_name == "Internal" and len(student.guardians) == 2
    settings = frappe.get_doc("Education Settings")
    settings.user_creation_skip = 0
    for attempt in (settings.save, lambda: education.disable_email_mode("APPLY")):
        try:
            attempt()
        except frappe.ValidationError:
            frappe.db.rollback()
        else:
            raise AssertionError("Internal email safeguard missing")
    assert education.email_plan()["mode"] == "active" and education.email_plan()["skip_user_creation"]
    return accounts()


def upgrade(action):
    if action == "seed":
        enable()
        before = accounts()
        guardian = frappe.db.get_value("Guardian", {"guardian_name": "Synthetic Upgrade Guardian"})
        assert guardian
        frappe.get_doc({"doctype": "Student", "first_name": "Synthetic Internal Upgrade",
                        "guardians": [{"guardian": guardian, "guardian_name": "Synthetic Upgrade Guardian",
                                       "relation": "Others"}]}).insert()
        frappe.db.commit()
        assert accounts() == before
    assert education.email_plan()["mode"] == "active"
    sid, = frappe.get_all("Student", filters={"first_name": "Synthetic Internal Upgrade"}, pluck="name")
    student = frappe.get_doc("Student", sid)
    assert student.student_email_id is None and not student.user and student.customer
    assert frappe.db.exists("Customer", student.customer)
    link, = student.guardians
    return digest([sid, student.customer, link.name, link.guardian, accounts()])


def run(site, action):
    clean = site == "school-smoke.localhost"
    if not ((clean and action in {"enable", "check"}) or
            (site == "existing-smoke.localhost" and action in {"seed", "verify"}) or
            (site == "rollback-smoke.localhost" and action == "verify")):
        raise SystemExit("Internal email probe accepts only the disposable CI sites")
    frappe.init(site=site, sites_path="sites")
    try:
        frappe.connect()
        company = "Smoke School" if clean else "Synthetic Upgrade School"
        assert frappe.get_all("Company", pluck="name") == [company]
        if not clean:
            return upgrade(action)
        assert frappe.conf.maintenance_mode
        if action == "enable":
            assert not frappe.db.sql("SELECT name FROM tabStudent WHERE student_email_id IS NULL")
            enable()
            return accounts()
        return check_cards()
    finally:
        frappe.destroy()


print("OTKRYTIE_EMAIL", run(*sys.argv[1:]))

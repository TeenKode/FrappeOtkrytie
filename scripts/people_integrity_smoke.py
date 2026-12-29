"""Native read-only integrity canary. Only the disposable clean Compose bench."""
import hashlib
import json
import sys

import frappe
from otkrytie.school_foundation import integrity, relationships
from otkrytie.school_foundation.year_move_review import verify_year_move

SITE = "school-smoke.localhost"
COMPANY = "Smoke School"
ACTOR = "secretary-smoke-ru@example.test"
TEST_NAME = "Synthetic Integrity Family"
BIRTH = "1986-04-12"


def add(dt, **fields):
    return frappe.get_doc({"doctype": dt, **fields}).insert()


def snapshot():
    # This disposable bench contains synthetic records only. Hash full rows
    # without printing them. Ensure review changes no record, ID or timestamps.
    rows = {}
    for dt in ("Student", "Guardian", "Employee", "Student Guardian", "User", relationships.REGISTER):
        if frappe.db.exists("DocType", dt):
            rows[dt] = frappe.get_all(dt, fields=["*"], order_by="name asc")
    return hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()


def run():
    assert set(frappe.get_installed_apps()) == {"frappe", "erpnext", "education", "hrms", "otkrytie"}
    assert frappe.get_all("Company", pluck="name") == [COMPANY]
    assert frappe.db.exists("User", ACTOR) and frappe.db.get_single_value("Education Settings", "user_creation_skip")
    assert not frappe.db.exists("Guardian", {"guardian_name": TEST_NAME})
    assert integrity.review_people not in frappe.whitelisted
    assert verify_year_move not in frappe.whitelisted

    g = add("Guardian", guardian_name=TEST_NAME, date_of_birth=BIRTH,
            email_address="integrity-guardian@example.invalid", mobile_number="+12025550174")
    other = add("Guardian", guardian_name=TEST_NAME, date_of_birth=BIRTH,
                email_address="integrity-guardian@example.invalid", mobile_number="+12025550174")
    gender = frappe.db.get_value("Gender", {}, "name")
    assert gender
    employee = add("Employee", first_name="Synthetic", middle_name="Integrity", last_name="Family",
                   date_of_birth=BIRTH, date_of_joining="2025-01-01", status="Active",
                   company=COMPANY, gender=gender, create_user_automatically=0)
    def guardian_row():
        return {"guardian": g.name, "guardian_name": TEST_NAME, "relation": "Others"}
    s1 = add("Student", first_name="Synthetic Integrity Child", last_name="Family",
             date_of_birth="2014-03-20", joining_date="2022-09-01",
             student_email_id="integrity-child-1@example.invalid",
             guardians=[guardian_row(), guardian_row()])
    s2 = add("Student", first_name="Synthetic Integrity Child", last_name="Family",
             date_of_birth="2014-03-20", joining_date="2022-09-01",
             student_email_id="integrity-child-2@example.invalid", guardians=[guardian_row()])
    # Native reciprocal view is derived, not independently stored.
    inverse = frappe.get_doc("Guardian", g.name).students
    assert {row.student for row in inverse} == {s1.name, s2.name}
    assert len(inverse) == 3

    before = snapshot()
    aggregate = integrity.review_people()
    assert aggregate["guardian_employee_register"] == "available"
    assert aggregate["issues"]["duplicate_student_guardian"]["count"] == 1
    assert aggregate["issues"]["possible_duplicate_student"]["count"] == 1
    assert aggregate["issues"]["possible_duplicate_guardian"]["count"] == 1
    assert aggregate["issues"]["possible_guardian_employee"]["count"] == 1
    assert all(not item["examples"] for item in aggregate["issues"].values())
    detailed = integrity.review_people(10, "REVIEW")
    examples = detailed["issues"]["possible_guardian_employee"]["examples"]
    assert len(examples) == 1
    assert {r["id"] for r in examples[0]["records"]} == {g.name, other.name, employee.name}
    assert examples[0]["evidence"] == ["birth_date"]
    serialized = json.dumps(detailed)
    assert all(x not in serialized for x in (TEST_NAME, BIRTH, "integrity-guardian@example.invalid", "+12025550174"))
    try:
        frappe.set_user(ACTOR)
        assert "Administrator" not in frappe.get_roles()
        try:
            integrity.review_people(1, "REVIEW")
        except frappe.PermissionError:
            pass
        else:
            raise AssertionError("Ordinary native secretary reached the administrator review")
        try:
            verify_year_move("Synthetic import", "0" * 64)
        except frappe.PermissionError:
            pass
        else:
            raise AssertionError("Ordinary native secretary reached the year move review")
    finally:
        frappe.set_user("Administrator")
    assert snapshot() == before

    # Exercise an existing opt-in register on this isolated synthetic site.
    # Creation is fixture setup only; the audited function remains read-only.
    frappe.conf.maintenance_mode = 1
    relationships.enable_relationships("APPLY")
    add(relationships.REGISTER, guardian=g.name, employee=employee.name)
    before = snapshot()
    reviewed = integrity.review_people(10, "REVIEW")
    assert reviewed["guardian_employee_register"] == "admin_only"
    assert reviewed["records"][relationships.REGISTER] == 1
    # Group has another Guardian, so still needs review; no assumption or merge.
    assert reviewed["issues"]["possible_guardian_employee"]["count"] == 1
    assert reviewed["merges_performed"] == 0 and snapshot() == before
    print("Native school integrity: exact duplicate edge, shared guardian, candidate evidence, ID limits, ordinary-role denial, no record changes.")


if __name__ == "__main__":
    if sys.argv[1:] != [SITE]:
        raise SystemExit("Only the disposable clean-site fixture is accepted")
    frappe.init(site=SITE, sites_path="sites")
    try:
        frappe.connect()
        frappe.set_user("Administrator")
        run()
    finally:
        frappe.destroy()

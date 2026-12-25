"""Synthetic native dev9 -> dev10 fixture. Called only inside disposable Compose benches.

No production or real data, no role grants, no outbound communication. Every
stage prints only a hash of the synthetic state (never arbitrary document data).
"""
import hashlib
import json
import sys

import frappe
import otkrytie

COMPANY = "Synthetic Upgrade School"
GROUP_NAME = "Synthetic Upgrade Class 10"
PROGRAM_NAME = "Synthetic Upgrade Program 10"
YEAR_NAME = "Synthetic Upgrade Year 10"
OPERATOR = "upgrade-operator@example.test"
REGISTER = "Otkrytie Guardian Employee Link"
TEACHER = "custom_otkrytie_class_teacher"
PRIOR_REGISTER = "Otkrytie Student File"
EMP_FILTERS = {"first_name": "Synthetic", "last_name": "Relationship Employee"}
STUDENT_FILTERS = {"first_name": "Synthetic", "last_name": "Upgrade Student"}
GUARDIAN_FILTERS = {"guardian_name": "Synthetic Upgrade Guardian"}


def exactly_one(doctype, filters):
    ids = frappe.get_all(doctype, filters=filters, pluck="name", limit=2)
    assert len(ids) == 1, f"Expected exactly one synthetic {doctype}"
    return frappe.get_doc(doctype, ids[0])


def add(doctype, **values):
    return frappe.get_doc({"doctype": doctype, **values}).insert()


def counts():
    return {dt: frappe.db.count(dt) for dt in ("Employee", "Student", "Guardian", "Student Group",
            "Instructor", "Course Schedule", "Student Attendance", "Assessment Result", "User", "Customer")}


def absent():
    assert not frappe.get_meta("Student Group", cached=False).has_field(TEACHER)
    assert not frappe.db.exists("DocType", REGISTER)
    assert not frappe.db.exists("Custom Field", {"dt": "Student Group", "fieldname": TEACHER})


def old_state():
    from otkrytie.school_foundation import education_restricted

    assert education_restricted.restricted_plan()["registers"][PRIOR_REGISTER] == "admin_only"
    student = exactly_one("Student", STUDENT_FILTERS)
    guardian = exactly_one("Guardian", GUARDIAN_FILTERS)
    employee = exactly_one("Employee", EMP_FILTERS)
    group = exactly_one("Student Group", {"student_group_name": GROUP_NAME})
    prior = exactly_one(PRIOR_REGISTER, {"student": student.name})
    assert prior.file_number == "SYN-0001"
    assert employee.employee_name == "Synthetic Middle Relationship Employee"
    assert not employee.user_id
    assert group.group_based_on == "Batch" and group.max_strength == 20
    assert len(group.students) == 1 and group.students[0].student == student.name
    assert guardian.name in [row.guardian for row in student.guardians]
    roles = sorted(frappe.get_roles(OPERATOR))
    assert "Academics User" in roles and not set(roles) & {"HR User", "HR Manager", "System Manager", "Administrator"}
    return {
        "employee": employee.name, "group": group.name, "student": student.name, "guardian": guardian.name,
        "old_register": prior.name, "old_register_value": prior.file_number,
        "group_student": group.students[0].name, "roles": roles, "counts": counts(),
    }


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def seed():
    from otkrytie.school_foundation import education_restricted

    absent()
    student = exactly_one("Student", STUDENT_FILTERS)
    pre_users = frappe.db.count("User")
    gender = frappe.db.get_value("Gender", {}, "name")
    assert gender
    add("Employee", **EMP_FILTERS, middle_name="Middle", gender=gender, company=COMPANY,
        status="Active", date_of_birth="1990-01-01", date_of_joining="2025-09-01",
        create_user_automatically=0)
    year = add("Academic Year", academic_year_name=YEAR_NAME,
               year_start_date="2026-09-01", year_end_date="2027-06-30")
    program = add("Program", program_name=PROGRAM_NAME)
    add("Student Group", student_group_name=GROUP_NAME, academic_year=year.name, program=program.name,
        group_based_on="Batch", max_strength=20, students=[{"student": student.name, "active": 1}])
    assert frappe.db.count("User") == pre_users
    assert education_restricted.enable_registers("APPLY")["registers"][PRIOR_REGISTER] == "admin_only"
    add(PRIOR_REGISTER, student=student.name, file_number="SYN-0001")
    frappe.db.commit()
    absent()
    return old_state()


def active_state():
    from otkrytie.school_foundation import relationships

    old = old_state()
    plan = relationships.relationships_plan()
    assert plan["class_teacher"] == "already_present" and plan["guardian_employee_link"] == "admin_only"
    assert frappe.db.get_value("Student Group", old["group"], TEACHER) == old["employee"]
    link = exactly_one(REGISTER, {"guardian": old["guardian"]})
    assert link.employee == old["employee"]
    assert not frappe.has_permission(REGISTER, "read", doc=link.name, user=OPERATOR)
    return old, {"record": link.name, "guardian": link.guardian, "employee": link.employee}


def activate():
    from otkrytie.school_foundation import relationships

    absent()  # installing/migrating alone must not create either addition
    old = old_state()
    permissions_before = {dt: frappe.db.count(dt) for dt in ("Custom DocPerm", "DocShare", "Has Role")}
    initial = relationships.relationships_plan()
    assert initial["class_teacher"] == initial["guardian_employee_link"] == "available"
    first = relationships.enable_relationships("APPLY")
    assert first == relationships.enable_relationships("APPLY")
    assert first["permission_grants"] == first["records_seeded"] == 0
    group = frappe.get_doc("Student Group", old["group"])
    group.set(TEACHER, old["employee"])
    group.save()
    link = add(REGISTER, guardian=old["guardian"], employee=old["employee"])
    assert {dt: frappe.db.count(dt) for dt in permissions_before} == permissions_before
    frappe.db.commit()
    # The actual native form save must permit ordinary class edits but not
    # clearing a reference to an Employee invisible to the writer.
    try:
        frappe.set_user(OPERATOR)
        assert not frappe.has_permission("Employee", "read", doc=old["employee"])
        assert not frappe.has_permission("Employee", "select", doc=old["employee"])
        assert not frappe.has_permission(REGISTER, "read", doc=link.name)
        normal = frappe.get_doc("Student Group", group.name)
        normal.max_strength = 21
        normal.save()
        assert frappe.db.get_value("Student Group", group.name, TEACHER) == old["employee"]
        normal.max_strength = 20
        normal.save()
        frappe.db.savepoint("role_guard")
        forbidden = frappe.get_doc("Student Group", group.name)
        forbidden.set(TEACHER, None)
        try:
            forbidden.save()
        except frappe.PermissionError:
            frappe.db.rollback(save_point="role_guard")
        else:
            raise AssertionError("Ordinary group editor could clear invisible employee")
    finally:
        frappe.set_user("Administrator")
    frappe.db.commit()
    result = active_state()
    assert result[0] == old
    return result


def run(site, action):
    assert (site, action) in {
        ("existing-smoke.localhost", "seed"), ("existing-smoke.localhost", "activate"),
        ("existing-smoke.localhost", "verify"), ("rollback-smoke.localhost", "rollback"),
    }, "Only disposable Compose site/action pairs are accepted."
    expected = "0.1.0.dev9" if action in {"seed", "rollback"} else "0.1.0.dev10"
    assert otkrytie.__version__ == expected
    frappe.init(site=site, sites_path="sites")
    try:
        frappe.connect()
        frappe.set_user("Administrator")
        assert frappe.db.exists("Company", COMPANY), "Not the synthetic school fixture"
        if action == "seed":
            print("OTKRYTIE_RELATIONSHIP " + digest(seed()))
        elif action == "rollback":
            absent()
            print("OTKRYTIE_RELATIONSHIP " + digest(old_state()))
        else:
            prior, current = activate() if action == "activate" else active_state()
            print("OTKRYTIE_RELATIONSHIP " + digest(prior) + " " + digest(current))
    finally:
        frappe.destroy()


if __name__ == "__main__":
    run(*sys.argv[1:3])

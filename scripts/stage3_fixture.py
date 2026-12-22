"""Isolated Stage 3 fixture; no permanent app rules, invitations or HR records."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sys


SITE = "stage3-synthetic.localhost"
ROLE = "Stage3 Synthetic Reader"
ACTORS = {
    "a": "stage3-reader-a@example.com",
    "b": "stage3-reader-b@example.com",
    "none": "stage3-reader-none@example.com",
}
FIELD = "otkrytie_stage3_department"
PROTECTED_FIELDS = ("student_email_id", "guardians", "student_mobile_number")
GUARDIAN_EMAIL = "stage3-native-guardian@example.com"
FORBIDDEN_ROLES = {"Administrator", "System Manager", "Academics User", "Student", "Instructor",
                   "HR User", "HR Manager", "Employee", "Accounts User", "Education Manager"}


def positive_scope(assignments, unit_of_student):
    """CI helper: explicit Department assignment produces positive record grants only."""
    return {actor: sorted(student for student, unit in unit_of_student.items() if department and unit == department)
            for actor, department in assignments.items()}


def require_lab():
    if (os.environ.get("OTKRYTIE_STAGE3_LAB") != "1"
            or os.environ.get("OTKRYTIE_STAGE3_SITE") != SITE
            or not re.fullmatch(r"otkrytie-stage3-[0-9a-f]{16}", os.environ.get("OTKRYTIE_STAGE3_PROJECT", ""))):
        raise SystemExit("This test requires the disposable Stage 3 Compose project and synthetic site.")
    import frappe
    frappe.init(site=SITE, sites_path="sites")
    if frappe.conf.get("otkrytie_stage3_fixture") != os.environ["OTKRYTIE_STAGE3_PROJECT"]:
        frappe.destroy()
        raise SystemExit("The site doesn't carry this disposable Compose project's fixture marker.")
    frappe.connect()
    frappe.set_user("Administrator")
    if set(frappe.get_installed_apps()) != {"frappe", "erpnext", "education", "hrms"}:
        frappe.destroy()
        raise SystemExit("Expected the unchanged four-app synthetic baseline.")
    return frappe


def one(frappe, dt, filters):
    names = frappe.get_all(dt, filters=filters, pluck="name", limit_page_length=2)
    if len(names) != 1:
        raise AssertionError(f"Expected one synthetic {dt}, got {len(names)}")
    return frappe.get_doc(dt, names[0])


def reader_contract(frappe, state, expected):
    from frappe.permissions import can_export

    for actor, login in ACTORS.items():
        frappe.set_user(login)
        try:
            roles = set(frappe.get_roles())
            if ROLE not in roles or FORBIDDEN_ROLES & roles:
                raise AssertionError(f"{actor}: unexpected effective roles {sorted(roles)}")
            for label, row in state["students"].items():
                allowed = label in expected[actor]
                doc = frappe.get_doc("Student", row["name"])
                if bool(frappe.has_permission("Student", "read", doc=doc)) != allowed:
                    raise AssertionError(f"{actor}: unexpected native Student read decision for {label}")
                for action in ("write", "delete", "share"):
                    if frappe.has_permission("Student", action, doc=doc):
                        raise AssertionError(f"{actor}: unexpected {action} on {label}")
            for dt, action in (("Student", "create"), ("Guardian", "read"), ("Employee", "read"), ("Customer", "read")):
                if frappe.has_permission(dt, action):
                    raise AssertionError(f"{actor}: unexpected {action} on {dt}")
            if can_export("Student", raise_exception=False):
                raise AssertionError(f"{actor}: export must not be granted")
        finally:
            frappe.set_user("Administrator")


def fixture_state(frappe):
    guardian = one(frappe, "Guardian", {"guardian_name": "Synthetic Stage3 Shared Guardian"})
    if guardian.email_address != GUARDIAN_EMAIL or frappe.db.exists("User", GUARDIAN_EMAIL):
        raise AssertionError("The native guardian must retain only the synthetic contact, without a login")
    result = {"guardian": guardian.name, "students": {}}
    for label in ("a", "b", "unassigned"):
        student = one(frappe, "Student", {"first_name": "SyntheticStage3", "last_name": label})
        if student.get("user") or guardian.get("user"):
            raise AssertionError("Native records must not acquire an account.")
        if frappe.db.exists("User", student.student_email_id):
            raise AssertionError("Synthetic student email unexpectedly acquired a login")
        attachment = one(frappe, "File", {
            "attached_to_doctype": "Student", "attached_to_name": student.name,
            "is_private": 1, "file_name": f"stage3-scope-{label}.txt",
        })
        body = Path(attachment.get_full_path()).read_bytes()
        if body != f"Synthetic Stage3 private attachment {label}.\n".encode():
            raise AssertionError(f"Unexpected synthetic fixture file: {label}")
        relations = [r.guardian for r in student.guardians]
        if relations != ([guardian.name] if label in {"a", "b"} else []):
            raise AssertionError("Unexpected native family links")
        result["students"][label] = {
            "name": student.name,
            "unit": student.get(FIELD),
            "label": student.student_name,
            "file_url": attachment.file_url,
            "file_sha256": hashlib.sha256(body).hexdigest(),
            "guardians": relations,
        }
    return result


def seed(frappe):
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
    from frappe.custom.doctype.property_setter.property_setter import make_property_setter

    if frappe.db.exists("Role", ROLE):
        raise AssertionError("Synthetic fixture must be seeded on a fresh site.")
    frappe.flags.mute_emails = True
    frappe.db.set_single_value("Education Settings", "user_creation_skip", 1)
    groups = frappe.get_all("Company", pluck="name", limit_page_length=2)
    if len(groups) != 1:
        raise AssertionError("Expected one synthetic legal company.")
    company = groups[0]
    parent = frappe.get_doc({"doctype": "Department", "department_name": "Stage3 Synthetic Scope",
                             "company": company, "is_group": 1}).insert().name
    departments = {k: frappe.get_doc({"doctype": "Department", "department_name": f"Stage3 Unit {k.upper()}",
                    "company": company, "parent_department": parent, "is_group": 0}).insert().name for k in ("a", "b")}
    building = frappe.get_doc({"doctype": "Location", "location_name": "Stage3 Synthetic Building",
                               "is_group": 1}).insert().name
    place = frappe.get_doc({"doctype": "Location", "location_name": "Stage3 Synthetic Physical Room",
                            "parent_location": building}).insert().name
    room = frappe.get_doc({"doctype": "Room", "room_name": "Stage3 Synthetic Timetable Room",
                           "room_number": "A-01", "seating_capacity": 12}).insert().name
    if len({*departments.values(), building, place, room}) != 5:
        raise AssertionError("Unit, physical place and timetable room must be distinct native records")
    create_custom_fields({"Student": [{
        "fieldname": FIELD, "label": "Synthetic Stage3 Unit", "fieldtype": "Link",
        "options": "Department", "insert_after": "student_email_id", "read_only": 1,
    }]})
    for field in PROTECTED_FIELDS:
        make_property_setter("Student", field, "permlevel", 1, "Int")
    frappe.get_doc({"doctype": "Role", "role_name": ROLE, "is_custom": 1, "desk_access": 1}).insert()
    for key, actor in ACTORS.items():
        secret = os.environ[f"OTKRYTIE_STAGE3_PASSWORD_{key.upper()}"]
        if len(secret) < 20:
            raise AssertionError("Short synthetic password")
        frappe.get_doc({"doctype": "User", "email": actor, "first_name": f"Stage3 Reader {key}",
                        "user_type": "System User", "send_welcome_email": 0, "follow_shared_documents": 0,
                        "new_password": secret, "roles": [{"role": ROLE}]}).insert()
    guardian = frappe.get_doc({"doctype": "Guardian", "guardian_name": "Synthetic Stage3 Shared Guardian",
                              "email_address": GUARDIAN_EMAIL}).insert()
    for label in ("a", "b", "unassigned"):
        student = frappe.get_doc({
            "doctype": "Student", "first_name": "SyntheticStage3", "last_name": label,
            "student_email_id": f"stage3-native-student-{label}@example.com",
            "student_mobile_number": "+12025550143", FIELD: departments.get(label),
            "guardians": [{"guardian": guardian.name, "guardian_name": guardian.guardian_name, "relation": "Others"}]
            if label in {"a", "b"} else [],
        }).insert()
        frappe.get_doc({"doctype": "File", "file_name": f"stage3-scope-{label}.txt", "is_private": 1,
                        "attached_to_doctype": "Student", "attached_to_name": student.name,
                        "content": f"Synthetic Stage3 private attachment {label}.\n"}).insert()
    state = fixture_state(frappe)
    assigned = positive_scope({**departments, "none": None},
                              {label: row["unit"] for label, row in state["students"].items()})
    if assigned != {"a": ["a"], "b": ["b"], "none": []}:
        raise AssertionError("Wrong synthetic grant policy")
    # For this tiny fixture only, existing native explicit read shares are the
    # positive grant. No general Student read role or automatic grant exists.
    for actor, records in assigned.items():
        for label in records:
            share = frappe.share.add_docshare("Student", state["students"][label]["name"], user=ACTORS[actor],
                                              read=1, write=0, submit=0, share=0, everyone=0, notify=0)
            if not share.read or share.write or share.share or share.everyone:
                raise AssertionError("Synthetic grant is not private read-only")
    frappe.db.commit()
    reader_contract(frappe, state, assigned)


def verify_or_revoke(frappe, revoke):
    state = fixture_state(frappe)
    if revoke:
        a = state["students"]["a"]["name"]
        frappe.share.remove("Student", a, ACTORS["a"])
        frappe.db.commit()
        if frappe.share.get_shared("Student", user=ACTORS["a"]):
            raise AssertionError("A still possesses a positive grant after revocation.")
    reader_contract(frappe, state, {"a": [] if revoke else ["a"], "b": ["b"], "none": []})
    # Read the persisted records and file bytes after permission changes, not
    # just the snapshot taken before revocation.
    return fixture_state(frappe)


def main():
    action = sys.argv[1]
    if action not in {"seed", "snapshot", "revoke"}:
        raise SystemExit("Expected seed, snapshot or revoke.")
    frappe = require_lab()
    try:
        if action == "seed":
            seed(frappe)
            state = fixture_state(frappe)
        else:
            state = verify_or_revoke(frappe, action == "revoke")
        print("OTKRYTIE_STAGE3_STATE " + json.dumps(state, ensure_ascii=True, sort_keys=True))
    finally:
        frappe.destroy()


if __name__ == "__main__":
    main()

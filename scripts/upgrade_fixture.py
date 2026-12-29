"""Synthetic CI fixture. The caller pipes this script into a private Compose bench."""
import hashlib
import json
from pathlib import Path
import sys

import frappe

site, action = sys.argv[1:3]
if site not in {"existing-smoke.localhost", "rollback-smoke.localhost"}:
    raise SystemExit("Only disposable CI site names are accepted.")
frappe.init(site=site, sites_path="sites")
frappe.connect()
frappe.set_user("Administrator")


def exactly_one(doctype, filters):
    names = frappe.get_all(doctype, filters=filters, pluck="name", limit=2)
    if len(names) != 1:
        raise AssertionError(f"Expected exactly one synthetic {doctype} record, got {len(names)}")
    return frappe.get_doc(doctype, names[0])


def state():
    student = exactly_one("Student", {"first_name": "Synthetic", "last_name": "Upgrade Student"})
    guardian = exactly_one("Guardian", {"guardian_name": "Synthetic Upgrade Guardian"})
    user = frappe.get_doc("User", "upgrade-operator@example.test")
    roles = sorted(frappe.get_roles(user.name))
    if "Academics User" not in roles or {"System Manager", "Education Manager", "Administrator"} & set(roles):
        raise AssertionError("Synthetic operator permissions changed")
    room = exactly_one("Room", {"room_name": "Synthetic Upgrade Classroom"})
    location = exactly_one("Location", {"location_name": "Synthetic Upgrade Location"})
    if frappe.get_meta("Location").has_field("custom_otkrytie_room"):
        raise AssertionError("The optional room link must not appear on an ordinary upgrade")
    result = {
        "room": [room.name, room.room_number, room.seating_capacity],
        "location": [location.name, location.parent_location],
        "operator": [user.name, user.enabled, user.language, sorted(r.role for r in user.roles), roles],
        "student_id": student.name,
        "guardian_id": guardian.name,
        "relations": [(r.guardian, r.relation) for r in student.guardians],
        "student_note": student.get("student_mobile_number"),
        "attachments": {},
    }
    for private in (0, 1):
        doc = exactly_one("File", {
            "attached_to_doctype": "Student",
            "attached_to_name": student.name,
            "is_private": private,
            "file_name": f"upgrade-fixture-{private}.txt",
        })
        content = Path(frappe.get_site_path(doc.file_url.lstrip("/"))).read_bytes() if private else Path(
            frappe.get_site_path("public", doc.file_url.lstrip("/"))).read_bytes()
        expected = f"Synthetic school attachment {private}. No personal data.\n".encode()
        if content != expected:
            raise AssertionError("Unexpected fixture attachment content")
        result["attachments"][str(private)] = [doc.name, doc.file_url, hashlib.sha256(content).hexdigest()]
    return result


try:
    installed = frappe.get_installed_apps()
    expected = {"frappe", "erpnext", "education", "hrms"}
    if action == "updated":
        expected.add("otkrytie")
    if len(installed) != len(expected) or set(installed) != expected:
        raise AssertionError(f"Unexpected installed apps for {action}: {sorted(installed)}")

    if action == "seed":
        # Do not create a portal account or send a welcome email from this synthetic site.
        frappe.db.set_single_value("Education Settings", "user_creation_skip", 1)
        frappe.get_doc({
            "doctype":"User", "email":"upgrade-operator@example.test", "first_name":"Synthetic Operator",
            "language":"ru","enabled":1,"send_welcome_email":0,"user_type":"System User",
            "roles":[{"role":"Academics User"}],
        }).insert()
        frappe.get_doc({"doctype": "Room", "room_name": "Synthetic Upgrade Classroom",
                        "room_number": "101", "seating_capacity": "24"}).insert()
        frappe.get_doc({"doctype": "Location", "location_name": "Synthetic Upgrade Location"}).insert()
        guardian = frappe.get_doc({
            "doctype": "Guardian", "guardian_name": "Synthetic Upgrade Guardian"
        }).insert()
        student = frappe.get_doc({
            "doctype": "Student", "first_name": "Synthetic", "last_name": "Upgrade Student",
            "student_email_id": "synthetic.upgrade@example.invalid",
            "student_mobile_number": "+12025550142",
            "guardians": [{"guardian": guardian.name, "guardian_name": guardian.guardian_name, "relation": "Others"}],
        }).insert()
        for private in (0, 1):
            frappe.get_doc({
                "doctype": "File", "file_name": f"upgrade-fixture-{private}.txt", "is_private": private,
                "attached_to_doctype": "Student", "attached_to_name": student.name,
                "content": f"Synthetic school attachment {private}. No personal data.\n",
            }).insert()
        frappe.db.commit()
    elif action not in {"old", "updated"}:
        raise AssertionError("Unknown fixture action")
    print("OTKRYTIE_FIXTURE " + json.dumps(state(), ensure_ascii=True, sort_keys=True))
finally:
    frappe.destroy()

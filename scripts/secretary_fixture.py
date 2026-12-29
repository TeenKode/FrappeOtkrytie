"""Seed prerequisite records only, on the disposable clean-site CI bench."""
from datetime import timedelta
import json
import os
import re
import sys

import frappe
from frappe.utils import getdate
from frappe.utils.password import update_password

SITE = "school-smoke.localhost"
ROLE = "Academics User"


def add(doctype, **fields):
    return frappe.get_doc({"doctype": doctype, **fields}).insert()


def seed(password):
    if set(frappe.get_installed_apps()) != {"frappe", "erpnext", "education", "hrms", "otkrytie"}:
        raise RuntimeError("Expected the fresh synthetic five-app bench")
    if frappe.get_all("Company", pluck="name") != ["Smoke School"]:
        raise RuntimeError("Expected only the synthetic Setup Wizard company")
    if not frappe.db.exists("Role", ROLE) or not frappe.db.get_value("Role", ROLE, "desk_access"):
        raise RuntimeError("Pinned Education fixture lacks the native Desk role; no role was changed")
    if frappe.db.exists("Academic Year", "Synthetic Secretary Academic Year"):
        raise RuntimeError("This fixture must run only once on a fresh disposable site")

    today = getdate()
    start, end = today - timedelta(days=120), today + timedelta(days=120)
    year = add("Academic Year", academic_year_name="Synthetic Secretary Academic Year",
               year_start_date=start, year_end_date=end)
    program = add("Program", program_name="Synthetic Secretary Program")
    holiday = add("Holiday List", holiday_list_name="Synthetic Secretary Calendar",
                  from_date=start, to_date=end)
    frappe.db.set_value("Company", "Smoke School", "default_holiday_list", holiday.name)
    frappe.db.set_single_value("Education Settings", "user_creation_skip", 1)

    cases = {}
    for lang in ("ru", "en"):
        batch = add("Student Batch Name", batch_name=f"Synthetic Secretary Cohort {lang.upper()}")
        # Stock User rejects .invalid during a normal login-capable insert.
        # This reserved synthetic domain still never receives mail.
        user_name = f"secretary-smoke-{lang}@example.test"
        user = add("User", email=user_name, first_name="Synthetic Secretary",
                   last_name=lang.upper(), language=lang, enabled=1, send_welcome_email=0,
                   user_type="System User", roles=[{"role": ROLE}])
        update_password(user.name, password)
        roles = set(frappe.get_roles(user.name))
        if ROLE not in roles or {"System Manager", "Education Manager", "Administrator"} & roles:
            raise RuntimeError("Secretary fixture must not receive administrator or Education Manager roles")
        student = add("Student", first_name="Synthetic Student", last_name=lang.upper(),
                      student_email_id=f"secretary-student-{lang}@example.invalid")
        cases[lang] = {"user": user.name, "student": student.name, "batch": batch.name,
                       "group": f"Synthetic Secretary Group {lang.upper()}"}
    frappe.db.commit()
    return {"cases": cases, "date": today.isoformat(), "year": year.name,
            "program": program.name}


def main():
    if sys.argv[1:] != [SITE]:
        raise SystemExit("Secretary fixture accepts only the disposable clean-site name")
    password = os.environ.get("SMOKE_SECRETARY_PASSWORD", "")
    if not re.fullmatch(r"[0-9a-f]{48}", password):
        raise SystemExit("Expected the disposable CI credential")
    frappe.init(site=SITE, sites_path="sites")
    try:
        frappe.connect()
        frappe.set_user("Administrator")
        print("OTKRYTIE_SECRETARY " + json.dumps(seed(password), ensure_ascii=True, sort_keys=True))
    finally:
        frappe.destroy()


if __name__ == "__main__":
    main()

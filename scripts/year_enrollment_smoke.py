"""Rehearse the annual move on the disposable secretary fixture, never a school site."""
from datetime import timedelta
import sys

import frappe
from frappe.core.doctype.data_import.data_import import get_preview_from_template, start_import
from frappe.utils import cint, getdate

from otkrytie.school_foundation.year_move import plan_year_move
from otkrytie.school_foundation.year_move_review import verify_year_move

SITE = "school-smoke.localhost"
SOURCE = "Synthetic Secretary Academic Year"
TARGET = "Synthetic Next Academic Year"


def add(doctype, **fields):
    return frappe.get_doc({"doctype": doctype, **fields}).insert()


def snapshot():
    return [
        frappe.get_all(dt, fields=fields.split(), order_by="name asc")
        for dt, fields in (
            ("Student", "name joining_date date_of_leaving modified"),
            ("Program Enrollment", "name docstatus enrollment_date student student_batch_name modified"),
            ("Student Group", "name academic_year program batch modified"),
            ("Student Group Student", "name parent student idx active group_roll_number"),
        )
    ]


def run():
    assert set(frappe.get_installed_apps()) == {"frappe", "erpnext", "education", "hrms", "otkrytie"}
    assert frappe.get_all("Company", pluck="name") == ["Smoke School"]
    assert frappe.db.exists("Academic Year", SOURCE) and not frappe.db.exists("Academic Year", TARGET)
    assert plan_year_move not in frappe.whitelisted and verify_year_move not in frappe.whitelisted
    old = [frappe.get_doc("Student Group", "Synthetic Secretary Group " + lang) for lang in ("RU", "EN")]
    assert all(g.academic_year == SOURCE and len(g.students) == 2 for g in old)
    assert old[0].batch != old[1].batch
    first = getdate(frappe.db.get_value("Academic Year", SOURCE, "year_end_date")) + timedelta(days=1)
    year = add("Academic Year", academic_year_name=TARGET, year_start_date=first,
               year_end_date=first + timedelta(days=364)).name
    program = add("Program", program_name="Synthetic Next Program").name
    target = dict(name="Synthetic Next Class", program=program, batch=old[0].batch)
    params = dict(source_year=SOURCE, target_year=year, targets=[target], include_csv=True, routes=[
        dict(source=old[0].name, target=target["name"]),
        dict(source=old[1].name, target=None, reason="Graduation"),
    ])
    ids = [row.student for row in old[0].students]
    try:
        frappe.set_user("secretary-smoke-ru@example.test")
        try:
            plan_year_move(**params)
        except frappe.PermissionError:
            pass
        else:
            raise AssertionError("Ordinary secretary reached the year move planner")
    finally:
        frappe.set_user("Administrator")

    # Only the disposable fixture sets this option. Use Education's own save
    # handler so the native validator also sees the effective default.
    settings = frappe.get_doc("Education Settings")
    assert not cint(settings.validate_batch) and cint(settings.user_creation_skip)
    settings.validate_batch = 1
    settings.save()
    assert cint(frappe.defaults.get_defaults().validate_batch)
    docs = [add("Program Enrollment", student=sid, academic_year=year, program=program,
                student_batch_name=target["batch"], enrollment_date=first) for sid in ids]
    docs[0].submit()
    blocked = plan_year_move(**params)
    assert blocked["status"] == "blocked" and "csv" not in blocked
    assert blocked["issues"] == [dict(code="missing_enrollment", target=target["name"], student=ids[1],
                                      program=program, batch=target["batch"])], blocked["issues"]
    docs[1].submit()
    wrong = plan_year_move(**{**params, "targets": [dict(target, batch=old[1].batch)]})
    assert "csv" not in wrong and [i["student"] for i in wrong["issues"]] == ids
    frappe.db.commit()
    frappe.db.sql("START TRANSACTION READ ONLY")
    try:
        before = snapshot()
        plan = plan_year_move(**params)
        assert plan["status"] == "ready" and plan["require_enrollments"], plan["issues"]
        assert plan == plan_year_move(**params) and len(plan["excluded"]) == 2
    finally:
        frappe.db.rollback()

    imp = add("Data Import", reference_doctype="Student Group", import_type="Insert New Records", mute_emails=1)
    file = add("File", file_name="synthetic-next-class.csv", content=plan["csv"].encode("utf-8-sig"),
               is_private=1, attached_to_doctype="Data Import", attached_to_name=imp.name, attached_to_field="import_file")
    imp.import_file = file.file_url
    imp.save()
    assert not get_preview_from_template(imp.name)["warnings"]
    frappe.db.commit()
    start_import(imp.name)  # Run the native queue worker synchronously on the test bench.
    imp.reload()
    assert imp.status == "Success", imp.status
    frappe.db.commit()
    frappe.db.sql("START TRANSACTION READ ONLY")
    try:
        args = dict(data_import=imp.name, csv_sha256=plan["csv_sha256"],
                    require_enrollments=plan["require_enrollments"])
        report = verify_year_move(**args)
        assert report["status"] == "verified" and report["members"] == 2, report
        assert report == verify_year_move(**args)
        replay = plan_year_move(**params)
        assert "csv" not in replay and any(i["code"] == "target_exists" for i in replay["issues"])
        students, enrollments, groups, rows = snapshot()
        assert [students, enrollments] == before[:2]
        assert [g for g in groups if g.name != target["name"]] == before[2]
        assert [row for row in rows if row.parent != target["name"]] == before[3]
        assert cint(frappe.db.get_single_value("Education Settings", "validate_batch", cache=False))
    finally:
        frappe.db.rollback()

    frappe.get_doc("Program Enrollment", docs[1].name).cancel()
    drift = verify_year_move(**args)
    assert drift["status"] == "blocked" and drift["issues"] == blocked["issues"], drift
    frappe.db.rollback()
    assert verify_year_move(**args) == report
    print("Annual move with native batch validation passed. Draft, wrong batch, replay and cancellation blocked. "
          "Original groups, student dates and enrollments preserved.")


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

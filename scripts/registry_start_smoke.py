"""Exercise real native import on a disposable, synthetic five-app Bench site."""

import csv
import io
import json
import os
import sys

import frappe
from frappe.core.doctype.data_import.data_import import form_start_import, get_preview_from_template
from frappe.core.doctype.data_import.exporter import Exporter

from otkrytie import __version__
from otkrytie.school_foundation.education import enable_email_mode
from otkrytie.school_foundation.family_import import review_guardian_update
from otkrytie.school_foundation.registry_start import inspect_registry

SITE = "school-smoke.localhost"
TECHNICAL = False
TABLES = ("Employee", "Guardian", "Student", "Student Guardian", "User", "Instructor", "Customer",
          "Program Enrollment", "Course Enrollment", "Sales Invoice")


def new(dt, **fields):
    return frappe.get_doc({"doctype": dt, **fields}).insert()


def counts():
    return {dt: frappe.db.count(dt) for dt in TABLES}


def template(dt, fields, existing=None):
    rows = Exporter(dt, fields, export_data=existing is not None,
                    export_filters={"name": existing} if existing else None).csv_array
    if TECHNICAL:
        # Derive technical headings from the exact field selection; this also
        # works when an async worker runs in another language context.
        technical = [f if table == dt else f"{table}.{f}"
                     for table, names in fields.items() for f in names]
        assert len(rows[0]) == len(technical)
        rows[0] = technical
    return rows


def draft(dt, rows, update=False):
    importer = new("Data Import", reference_doctype=dt,
                   import_type="Update Existing Records" if update else "Insert New Records",
                   mute_emails=1)
    stream = io.StringIO(newline="")
    csv.writer(stream).writerows(rows)
    private = new("File", file_name="synthetic-registry-" + frappe.generate_hash(length=8) + ".csv",
                  content=stream.getvalue().encode("utf-8-sig"), is_private=1,
                  attached_to_doctype="Data Import", attached_to_name=importer.name,
                  attached_to_field="import_file")
    importer.import_file = private.file_url
    importer.save()
    assert private.is_private and private.attached_to_name == importer.name
    preview = get_preview_from_template(importer.name)
    assert not preview["warnings"], (dt, len(preview["warnings"]))
    for col in preview["columns"][1:]:
        assert col.get("df") and not col.get("skip_import"), (dt, col["header_title"])
    frappe.db.commit()
    return importer


def execute(d, expected="Success"):
    assert form_start_import(d.name)
    d.reload()
    assert d.status == expected, (d.reference_doctype, d.status)
    logs = frappe.get_all("Data Import Log", filters={"data_import": d.name},
                          fields=["success", "row_indexes", "docname"], order_by="log_index asc")
    assert len(logs) == d.payload_count
    return logs


def ready_read_only():
    frappe.db.commit()
    frappe.db.sql("START TRANSACTION READ ONLY")
    try:
        first = inspect_registry()
        assert inspect_registry() == first
        return first
    finally:
        frappe.db.rollback()


def check_fixture():
    assert set(frappe.get_installed_apps()) == {"frappe", "erpnext", "education", "hrms", "otkrytie"}
    assert frappe.get_all("Company", pluck="name") == ["Smoke School"]
    assert frappe.conf.developer_mode and frappe.conf.mute_emails
    assert frappe.db.get_single_value("Education Settings", "user_creation_skip")


def run():
    before = ready_read_only()
    assert before["status"] in {"review_required", "configuration_checked"}
    if before["student_email"]["mode"] == "not_enabled":
        # Explicitly enable the opt-in on this disposable test site only.
        frappe.conf.maintenance_mode = 1
        try:
            enable_email_mode(confirm="APPLY")
            frappe.db.commit()
        finally:
            frappe.conf.maintenance_mode = 0
    ready = ready_read_only()
    assert ready["status"] == "configuration_checked", ready["issues"]
    assert ready["student_email"]["customer_created_or_updated"]
    assert ready["employee"]["naming"] == "Naming Series"
    initial = counts()
    tag = frappe.generate_hash(length=8)
    dept = frappe.get_value("Department", {"company": "Smoke School", "is_group": 0}, "name")
    gender = "Female"
    designation = "Accountant"
    assert all((dept, frappe.db.exists("Gender", gender), frappe.db.exists("Designation", designation)))

    employee_fields = ["name", "naming_series", "first_name", "middle_name", "last_name", "gender",
                       "date_of_birth", "date_of_joining", "company", "department", "designation", "status",
                       "create_user_automatically"]
    base = template("Employee", {"Employee": employee_fields})
    series = next(s for s in frappe.get_meta("Employee").get_field("naming_series").options.splitlines() if s)
    employee_rows = [*base, ["", series, "Test", "Registry", tag, gender,
                             "1990-02-10", "2021-09-01", "Smoke School", dept, designation, "Active", 0]]
    e = execute(draft("Employee", employee_rows))[0]
    employee = frappe.get_doc("Employee", e.docname)
    assert e.success and employee.department == dept and not employee.user_id and not employee.create_user_automatically
    assert str(employee.date_of_joining) == "2021-09-01"

    gbase = template("Guardian", {"Guardian": ["name", "guardian_name"]})
    grows = [*gbase, ["", f"Test Guardian A {tag}"], ["", f"Test Guardian B {tag}"]]
    glogs = execute(draft("Guardian", grows))
    assert all(log.success for log in glogs)
    g1, g2 = (log.docname for log in glogs)
    assert g1 != g2

    sfields = {"Student": ["name", "first_name", "last_name", "date_of_birth", "joining_date",
                            "gender", "student_email_id"], "guardians": ["guardian", "relation"]}
    sbase = template("Student", sfields)
    # Both dates parse in the native preview, but the second payload fails
    # Student.validate_dates. It must not undo the first family or leave a
    # Customer / Student Guardian orphan from the failed payload.
    first = ["", "Test Child One", tag, "2014-04-01", "2021-09-01", gender, "", g1, "Mother"]
    continuation = ["", "", "", "", "", "", "", g2, "Father"]
    incorrect = ["", "Test Child Two", tag, "2020-04-01", "2019-09-01", gender, "", g1, "Mother"]
    student_draft = draft("Student", [*sbase, first, continuation, incorrect])
    partial = execute(student_draft, "Partial Success")
    assert [bool(log.success) for log in partial] == [True, False]
    assert len(json.loads(partial[0].row_indexes)) == 2 and len(json.loads(partial[1].row_indexes)) == 1
    accepted = partial[0].docname
    s1 = frappe.get_doc("Student", accepted)
    edges1 = [(r.name, r.guardian, r.relation) for r in s1.guardians]
    assert [(r[1], r[2]) for r in edges1] == [(g1, "Mother"), (g2, "Father")]
    assert frappe.db.count("Student", {"first_name": "Test Child Two", "last_name": tag}) == 0
    after_partial = counts()
    assert after_partial["Customer"] == initial["Customer"] + 1
    assert after_partial["Student"] == initial["Student"] + 1
    # Correct the failed payload in a completely fresh draft; no accepted row.
    corrected = incorrect.copy()
    corrected[4] = "2025-09-01"
    retry = execute(draft("Student", [*sbase, corrected]))[0]
    assert retry.success and retry.docname != accepted
    s2 = frappe.get_doc("Student", retry.docname)
    assert len(s2.guardians) == 1 and s2.guardians[0].guardian == g1
    assert {(r.student) for r in frappe.get_doc("Guardian", g1).students} == {accepted, s2.name}
    assert {r.student for r in frappe.get_doc("Guardian", g2).students} == {accepted}
    assert frappe.db.sql("SELECT COUNT(*) FROM tabStudent WHERE name IN (%s,%s) AND student_email_id IS NULL",
                         (s1.name, s2.name))[0][0] == 2
    assert not s1.user and not s2.user and s1.customer != s2.customer
    assert str(s1.joining_date) == "2021-09-01" and str(s2.joining_date) == "2025-09-01"

    # Existing-ID update through actual native draft. A scalar change without
    # child columns must preserve the existing rows/identity, not create a new person.
    update = template("Employee", {"Employee": ["name", "middle_name"]}, employee.name)
    assert update[1][0] == employee.name
    update[1][1] = "Registry corrected"
    updated = execute(draft("Employee", update, update=True))[0]
    assert updated.success and updated.docname == employee.name
    assert frappe.get_doc("Employee", employee.name).middle_name == "Registry corrected"

    # Check the existing family before the native addition.
    family = template("Student", {"Student": ["name"], "guardians": ["name", "guardian", "relation"]}, s2.name)
    old_edge = s2.guardians[0].name
    assert len(family) == 2 and family[1] == [s2.name, old_edge, g1, "Mother"]
    family.append(["", "", g2, "Father"])
    fd = draft("Student", family, update=True)
    plan = review_guardian_update(fd.name)
    assert plan["status"] == "reviewed" and plan["links_kept"] == 1 and plan["links_added"] == 1
    execute(fd)
    assert [(r.name, r.guardian, r.relation) for r in frappe.get_doc("Student", s1.name).guardians] == edges1
    s2.reload()
    assert [r.guardian for r in s2.guardians] == [g1, g2] and s2.guardians[0].name == old_edge
    assert review_guardian_update(fd.name)["status"] == "blocked"

    final = counts()
    expected = {"Employee": 1, "Guardian": 2, "Student": 2, "Student Guardian": 4, "Customer": 2}
    assert {dt: final[dt] - initial[dt] for dt in TABLES} == {dt: expected.get(dt, 0) for dt in TABLES}
    print("PASS configuration-only read under DB READ ONLY; internal email opt-in")
    print("PASS native CSV Exporter templates, private File attachments, previews and actual Desk form_start_import")
    print("PASS 1 Employee -> 2 Guardian -> 2 Student, shared Guardian, multiple child rows, partial failure and failed-only new draft")
    print("PASS Employee update by ID, family add, unchanged old child IDs/order, stale draft blocked")
    print("PASS no new User, Instructor, enrollments or invoices; 2 linked Customers; two SQL NULL emails")


if __name__ == "__main__":
    if sys.argv[1:] not in ([SITE], [SITE, "ru-technical"]) or os.environ.get("OTKRYTIE_DISPOSABLE_TEST") != "1":
        raise SystemExit("Run only on the explicit disposable synthetic school site")
    if not __debug__ or __version__ != os.environ.get("OTKRYTIE_EXPECTED_VERSION"):
        raise SystemExit("Requires enabled assertions and the exact candidate app version")
    frappe.init(site=SITE, sites_path=os.environ["SITES_PATH"])
    try:
        frappe.connect()
        frappe.set_user("Administrator")
        check_fixture()
        TECHNICAL = sys.argv[2:] == ["ru-technical"]
        # This changes only the explicitly disposable Administrator fixture.
        from frappe.utils.translations import set_user_lang
        lang = "ru" if TECHNICAL else "en"
        frappe.db.set_value("User", "Administrator", "language", lang)
        frappe.clear_cache(user="Administrator")
        set_user_lang("Administrator", lang)
        frappe.db.commit()
        run()
        print("PASS native templates", lang, "technical" if TECHNICAL else "localized headings")
    finally:
        frappe.destroy()

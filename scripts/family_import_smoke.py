"""Native rehearsal on the isolated synthetic five-app bench (never on a school site)."""
import csv
import io
import os
import sys

import frappe
from frappe.core.doctype.data_import.data_import import start_import
from frappe.core.doctype.data_import.exporter import Exporter
from otkrytie import __version__
from otkrytie.school_foundation.family_import import review_guardian_update

SITE = "school-smoke.localhost"


def add(dt, **fields):
    return frappe.get_doc({"doctype": dt, **fields}).insert()


def draft(rows):
    d = add("Data Import", reference_doctype="Student", import_type="Update Existing Records", mute_emails=1)
    stream = io.StringIO(newline="")
    csv.writer(stream).writerows(rows)
    f = add("File", file_name="synthetic-family-update-" + frappe.generate_hash(length=8) + ".csv",
            attached_to_doctype="Data Import", attached_to_name=d.name, attached_to_field="import_file",
            is_private=1, content=stream.getvalue().encode("utf-8-sig"))
    d.import_file = f.file_url
    d.save()
    return d


def run():
    assert review_guardian_update not in frappe.whitelisted
    assert frappe.conf.developer_mode and frappe.conf.mute_emails
    assert set(frappe.get_installed_apps()) == {"frappe", "erpnext", "education", "hrms", "otkrytie"}
    assert frappe.get_all("Company", pluck="name") == ["Smoke School"]
    assert frappe.db.get_single_value("Education Settings", "user_creation_skip")
    assert frappe.db.exists("User", "secretary-smoke-ru@example.test")
    suffix = frappe.generate_hash(length=8)
    guardians = [add("Guardian", guardian_name=f"Synthetic Guardian {i} {suffix}") for i in range(3)]
    s = add("Student", first_name="Synthetic", last_name="Import Test", joining_date="2022-09-01",
            student_email_id=f"family-{suffix}@example.invalid",
            guardians=[{"guardian": g.name, "guardian_name": g.guardian_name, "relation": "Others"}
                       for g in guardians[:2]])
    original = [(r.name, r.guardian, r.relation) for r in s.guardians]
    exporter = Exporter("Student", {"Student": ["name"], "guardians": ["name", "guardian", "relation"]},
                        export_data=True, export_filters={"name": s.name})
    rows = exporter.csv_array
    assert len(rows) == 3 and rows[1][0] == s.name and not rows[2][0]
    good = draft([*rows, ["", "", guardians[2].name, "Father"]])
    bad = draft([rows[0], rows[1], ["", "", guardians[2].name, "Father"]])
    frappe.db.commit()
    frappe.db.set_single_value("Education Settings", "user_creation_skip", 0)
    try:
        assert review_guardian_update(good.name)["issues"] == [{"code": "account_creation_enabled"}]
    finally:
        frappe.db.rollback()
    assert good.payload_count == 1, "The native saved draft records the number of students before import."
    # Both success and refusal must work in a DB-enforced READ ONLY transaction.
    frappe.db.sql("START TRANSACTION READ ONLY")
    try:
        assert review_guardian_update(bad.name)["issues"] == [{"code": "would_remove_or_recreate", "row": 2}]
        r = review_guardian_update(good.name)
        assert r["status"] == "reviewed" and r["links_kept"] == 2 and r["links_added"] == 1, r
        assert review_guardian_update(good.name) == r
        assert not frappe.db.exists("Data Import Log", {"data_import": good.name})
    finally:
        frappe.db.rollback()
    try:
        frappe.set_user("secretary-smoke-ru@example.test")
        try:
            review_guardian_update(good.name)
        except frappe.PermissionError:
            pass
        else:
            raise AssertionError("Ordinary user reached the local review")
    finally:
        frappe.set_user("Administrator")
    # Only the test harness calls the native Desk worker, not the review.
    frappe.db.commit()
    start_import(good.name)
    good.reload()
    assert good.status == "Success", good.status
    final = frappe.get_doc("Student", s.name).guardians
    assert [(r.name, r.guardian, r.relation) for r in final[:2]] == original
    assert len(final) == 3 and final[2].guardian == guardians[2].name and final[2].relation == "Father"
    assert review_guardian_update(good.name)["issues"] == [{"code": "unsupported_draft"}]
    assert review_guardian_update(draft([*rows, ["", "", guardians[2].name, "Father"]]).name)["status"] == "blocked"
    frappe.db.rollback()
    print("Native Desk CSV exporter, attached drafts, read-only repeat, role denial, actual update worker, row-ID preservation and replay: passed.")


if __name__ == "__main__":
    if sys.argv[1:] != [SITE] or os.environ.get("OTKRYTIE_DISPOSABLE_TEST") != "1":
        raise SystemExit("Requires explicit disposable clean-site fixture")
    if not __debug__ or __version__ != os.environ.get("OTKRYTIE_EXPECTED_VERSION"):
        raise SystemExit("Requires enabled assertions and the exact candidate app version")
    frappe.init(site=SITE, sites_path=os.environ.get("SITES_PATH", "sites"))
    try:
        frappe.connect()
        frappe.set_user("Administrator")
        run()
    finally:
        frappe.destroy()

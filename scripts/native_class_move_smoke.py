"""Rehearse a grade change with just the two built-in Education tools, without an import."""
import sys

import frappe

SITE = "school-smoke.localhost"
ENROLL = "Program Enrollment"
GROUP = "Student Group"


def add(dt, **values):
    return frappe.get_doc({"doctype": dt, **values}).insert()


def run():
    assert set(frappe.get_installed_apps()) == {"frappe", "erpnext", "education", "hrms", "otkrytie"}
    assert frappe.get_all("Company", pluck="name") == ["Smoke School"]
    assert frappe.db.get_single_value("Education Settings", "user_creation_skip")
    previous, current = [add("Academic Year", academic_year_name=f"{year}/{year + 1}",
                             year_start_date=f"{year}-09-01", year_end_date=f"{year + 1}-08-31").name
                         for year in (2031, 2032)]
    fourth, fifth = [add("Program", program_name=f"{n} класс").name for n in (4, 5)]
    a, b = [add("Student Batch Name", batch_name=letter).name for letter in ("А", "Б")]
    students = [add("Student", first_name="Synthetic Grade", last_name=f"Student {i}",
                    student_email_id=f"synthetic-grade-{i}@example.invalid").name for i in range(3)]
    for sid, batch in zip(students, (a, a, b), strict=True):
        add(ENROLL, student=sid, academic_year=previous, student_batch_name=batch, program=fourth,
            enrollment_date="2031-09-01").submit()
    rosters = {a: students[:2], b: students[2:]}
    originals = [add(GROUP, student_group_name=f"4{letter} · {previous}", academic_year=previous,
                     program=fourth, group_based_on="Batch", batch=letter,
                     students=[dict(student=s, active=1) for s in members])
                 for letter, members in rosters.items()]
    old_rows = {g.name: [(r.name, r.student, r.idx, r.active) for r in g.students] for g in originals}
    actor = add("User", email="grade-manager@example.test", first_name="Synthetic Manager",
                user_type="System User", send_welcome_email=0,
                roles=[{"role": name} for name in ("Education Manager", "Academics User")])
    before = frappe.db.count("Data Import")
    frappe.set_user(actor.name)
    assert "System Manager" not in frappe.get_roles()
    enroll = frappe.get_doc("Program Enrollment Tool")
    create = frappe.get_doc("Student Group Creation Tool")
    for tool in (enroll, create):
        tool.check_permission("write")
    enroll.update(dict(get_students_from=ENROLL, academic_year=previous, program=fourth, student_batch=a,
                       new_academic_year=current, new_program=fifth, enrollment_date="2032-09-01"))
    selection = enroll.get_students()
    assert sorted(s.student for s in selection) == sorted(students[:2])
    # Clearing the optional filter selects the whole grade in one operation.
    enroll.student_batch = None
    selection = enroll.get_students()
    assert sorted(s.student for s in selection) == sorted(students)
    enroll.set("students", selection)
    enroll.enroll_students()
    drafts = frappe.get_list(ENROLL, filters={"academic_year": current},
                             fields=["name", "student", "student_batch_name", "program", "docstatus"])
    assert sorted(d.student for d in drafts) == sorted(students)
    assert all(d.program == fifth and d.docstatus == 0 and d.student in rosters[d.student_batch_name]
               for d in drafts)
    for row in drafts:
        frappe.get_doc(ENROLL, row.name).submit()

    create.update(dict(program=fifth, academic_year=current))
    groups = [g for g in create.get_courses() if g["group_based_on"] == "Batch" and g["batch"] in rosters]
    assert len(groups) == len(rosters)
    for group in groups:
        letter = group["batch"]
        assert group["student_group_name"] == f"{fifth}/{letter}/{current}"
        group["student_group_name"] = f"5{letter} · {current}"
    create.set("courses", groups)
    create.create_student_groups()
    for letter, members in rosters.items():
        new = frappe.get_doc(GROUP, f"5{letter} · {current}")
        assert (new.program, new.batch, new.academic_year) == (fifth, letter, current)
        assert sorted(r.student for r in new.students) == sorted(members)
    for original in originals:
        original.reload()
        assert (original.program, original.academic_year) == (fourth, previous)
        assert old_rows[original.name] == [(r.name, r.student, r.idx, r.active) for r in original.students]
    frappe.set_user("Administrator")
    assert frappe.db.count("Data Import") == before
    print("Native Education 4А and 4Б to 5А and 5Б without import passed. Drafts submitted, "
          "letters retained, no mixing and historical groups preserved.")


if __name__ == "__main__":
    if sys.argv[1:] != [SITE]:
        raise SystemExit("Only the disposable clean-site fixture is accepted")
    frappe.init(site=SITE, sites_path="sites")
    try:
        frappe.connect()
        frappe.set_user("Administrator")
        run()
    finally:
        frappe.db.rollback()
        frappe.destroy()

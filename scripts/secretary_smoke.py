"""Exercise the native secretary flow as the stocked, non-admin Academics User."""
import json
import os
import shutil
import sys
from urllib.parse import quote, urlsplit

from playwright.sync_api import expect, sync_playwright


def resource(doctype, name=None):
    path = "/api/resource/" + quote(doctype, safe="")
    return path if name is None else path + "/" + quote(name, safe="")


def result(response, key, label):
    if not response.ok:
        try:
            failure = response.json().get("exc_type", "unexpected response")
        except (TypeError, ValueError):
            failure = "unexpected response"
        raise RuntimeError(f"{label}: stock request failed, HTTP {response.status}, {failure}")
    return response.json()[key]


def verify_registry(page, lang, term, internal, headers):
    def open_registry():
        page.evaluate("() => frappe.set_route('/desk/otkrytie-registry')")
        expect(page.locator(".shortcut-widget-box:visible")).to_have_count(4, timeout=30000)

    def action(english, russian):
        page.get_by_role("link", name=term(english, russian), exact=True).click()

    def new_form(doctype):
        page.wait_for_function("""dt => window.cur_frm?.doctype === dt && cur_frm.doc?.__islocal""",
                               arg=doctype)

    def save_guardian(name):
        dialog = page.locator(".modal:visible")
        dialog.locator('input[data-fieldname="guardian_name"]').fill(name)
        dialog.get_by_role("button", name=term("Save", "Сохранить"), exact=True).click()
        expect(dialog).to_have_count(0, timeout=20000)

    def guardian_row(name):
        family.locator(".grid-add-row").click()
        family.locator('.grid-body .grid-static-col[data-fieldname="guardian"]').last.click()
        family.locator('input[data-fieldname="guardian"]:visible').fill(name)

    open_registry()
    cards = page.locator(".links-widget-box:visible")
    expect(cards).to_have_count(3)
    expect(cards.get_by_role("link", name=term("Employee records", "Сотрудники"), exact=True)).to_have_count(0)
    for en, ru in (("Program Enrollment Tool", "Массовое зачисление"),
                   ("Student Group Creation Tool", "Создание учебных групп")):
        expect(cards.get_by_role("link", name=term(en, ru), exact=True)).to_have_count(0)
    for dt, en, ru in (
        ("Student Applicant", "Student applicants", "Поступающие"),
        ("Student Attendance", "Student Attendance", "Посещаемость обучающихся"),
        ("Course Schedule", "Course Schedule", "Расписание занятий"),
        ("Student Batch Name", "Student batches", "Учебные потоки"),
        ("Room", "Classrooms", "Кабинеты"),
    ):
        cards.get_by_role("link", name=term(en, ru), exact=True).click()
        page.wait_for_function("""dt => frappe.get_route()[0] === 'List' && frappe.get_route()[1] === dt
            && window.cur_list?.doctype === dt && cur_list.page?.wrapper?.is(':visible')""", arg=dt)
        open_registry()

    action("Enroll a student", "Оформить зачисление")
    new_form("Program Enrollment")
    expect(page.locator('.page-container:visible input[data-fieldname="student"]')).to_be_visible()

    open_registry()
    action("Add a guardian", "Добавить представителя")
    family_id = f"{lang}-{os.urandom(3).hex()}"
    first, second = [f"Synthetic Guardian {i} {family_id}" for i in (1, 2)]
    save_guardian(first)

    # Only the test user acknowledges Education 16.0.1's asynchronous
    # settings warning. A different dialog must still fail the test.
    def acknowledge_settings_warning(dialog):
        expect(dialog.locator(".msgprint")).to_have_text(term(
            "No permission for Education Settings", "Нет разрешения на Настройки обучения"))
        print(f"{lang}: WARNING: native Education form requested restricted Education Settings.", flush=True)
        dialog.locator(".btn-modal-close").click()

    if page.evaluate("() => frappe.boot.versions.education") == "16.0.1":
        page.add_locator_handler(page.locator(".modal:visible:has(.msgprint)"), acknowledge_settings_warning)

    action("Add a student", "Добавить ученика")
    new_form("Student")
    assert page.evaluate("() => !!cur_frm.get_docfield('student_email_id').reqd") == (not internal)
    page.locator('input[data-fieldname="first_name"]:visible').fill(f"Synthetic Child {family_id}")
    email = page.locator('input[data-fieldname="student_email_id"]:visible')
    if internal:
        expect(email).to_have_value("")
    else:
        email.fill(f"child-{family_id}@example.test")
    family = page.locator('.frappe-control[data-fieldname="guardians"]:visible')
    family_tab = page.get_by_role("tab", name=term("Relations", "Семья"), exact=True)
    family_tab.click()
    guardian_row(first)
    page.get_by_role("option").filter(has_text=first).click()
    page.wait_for_function("name => cur_frm.doc.guardians[0]?.guardian_name === name", arg=first)

    guardian_row(second)
    create = page.evaluate('() => __("Create a new {0}", [__("Guardian")])')
    page.get_by_role("option").filter(has_text=create).click()
    save_guardian(second)
    page.wait_for_function("name => cur_frm.doc.guardians[1]?.guardian_name === name", arg=second)
    page.locator("button.primary-action:visible").click()
    page.wait_for_function("() => cur_frm.doctype === 'Student' && !cur_frm.doc.__islocal && !cur_frm.doc.__unsaved")
    name = page.evaluate("() => cur_frm.doc.name")
    saved = result(page.request.get(resource("Student", name)), "data", "Read student")
    assert [row["guardian_name"] for row in saved["guardians"]] == [first, second]
    assert len({row["guardian"] for row in saved["guardians"]}) == 2
    if internal:
        assert not saved.get("student_email_id") and not saved.get("user")
        adult = saved["guardians"][1]["guardian"]
        address = f"adult-{family_id}@example.test"
        result(page.request.put(resource("Guardian", adult), data={"email_address": address},
                                headers=headers), "data", "Save guardian email")
        rejected = page.request.put(resource("Student", name),
                                    data={"student_email_id": address.upper()}, headers=headers)
        assert rejected.status == 417 and rejected.json()["exc_type"] == "ValidationError"
        messages = [json.loads(m)["message"] for m in json.loads(rejected.json()["_server_messages"])]
        assert term("This is a guardian's email. Enter the student's own address or leave it blank.",
                    "Это адрес представителя. Укажите личную почту ребёнка или оставьте поле пустым.") in messages
        edited = result(page.request.put(resource("Student", name), data={"last_name": "Internal"},
                                         headers=headers), "data", "Edit student without email")
        assert edited["name"] == name and not edited.get("student_email_id") and not edited.get("user")
        assert [r["guardian"] for r in edited["guardians"]] == [r["guardian"] for r in saved["guardians"]]
        page.evaluate("() => cur_frm.reload_doc()")
        page.wait_for_function("() => cur_frm.doc.last_name === 'Internal'")
    page.evaluate("() => frappe.after_ajax()")
    family_tab.click()
    for guardian in (first, second):
        expect(family).to_contain_text(guardian)
    # The native Connections button carries the saved student's ID into a new draft.
    page.get_by_role("tab", name=term("Connections", "Связи"), exact=True).click()
    page.locator('.page-container:visible .btn-new[data-doctype="Program Enrollment"]').click()
    new_form("Program Enrollment")
    assert page.evaluate("() => cur_frm.doc.student") == name
    print(f"{lang}: registry lists, saved family and prefilled enrollment verified.", flush=True)


def verify(browser, url, lang, data, password, internal):
    def term(english, russian):
        return russian if lang == "ru" else english

    case = data["cases"][lang]
    user, student = case["user"], case["student"]
    context = browser.new_context(base_url=url)
    try:
        request = context.request
        result(request.post("/api/method/login", form={"usr": user, "pwd": password}), "message", "Login")
        actor = result(request.get("/api/method/frappe.auth.get_logged_user"), "message", "Verify actor")
        assert actor == user, f"Expected the ordinary synthetic secretary, got {actor!r}"
        page = context.new_page()
        response = page.goto("/desk", wait_until="domcontentloaded")
        if response is None or not response.ok:
            raise RuntimeError("Native Desk not available to the ordinary secretary")
        page.wait_for_function("""() => !!window.frappe?.boot?.sysdefaults?.setup_complete
            && !!frappe.csrf_token && Array.isArray(frappe.user_roles)""")
        assert page.evaluate("() => frappe.boot.lang") == lang
        roles = set(page.evaluate("() => frappe.user_roles"))
        assert "Academics User" in roles
        assert not roles.intersection({"System Manager", "Education Manager", "Administrator"}), roles
        headers = {"X-Frappe-CSRF-Token": page.evaluate("() => frappe.csrf_token")}

        # Query the same native permission evaluator the application uses.
        for restricted in ("Program Enrollment Tool", "Student Group Creation Tool", "Education Settings"):
            rights = result(request.get("/api/method/frappe.client.has_permission", params={
                "doctype": restricted, "docname": restricted, "perm_type": "read",
            }), "message", f"Read permission for {restricted}")
            assert not rights["has_permission"], (restricted, roles)

        def create(doctype, fields):
            row = result(request.post(resource(doctype), data=fields, headers=headers), "data", f"Create {doctype}")
            assert row["owner"] == user and row["doctype"] == doctype
            return row

        def submit(row):
            assert row["docstatus"] == 0
            saved = result(request.post("/api/method/frappe.client.submit", data={"doc": row}, headers=headers),
                           "message", f"Submit {row['doctype']}")
            assert saved["docstatus"] == 1 and saved["name"] == row["name"] and saved["owner"] == user
            return saved

        def form(doctype, name):
            page.evaluate("([dt, id]) => frappe.set_route('Form', dt, id)", [doctype, name])
            page.wait_for_function("""([dt, id]) => {
                const frm = window.cur_frm;
                return frm?.doctype === dt && frm?.doc?.name === id;
            }""", arg=[doctype, name])

        def control(field):
            return page.locator(f'.page-container:visible .frappe-control[data-fieldname="{field}"]:visible').first

        def label(field, english, russian):
            caption = control(field).locator(".control-label, .label-area").first
            expect(caption).to_be_visible()
            expect(caption).to_have_text(term(english, russian))

        if not internal:
            enrollment = submit(create("Program Enrollment", {
                "student": student, "program": data["program"], "academic_year": data["year"],
                "student_batch_name": case["batch"], "enrollment_date": data["date"],
            }))
            form("Program Enrollment", enrollment["name"])
            label("program", "Program", "Образовательная программа")
            label("enrollment_date", "Enrollment Date", "Дата зачисления на программу")
            assert page.evaluate("() => cur_frm.doc.program") == data["program"]

        verify_registry(page, lang, term, internal, headers)

        # An approved application has its own native entry point. Education
        # saves a student and a draft enrollment before displaying the form.
        applicant = create("Student Applicant", {
            "first_name": f"Synthetic {'Internal' if internal else 'Applicant'} {lang.upper()}", "application_status": "Approved",
            "student_email_id": None if internal else f"applicant-{lang}@example.test",
            "program": data["program"], "academic_year": data["year"],
        })
        form("Student Applicant", applicant["name"])
        page.get_by_role("button", name=term("Enroll", "Зачислить"), exact=True).click()
        page.wait_for_function("""() => cur_frm.doctype === 'Program Enrollment'
            && !cur_frm.doc.__islocal && cur_frm.doc.student && cur_frm.doc.docstatus === 0""")
        draft_name = page.evaluate("() => cur_frm.doc.name")
        draft = result(request.get(resource("Program Enrollment", draft_name)), "data", "Read draft")
        assert (draft["program"], draft["academic_year"], draft["docstatus"]) == (data["program"], data["year"], 0)
        child = result(request.get(resource("Student", draft["student"])), "data", "Read admitted student")
        assert child["student_applicant"] == applicant["name"]
        if internal:
            assert not child.get("student_email_id") and not child.get("user")
            submit(draft)
            print(f"{lang}: saved student and enrolled applicant without email, guardian address rejected "
                  "and saved family reloaded.", flush=True)
            return
        print(f"{lang}: native applicant enrollment created a linked student and a saved draft.", flush=True)

        # Reopen the saved draft from a fresh workspace, with a submitted
        # enrollment for the same program and year as a negative control.
        page.goto("/desk/otkrytie-registry", wait_until="domcontentloaded")
        shortcut = page.get_by_role("link", name=term("Draft enrollments", "Черновики зачислений"), exact=True)
        expect(shortcut.locator(".widget-control")).to_have_text("1", timeout=20000)
        shortcut.click()
        page.wait_for_function("""id => window.cur_list?.doctype === 'Program Enrollment'
            && cur_list.page?.wrapper?.is(':visible') && cur_list.data?.some(row => row.name === id)""",
                               arg=draft_name)
        assert page.evaluate("() => cur_list.data.map(row => row.name)") == [draft_name]
        rows = page.locator(".list-row-container .list-row:visible")
        expect(rows).to_have_count(1)
        rows.locator(".list-subject a:visible").first.click()
        page.wait_for_function("""id => window.cur_frm?.doctype === 'Program Enrollment' &&
            cur_frm.doc?.name === id && cur_frm.doc.docstatus === 0""",
                               arg=draft_name)
        expect(control("student_batch_name")).to_be_visible()
        # Match the batch before testing that a draft is still excluded.
        draft = result(request.put(resource("Program Enrollment", draft_name),
                                   data={"student_batch_name": case["batch"]}, headers=headers),
                       "data", "Set draft batch")
        assert draft["docstatus"] == 0 and draft["student_batch_name"] == case["batch"]

        group = create("Student Group", {
            "student_group_name": case["group"], "academic_year": data["year"],
            "group_based_on": "Batch", "program": data["program"], "batch": case["batch"],
        })
        form("Student Group", group["name"])
        label("group_based_on", "Group Based on", "Принцип формирования группы")
        choices = control("group_based_on").locator("select")
        expect(choices.locator('option[value="Batch"]')).to_have_text(term("Batch", "Учебный поток"))
        expect(choices).to_have_value("Batch")

        def fill_group(expected):
            button = control("get_students").get_by_role("button")
            expect(button).to_have_text(term("Get Students", "Заполнить список обучающихся"))
            with page.expect_response("**/api/method/frappe.desk.form.save.savedocs*") as save:
                button.click()
            assert save.value.ok
            page.wait_for_function("""n => !cur_frm.is_dirty() && cur_frm.doc.students.length === n""",
                                   arg=len(expected))
            stored = result(request.get(resource("Student Group", group["name"])), "data", "Read roster")
            assert stored["batch"] == case["batch"]
            rows = stored["students"]
            assert [(r["student"], r["active"], r["group_roll_number"]) for r in rows] == [
                (sid, 1, n) for n, sid in enumerate(expected, 1)]
            return rows

        first_row, = fill_group([student])
        submit(draft)
        retained, added = fill_group([student, child["name"]])
        assert retained["name"] == first_row["name"] and added["name"] != retained["name"]
        print(f"{lang}: draft shortcut, batch selection, native auto-save and retained first row verified.", flush=True)

        attendance = create("Student Attendance", {
            "student": student, "student_group": group["name"], "date": data["date"], "status": "Absent",
        })
        form("Student Attendance", attendance["name"])
        states = control("status").locator("select")
        expect(states.locator('option[value="Absent"]')).to_have_text(term("Absent", "Отсутствует"))
        expect(states).to_have_value("Absent")
        completed = submit(attendance)
        confirmed = result(request.get(resource("Student Attendance", completed["name"])), "data", "Read attendance")
        assert (confirmed["status"], confirmed["student"], confirmed["student_group"], confirmed["docstatus"]) == (
            "Absent", student, group["name"], 1,
        )
        print(f"{lang}: native Academics User enrolled, grouped and marked attendance; identifiers unchanged and manager-only bulk tools inaccessible.",
              flush=True)
    finally:
        context.close()


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Expected the synthetic loopback URL")
    url = sys.argv[1]
    parts = urlsplit(url)
    if parts.scheme != "http" or parts.hostname != "127.0.0.1" or not parts.port or parts.port < 1024:
        raise SystemExit("Secretary browser accepts only a private high-port loopback endpoint")
    data = json.loads(os.environ["SMOKE_SECRETARY_FIXTURE"])
    for lang, case in data["cases"].items():
        if lang not in ("ru", "en") or case["user"] != f"secretary-smoke-{lang}@example.test":
            raise SystemExit("Refusing non-synthetic credentials")
    if set(data["cases"]) != {"ru", "en"} or not data["program"].startswith("Synthetic Secretary "):
        raise SystemExit("Not the synthetic clean-site fixture")
    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=shutil.which("google-chrome"))
        try:
            for lang in ("ru", "en"):
                verify(browser, url, lang, data, os.environ["SMOKE_SECRETARY_PASSWORD"],
                       os.environ.get("SMOKE_INTERNAL_EMAIL") == "1")
        finally:
            browser.close()


if __name__ == "__main__":
    main()

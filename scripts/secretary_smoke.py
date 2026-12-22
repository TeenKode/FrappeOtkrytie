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


def verify(browser, url, lang, data, password):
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
        # A missing bulk role is an expected authorization boundary, not untranslated UI.
        for bulk in ("Program Enrollment Tool", "Student Group Creation Tool"):
            rights = result(request.get("/api/method/frappe.client.has_permission", params={
                "doctype": bulk, "docname": bulk, "perm_type": "read",
            }), "message", f"Read permission for {bulk}")
            assert not rights["has_permission"], (bulk, roles)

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

        enrollment = submit(create("Program Enrollment", {
            "student": student, "program": data["program"], "academic_year": data["year"],
            "student_batch_name": data["batch"], "enrollment_date": data["date"],
        }))
        form("Program Enrollment", enrollment["name"])
        label("program", "Program", "Образовательная программа")
        label("enrollment_date", "Enrollment Date", "Дата зачисления на программу")
        assert page.evaluate("() => cur_frm.doc.program") == data["program"]

        # Use the stock group list query: it draws from submitted enrollment
        # records for this exact program, academic year and batch.
        eligible = result(request.get(
            "/api/method/education.education.doctype.student_group.student_group.get_students",
            params={"academic_year": data["year"], "group_based_on": "Batch",
                    "program": data["program"], "batch": data["batch"]},
        ), "message", "Read students eligible for the group")
        assert any(row["student"] == student for row in eligible)
        group = create("Student Group", {
            "student_group_name": case["group"], "academic_year": data["year"],
            "group_based_on": "Batch", "program": data["program"], "batch": data["batch"],
            "students": [{"student": student, "active": 1}],
        })
        form("Student Group", group["name"])
        label("group_based_on", "Group Based on", "Принцип формирования группы")
        choices = control("group_based_on").locator("select")
        expect(choices.locator('option[value="Batch"]')).to_have_text(term("Batch", "Учебный поток"))
        expect(choices).to_have_value("Batch")
        assert group["batch"] == data["batch"] and [row["student"] for row in group["students"]] == [student]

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
                verify(browser, url, lang, data, os.environ["SMOKE_SECRETARY_PASSWORD"])
        finally:
            browser.close()


if __name__ == "__main__":
    main()

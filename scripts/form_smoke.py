"""Render stock Education forms in Chromium; a fresh synthetic site only."""
import os
import shutil
import sys
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from education_locale_browser import verify_native_education
from native_admin_locale_browser import verify_native_admin
from form_smoke_readiness import exact_label, open_document, ready_list
from locale_encoding_audit import assert_effective_catalogue, expected_repairs

def verify_registry_workspace(page, lang):
    """Follow the actual native app tile and only our workspace's native links."""
    name = "Otkrytie Registry"
    russian = lang == "ru"
    title = "Реестр школы" if russian else name
    groups = [
        ("Люди" if russian else "School community", [
            ("Student", "Students", "Обучающиеся", "Education"),
            ("Guardian", "Guardians", "Законные представители", "Education"),
            ("Employee", "Employee records", "Сотрудники", "HR Setup"),
        ]),
        ("Приём и обучение" if russian else "Admissions and classes", [
            ("Student Applicant", "Student applicants", "Поступающие", "Education"),
            ("Program Enrollment", "Program enrollments", "Зачисления на программы", "Education"),
            ("Student Group", "Class groups", "Учебные группы", "Education"),
            ("Student Attendance", "Student Attendance", "Посещаемость обучающихся", "Education"),
            ("Course Schedule", "Course Schedule", "Расписание занятий", "Education"),
            ("Program Enrollment Tool", "Program Enrollment Tool", "Массовое зачисление", "Education"),
            ("Student Group Creation Tool", "Student Group Creation Tool", "Создание учебных групп", "Education"),
        ]),
        ("Справочники" if russian else "School reference data", [
            ("Academic Year", "Academic years", "Учебные годы", "Education"),
            ("Program", "Study programs", "Образовательные программы", "Education"),
            ("Student Batch Name", "Student batches", "Учебные потоки", "Education"),
            ("Department", "School departments", "Подразделения", "Setup"),
            ("Room", "Classrooms", "Кабинеты", "Education"),
        ]),
    ]
    page.goto("/desk/desktop", wait_until="domcontentloaded")
    page.wait_for_function("""lang => window.frappe?.boot?.lang === lang &&
        !!frappe.boot.sysdefaults?.setup_complete && !!frappe.app?.sidebar""", arg=lang)
    tile = page.locator(".desktop-icon:visible").get_by_role("link", name=title, exact=True)
    expect(tile).to_have_count(1, timeout=20_000)
    expect(tile).to_be_visible(timeout=20_000)
    tile.click()

    def workspace_ready():
        page.wait_for_function("""name => {
            const route = window.frappe?.get_route?.() || [];
            return route[0] === "Workspaces" && route.at(-1) === name &&
                frappe.workspace?._page?.name === name && frappe.app.sidebar.current_module === name;
        }""", arg=name)
        cards = page.locator(".editor-js-container:visible .links-widget-box:visible")
        expect(cards).to_have_count(len(groups), timeout=20_000)
        expect(cards.locator(".widget-title")).to_have_text([group[0] for group in groups])
        return cards

    cards = workspace_ready()
    draft_label = "Черновики зачислений" if russian else "Draft enrollments"
    expect(page.get_by_role("link", name=draft_label, exact=True)).to_be_visible()
    for i, (_, items) in enumerate(groups):
        expect(cards.nth(i).locator("a.link-item .link-text")).to_have_text(
            [ru if russian else en for _, en, ru, _ in items])
    for i, (_, items) in enumerate(groups):
        for dt, en, ru, canonical in items:
            label = ru if russian else en
            cards = workspace_ready()
            link = cards.nth(i).get_by_role("link", name=label, exact=True)
            expect(link).to_have_count(1)
            assert urlsplit(link.get_attribute("href")).path == "/desk/" + dt.lower().replace(" ", "-")
            link.click()
            page.wait_for_function("""([dt, shell]) => {
                const route = window.frappe?.get_route?.() || [];
                if (route[1] !== dt || frappe.app.sidebar.current_module !== shell ||
                    frappe.boot.canonical_shell?.DocType?.[dt] !== shell) return false;
                if (frappe.model.is_single(dt)) return route[0] === "Form" &&
                    window.cur_frm?.doctype === dt && cur_frm.doc?.name === dt &&
                    !!cur_frm.$wrapper?.is(":visible");
                if (route[0] === "List") return window.cur_list?.doctype === dt &&
                    !!cur_list.page?.wrapper?.is(":visible");
                if (route[0] === "Tree") {
                    const view = frappe.views.trees?.[dt];
                    return !!window.cur_tree && view?.tree === window.cur_tree &&
                        !!view.page?.wrapper?.is(":visible");
                }
                return false;
            }""", arg=[dt, canonical])
            page.evaluate("() => frappe.set_route('/desk/otkrytie-registry')")
    page.goto("/desk/otkrytie-registry", wait_until="domcontentloaded")
    workspace_ready()
    print(f"{lang}: native Apps tile, registry cards and all native list/tree/tool routes verified.",
          flush=True)


url, language = sys.argv[1:]
if urlsplit(url).hostname != "127.0.0.1" or language not in {"en", "ru"}:
    raise SystemExit("Expected a disposable loopback endpoint and en/ru")
records = [
    ("Room", "room_number", "Room Number", "Номер кабинета"),
    ("Student", "student_email_id", "Student Email Address", "Электронная почта обучающегося"),
    ("Student", "joining_date", "Joining Date", "Дата зачисления"),
    ("Guardian", "guardian_name", "Guardian Name", "ФИО законного представителя"),
]
if os.environ.get("SMOKE_ROOM_LINK") == "1":
    records.append(("Location", "custom_otkrytie_room", "Teaching room", "Учебный кабинет"))
with sync_playwright() as driver:
    # The CI runner supplies stable Chrome. Locally, use Chrome or playwright install chromium.
    browser = driver.chromium.launch(executable_path=shutil.which("google-chrome"))
    try:
        context = browser.new_context(base_url=url)
        login = context.request.post("/api/method/login", form={
            "usr": "Administrator", "pwd": os.environ["SMOKE_ADMIN_PASSWORD"],
        })
        if not login.ok:
            raise RuntimeError(f"Login failed: HTTP {login.status}")
        page = context.new_page()
        page.goto("/desk/student", wait_until="domcontentloaded")
        ready_list(page, language)
        if language == "ru":
            # The genuine running Desk boot dictionary is produced by Frappe's
            # installed app order and compiled MO files, not our Python model.
            effective = page.evaluate("() => window.frappe._messages")
            assert_effective_catalogue(effective)
            print(f"ru: {len(effective)} effective native messages, 25 repairs, no detected corruption.", flush=True)
        else:
            actual = page.evaluate("keys => keys.map(key => __(key))", list(expected_repairs()))
            assert actual == list(expected_repairs()), actual
            print("en: all repair keys keep the original English wording.", flush=True)
        for doctype in dict.fromkeys(row[0] for row in records):
            name = open_document(page, doctype)
            for dt, field, english, russian in records:
                if dt != doctype:
                    continue
                expected = russian if language == "ru" else english
                exact_label(page, dt, name, field, english, russian, language)
                print(f"{language}: {dt}.{field} = {expected}", flush=True)
        verify_native_education(page, language, internal_email=os.environ.get("SMOKE_INTERNAL_EMAIL") == "1")
        verify_native_admin(page, language)
        verify_registry_workspace(page, language)
    finally:
        browser.close()

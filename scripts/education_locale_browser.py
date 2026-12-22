"""Acceptance checks for the pinned native Education Desk. Caller supplies a synthetic site."""
from playwright.sync_api import expect


def verify_native_education(page, language):
    """Use the authenticated RU/EN page created by scripts/form_smoke.py; never save a document."""
    if language not in ("ru", "en"):
        raise ValueError("Only the release's two tested languages are supported")

    def term(en, ru):
        return ru if language == "ru" else en

    def new_form(dt):
        page.evaluate("""dt => new Promise((resolve, reject) => {
            frappe.model.with_doctype(dt, () => {
                const doc = frappe.model.get_new_doc(dt);
                Promise.resolve(frappe.set_route("Form", dt, doc.name)).then(resolve, reject);
            });
        })""", dt)
        page.wait_for_function("dt => window.cur_frm?.doctype === dt", arg=dt)

    def label(field, english, russian):
        # Restrict to the active form: Desk may keep earlier forms mounted.
        actual = page.locator(
            f'.page-container:visible .frappe-control[data-fieldname="{field}"]:visible .control-label'
        ).first
        expect(actual).to_be_visible()
        expect(actual).to_have_text(term(english, russian))

    page.goto("/desk/education", wait_until="domcontentloaded")
    page.wait_for_function("() => !!window.frappe?.boot?.sysdefaults?.setup_complete")
    expect(page.locator(".links-widget-box .widget-title").get_by_text(
        term("Student Management", "Учёт обучающихся"), exact=True).first).to_be_visible(timeout=30000)
    # A visible link must retain the original DocType destination in both languages.
    group_link = page.locator('a.link-item[href$="/student-group"]').filter(
        has_text=term("Student Group", "Учебная группа")).first
    expect(group_link).to_be_visible()
    group_link.click()
    # Frappe 16 may retain the active shell prefix (/desk/education/student-group).
    page.wait_for_function("""() => {
        const [view, dt] = frappe.get_route();
        return view === "List" && dt === "Student Group";
    }""")

    new_form("Student")
    page.get_by_role("tab", name=term("Exit", "Выбытие"), exact=True).click()
    label("reason_for_leaving", "Reason For Leaving", "Причина выбытия")
    page.get_by_role("tab", name=term("Address", "Адрес"), exact=True).click()
    label("pincode", "Pincode", "Почтовый индекс")
    label("state", "State", "Регион")

    new_form("Guardian")
    label("alternate_number", "Alternate Number", "Дополнительный телефон")
    label("designation", "Designation", "Должность")

    new_form("Program Enrollment")
    label("student", "Student", "Обучающийся")
    label("program", "Program", "Образовательная программа")
    label("enrollment_date", "Enrollment Date", "Дата зачисления на программу")

    new_form("Student Group")
    label("student_group_name", "Student Group Name", "Название учебной группы")
    label("max_strength", "Max Strength", "Максимальное число обучающихся")
    label("group_based_on", "Group Based on", "Принцип формирования группы")
    choices = page.locator('.page-container:visible select[data-fieldname="group_based_on"]')
    expect(choices).to_be_visible()
    for raw, ru in (("Batch", "Учебный поток"), ("Course", "Курс"), ("Activity", "Занятие")):
        expect(choices.locator(f'option[value="{raw}"]')).to_have_text(term(raw, ru))
    # Select a displayed Russian value; internal identifiers and native triggers stay English.
    choices.select_option("Batch")
    page.wait_for_function("() => cur_frm.doc.group_based_on === 'Batch'")
    label("batch", "Batch", "Учебный поток")
    for en, ru, ctx in (("Exit", "Увольнение", "Employee"),
                        ("Joining Date", "Дата трудоустройства", "Employee"),
                        ("Batch", "Партия", "Stock Entry Detail")):
        actual = page.evaluate("([key, context]) => __(key, null, context)", [en, ctx])
        assert actual == term(en, ru), (en, ctx, language, actual)
    print(f"{language}: native Education workspace → group list, four forms, Select values and HR/ERP isolation OK.",
          flush=True)

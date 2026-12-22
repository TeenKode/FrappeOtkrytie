"""Real stock Desk assertions for the non-installed Russian candidate fragment."""
from playwright.sync_api import expect


def verify_native_admin_candidate(page, language):
    if language not in ("ru", "en"):
        raise ValueError("Expected en or ru")

    def term(en, ru):
        return ru if language == "ru" else en

    def control(field):
        return page.locator(f'.page-container:visible .frappe-control[data-fieldname="{field}"]:visible').first

    def label(field, en, ru):
        loc = control(field).locator(".control-label, .label-area").first
        expect(loc).to_be_visible()
        expect(loc).to_have_text(term(en, ru))

    def help_text(field, en, ru):
        loc = control(field).get_by_text(term(en, ru), exact=True).first
        expect(loc).to_be_visible()

    def open_current(doctype, docname=None):
        page.evaluate("""([dt, name]) => new Promise((resolve, reject) => {
            frappe.model.with_doctype(dt, () => {
                const target = name || frappe.model.get_new_doc(dt).name;
                Promise.resolve(frappe.set_route("Form", dt, target)).then(resolve, reject);
            });
        })""", [doctype, docname])
        page.wait_for_function("dt => window.cur_frm?.doctype === dt", arg=doctype)

    open_current("User", "Administrator")
    page.get_by_role("tab", name=term("Settings", "Настройки"), exact=True).click()
    label("dock_mode", "Dock", "Панель навигации")
    help_text("dock_mode", "Pinned sits beside the sidebar. Floating slides in from the left edge.",
              "Закреплённая панель находится рядом с боковым меню, выдвижная появляется слева.")
    dock = control("dock_mode").locator("select")
    expect(dock).to_be_visible()
    expect(dock.locator('option[value="Floating"]')).to_have_text(term("Floating", "Выдвижная"))
    expect(dock.locator('option[value="Pinned"]')).to_have_text(term("Pinned", "Закреплено"))
    label("show_my_space", "Show My Space", "Показывать «Моё пространство»")
    help_text("show_my_space", "Add a link to your own private workspaces in the user menu.",
              "Добавляет в меню пользователя ссылку на его личные рабочие пространства.")
    report = page.locator(".page-container:visible .section-head").filter(
        has_text=term("Report Settings", "Настройки отчётов")).first
    expect(report).to_be_visible()
    if not control("report_split_view").is_visible():
        report.click()
    label("report_split_view", "Split view in reports", "Боковая панель в отчётах")
    help_text("report_split_view", "Open linked documents in a side panel instead of navigating away from the report.",
              "Открывает связанные документы в боковой панели, не закрывая отчёт.")

    for dt in ("Department", "Shift Assignment"):
        open_current(dt)
        label("company", "Company", "Организация")
        assert page.evaluate("() => cur_frm.fields_dict.company.df.options") == "Company"
    open_current("Employee Onboarding")
    label("boarding_status", "Boarding Status", "Статус адаптации сотрудника")

    # Nearby plain and unselected contexts must not inherit a contextual patch.
    for raw, context in (("Company", None), ("Company", "Attendance"), ("Dock", None), ("Floating", None)):
        assert page.evaluate("([key, ctx]) => __(key, null, ctx)", [raw, context]) == raw
    print(f"{language}: native User preferences, ERPNext Department, HRMS Shift Assignment and Employee Onboarding verified; IDs unchanged.", flush=True)

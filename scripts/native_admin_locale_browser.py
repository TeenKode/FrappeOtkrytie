"""Acceptance checks for core, ERPNext and HRMS native contextual labels."""
import re

from playwright.sync_api import expect


def verify_native_admin(page, language):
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

    def expand_section(section, representative_field):
        form_section = page.locator(
            f'.page-container:visible .form-section[data-fieldname="{section}"]:visible'
        ).first
        head = form_section.locator(".section-head").first
        expect(head).to_be_visible()
        if not control(representative_field).is_visible():
            head.click()
        expect(control(representative_field)).to_be_visible()
        return head

    open_current("User", "Administrator")
    page.get_by_role("tab", name=term("Settings", "Настройки"), exact=True).click()
    expand_section("navigation_settings_section", "dock_mode")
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
    report = expand_section("report_settings_section", "report_split_view")
    expect(report).to_have_text(term("Report Settings", "Настройки отчётов"))
    label("report_split_view", "Split view in reports", "Боковая панель в отчётах")
    help_text("report_split_view", "Open linked documents in a side panel instead of navigating away from the report.",
              "Открывает связанные документы в боковой панели, не закрывая отчёт.")
    print(f"{language}: localized native User settings and unchanged Select values verified.", flush=True)

    for dt in ("Department", "Shift Assignment"):
        open_current(dt)
        label("company", "Company", "Организация")
        assert page.evaluate("() => cur_frm.fields_dict.company.df.options") == "Company"
        print(f"{language}: native {dt}.company label and original Company Link target verified.", flush=True)
    open_current("Employee Onboarding")
    label("boarding_status", "Boarding Status", "Статус адаптации сотрудника")

    # Check the intentionally shared dev8 display labels independently of the
    # contextual User labels and unchanged Select values already verified above.
    label("company", "Company", "Организация")
    assert page.evaluate("() => cur_frm.fields_dict.company.df.options") == "Company"
    assert page.evaluate("() => __('Dock')") == term("Dock", "Панель навигации")
    assert page.evaluate("() => __('Floating')") == term("Floating", "Выдвижная")
    assert page.evaluate("() => __('Company')") == term("Company", "Организация")
    print(f"{language}: native User preferences, ERPNext Department, HRMS Shift Assignment and Employee Onboarding verified; IDs unchanged.", flush=True)


    # Administrator's synthetic browser only reads a standard role or opens
    # unsaved forms. It never adds a permission, assigns a role or imports data.
    open_current("Role", "Academics User")
    page.wait_for_function("() => cur_frm?.doc?.name === 'Academics User'")
    profiles = control("role_profiles_html")
    expect(profiles.get_by_text(term("Role Profiles that include this role.",
                                    "Профили, в которые входит эта роль."), exact=True)).to_be_visible()

    page.get_by_role("tab", name=term("Users", "Пользователи"), exact=True).click()
    users = control("users_html")
    expect(users.get_by_text(term("Users who have this role.",
                                 "Пользователи, которым назначена эта роль."), exact=True)).to_be_visible()
    expect(users.get_by_role("button", name=term("Add User", "Добавить пользователя"), exact=True)).to_be_visible()

    page.get_by_role("tab", name=term("Documents", "Документы"), exact=True).click()
    docs = control("document_permissions_html")
    expect(docs.get_by_text(term("DocTypes this role can access.",
                                "Типы документов, к которым у роли есть доступ."), exact=True)).to_be_visible()
    expect(docs.get_by_role("button", name=term("Add Permission", "Добавить разрешение"), exact=True)).to_be_visible()
    assert page.evaluate("() => cur_frm.doc.name") == "Academics User"

    open_current("User Permission")
    label("apply_to_all_doctypes", "Apply To All Document Types", "Применить ко всем типам документов")
    assert page.evaluate("""() => {
        const {user, allow} = cur_frm.fields_dict;
        return [user.df.options, allow.df.options];
    }""") == ["User", "DocType"]

    open_current("Custom Field")
    label("fieldtype", "Field Type", "Тип поля")
    types = control("fieldtype").locator("select")
    for raw, ru in (("Attachment Gallery", "Галерея вложений"), ("Vue Component", "Компонент Vue")):
        expect(types.locator(f'option[value="{raw}"]')).to_have_text(term(raw, ru))
    types.select_option("Data")
    label("in_import_template", "Include in Import Template", "Включать в шаблон импорта")
    help_text("in_import_template", "Enable this option to include the field in the data import template",
              "Включает поле в шаблон импорта данных.")
    types.select_option("Attachment Gallery")
    page.wait_for_function("() => cur_frm.doc.fieldtype === 'Attachment Gallery'")
    # Native condition should hide the setting for galleries; leave the form unsaved.
    expect(control("in_import_template")).to_have_count(0)

    open_current("Data Import")
    wizard = page.locator(".page-container:visible .data-import-wizard-root").first
    expect(wizard.get_by_text(term("Import settings", "Настройки импорта"), exact=True)).to_be_visible()
    expect(wizard.get_by_text(term("Select a Document Type to upload a file or Google Sheet.",
                                   "Выберите тип документа, чтобы загрузить файл или указать Google Таблицу."),
                              exact=True)).to_be_visible()
    label("reference_doctype", "Document Type", "Тип документа")
    modes = control("import_type").locator("select")
    upsert = "Insert or Update Records"
    expect(modes.locator(f'option[value="{upsert}"]')).to_have_text(
        term(upsert, "Создать или обновить записи")
    )
    # Select but do not save, upload a file or run the import.
    modes.select_option(upsert)
    page.wait_for_function("() => cur_frm.doc.import_type === 'Insert or Update Records'")
    assert page.evaluate("() => cur_frm.fields_dict.reference_doctype.df.options") == "DocType"
    print(f"{language}: stock Role permissions, User Permission, Custom Field and Data Import wizard verified.",
          flush=True)


    open_current("Cost Center")
    label("company", "Company", "Организация")
    assert page.evaluate("() => cur_frm.fields_dict.company.df.options") == "Company"

    # Instantiate the standard HRMS quick dialog even if the fixture's
    # quick-entry preference is off. Test native display, never insert.
    page.evaluate("""async () => {
        await frappe.ui.form.make_quick_entry('Employee', null, null, null, true, true);
    }""")
    intro = term("Just the basics to create the record. Add the rest now or later.",
                 "Заполните необходимые данные. Остальное можно добавить сейчас или позже.")
    dialog = page.locator(".modal:visible").filter(has_text=intro).first
    expect(dialog.get_by_text(intro, exact=True)).to_be_visible()
    expect(dialog.get_by_text(term("Add more now", "Добавить сведения сейчас"), exact=True)).to_be_visible()
    company = dialog.locator('.frappe-control[data-fieldname="company"] .control-label').first
    expect(company).to_be_visible()
    expect(company).to_have_text(term("Company", "Организация"))
    assert page.evaluate("() => frappe.quick_entry.fields_dict.company.df.options") == "Company"
    dialog.locator(".btn-modal-close").click()
    expect(dialog).to_have_count(0)
    print(f"{language}: ERPNext Cost Center, HRMS onboarding/quick entry and original Company links verified.",
          flush=True)

    # Read normal settings forms and a draft only. Do not enable email,
    # change PDF renderers or numbering, or configure a real holiday calendar.
    open_current("Notification Type")
    label("type_name", "Type Name", "Название типа")
    assert page.evaluate("() => cur_frm.doc.doctype") == "Notification Type"
    assert page.evaluate("() => __('Type Name')") == "Type Name"

    open_current("Print Settings", "Print Settings")
    label("print_generated_pdf", "Print the PDF", "Печатать сформированный PDF")
    label("max_bulk_print_docs", "Max Bulk Print Documents", "Предел числа документов для пакетной печати")
    renderer = control("pdf_generator").locator("select")
    expect(renderer.locator('option[value="PlutoPrint"]')).to_have_text("PlutoPrint")
    assert page.evaluate("() => cur_frm.fields_dict.pdf_generator.df.options.split('\\n')") == [
        "wkhtmltopdf", "chrome", "PlutoPrint"
    ]

    open_current("Accounts Settings", "Accounts Settings")
    naming = page.locator('.page-container:visible [role="tab"][data-fieldname="document_naming_tab"]')
    expect(naming).to_be_visible()
    expect(naming).to_have_text(term("Document Naming", "Нумерация документов"))
    naming.click()
    expect(naming).to_have_class(re.compile(r"\bactive\b"))
    expect(control("transaction_naming_html")).to_be_visible()
    assert page.evaluate("() => cur_frm.doc.name") == "Accounts Settings"

    open_current("Holiday List Assignment")
    label("from_date", "Assignment Starts From", "Дата начала назначения")
    assert page.evaluate("() => cur_frm.fields_dict.holiday_list.df.options") == "Holiday List"
    assert page.evaluate("() => cur_frm.fields_dict.assigned_to.df.options") == "applicable_for"
    print(f"{language}: native notifications, Print Settings, document naming tab and holiday assignment verified.",
          flush=True)

    # Verify the next tranche through real native visible fields. All remain
    # drafts; no permission, form, project, applicant, or email is persisted.
    def tab(field, en=None, ru=None):
        item = page.locator(f'.page-container:visible [role="tab"][data-fieldname="{field}"]')
        expect(item).to_be_visible()
        if en is not None:
            expect(item).to_have_text(term(en, ru))
        item.click()
        expect(item).to_have_class(re.compile(r"\bactive\b"))

    open_current("Web Form")
    tab("settings_tab")
    label("key_required", "Key required", "Требуется ключ")
    expect(expand_section("form_settings_section", "button_label")).to_have_text(term("Submission", "Отправка"))
    assert page.evaluate("() => cur_frm.fields_dict.doc_type.df.options") == "DocType"
    assert page.evaluate("() => cur_frm.doc.__islocal && !Number(cur_frm.doc.published || 0)")

    open_current("Project")
    tab("details_tab")
    label("expected_start_date", "Expected Start date", "Плановая дата начала")
    label("expected_end_date", "Expected End date", "Плановая дата завершения")
    assert page.evaluate("() => cur_frm.fields_dict.company.df.options") == "Company"
    tab("monitor_progress_tab", "Progress updates", "Сведения о ходе работ")
    label("collect_progress", "Email users for progress updates", "Запрашивать ход работ по почте")
    assert not page.evaluate("() => Number(cur_frm.doc.collect_progress || 0)")

    open_current("Job Offer")
    tab("role_and_joining_tab", "Role & Joining", "Должность и начало работы")
    label("offer_valid_till", "Offer Valid Till", "Предложение действительно до")
    assert page.evaluate("() => cur_frm.doc.status") == "Draft"
    assert page.evaluate("() => cur_frm.fields_dict.status.df.options.split('\\n').includes('Ready to Send')")
    tab("employment_policy_tab", "Employment Policy", "Условия работы")
    label("notice_number_of_days", "Notice Period (Days)", "Срок предупреждения, дней")
    print(f"{language}: native Web Form settings, ERPNext Project dates and HRMS offer terms verified.",
          flush=True)


    # Draft documents only: the smoke does not customize a live sidebar,
    # create an employee policy, set a school's structure, or post a payment.
    open_current("Sidebar")
    label("allowed_item_types", "Allowed Item Types", "Разрешённые типы пунктов")
    label("editor_roles", "Roles That Customize For Everyone", "Роли с правом общей настройки")
    assert page.evaluate("() => cur_frm.fields_dict.allowed_item_types.df.options") == "Sidebar Allowed Item Type"
    assert page.evaluate("() => cur_frm.fields_dict.editor_roles.df.options") == "Has Role"

    open_current("Employee Document Type")
    label("has_number", "Has a Number", "Есть номер")
    label("has_expiry", "Has an Expiry Date", "Есть срок действия")
    assert page.evaluate("() => cur_frm.doc.__islocal")

    open_current("School House")
    label("house_name", "House Name", "Название школьного дома")
    assert page.evaluate("() => cur_frm.doc.doctype") == "School House"

    open_current("Payment Entry")
    receive = control("payment_type").locator('option[value="Receive"]')
    expect(receive).to_have_text(term("Receive", "Получение"))
    assert page.evaluate("() => cur_frm.doc.__islocal")
    print(f"{language}: native sidebar, HR document type, school house and payment types verified.", flush=True)

    # Verify a dev7 change in a rendered native form as well as the installed
    # catalogue. The draft remains unsaved, and its target is still a DocType.
    open_current("Attachment Queue")
    label("document_type", "Target Document Type", "Целевой тип документа")
    assert page.evaluate("() => cur_frm.fields_dict.document_type.df.options") == "DocType"
    assert page.evaluate("() => cur_frm.doc.__islocal")
    # Read the installed ERPNext preset (no writes), then use the bundled
    # Frappe label helper; a personal caption must remain as entered.
    display = page.evaluate("""async () => {
        await new Promise(resolve => frappe.require("list_filter.bundle.js", resolve));
        const {message: doc} = await frappe.db.get_value("List Filter", "Asset-In Use",
            ["name", "filter_name", "is_standard"]);
        const label = frappe.views.ListFilter.prototype.get_layout_label;
        return [doc.name, doc.filter_name, Number(doc.is_standard), label(doc),
            label({...doc, is_standard: 0}), __("User {0} already exists", ["SMOKE"])];
    }""")
    assert display == ["Asset-In Use", "In Use", 1, term("In Use", "Используется"), "In Use",
                       term("User SMOKE already exists", "Пользователь SMOKE уже существует")], display
    print(f"{language}: native Attachment Queue, stock Asset list filter, personal caption and Education message verified.", flush=True)

"""Acceptance checks for the pinned native Education Desk. Caller supplies a synthetic site."""
from playwright.sync_api import expect


def _verify_blank_student_email(page, term, internal_email):
    # The fixture specifies the expected mode independently of Desk metadata.
    # Wait for Education's settings request, then use Save's own validator.
    required, valid = page.evaluate("""async () => {
        await frappe.after_ajax();
        const f = cur_frm;
        if (f.doctype !== "Student" || !f.is_new() || f.doc.student_email_id)
            throw Error("Expected an unsaved Student with blank email");
        await f.set_value("first_name", "Synthetic locale check");
        return [!!f.fields_dict.student_email_id.df.reqd, frappe.ui.form.check_mandatory(f)];
    }""")
    assert required is (not internal_email), "Unexpected Student email requiredness"
    assert valid is internal_email, "Unexpected validation result for blank Student email"
    if internal_email:
        expect(page.locator(".modal:visible")).to_have_count(0)
        return
    dialog = page.locator(".modal:visible").filter(
        has_text=term("Please fill the following mandatory fields before saving:",
                      "Перед сохранением заполните обязательные поля:"))
    expect(dialog).to_be_visible()
    message = term("Student Email Address is required.",
                   "Электронная почта обучающегося — обязательное поле.")
    item = dialog.locator(".msgprint li").filter(has_text=message)
    expect(item).to_have_count(1)
    expect(item).to_have_text(message)
    # Bootstrap ignores hide requests during its opening transition. Use
    # the visible native close control after shown and verify the actual
    # modal/backdrop are gone, not merely that their text was cleared.
    page.wait_for_function("""() => {
        const modal = frappe.msg_dialog?.$wrapper?.data("bs.modal");
        return modal && modal._isShown && !modal._isTransitioning;
    }""")
    dialog.locator(".btn-modal-close").click()
    page.wait_for_function("""() =>
        !frappe.msg_dialog.$wrapper.is(":visible") &&
        !document.querySelector(".modal-backdrop.show")""")


def verify_native_education(page, language, *, internal_email=False):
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

    def open_single(dt):
        page.evaluate("dt => frappe.set_route('Form', dt, dt)", dt)
        page.wait_for_function("""dt => {
            const frm = window.cur_frm;
            return frm?.doctype === dt && frm.doc?.name === dt;
        }""", arg=dt)

    def control(field):
        return page.locator(f'.page-container:visible .frappe-control[data-fieldname="{field}"]:visible').first

    def select(field, options):
        choices = control(field).locator("select")
        expect(choices).to_be_visible()
        for raw, russian in options:
            expect(choices.locator(f'option[value="{raw}"]')).to_have_text(term(raw, russian))
        return choices

    def read_only_choices(field, options):
        # Stock empty read-only fields need not render an HTML select. Verify
        # their exact native metadata and translation lookup without unhiding.
        found = page.evaluate(r"""field => {
            const df = cur_frm.fields_dict[field].df;
            const raw = df.options.split("\n").filter(Boolean);
            return [!!df.read_only, raw.map(v => [v, __(v, null, df.context || df.parent)])];
        }""", field)
        assert found[0], (field, language, found)
        for raw, russian in options:
            assert [raw, term(raw, russian)] in found[1], (field, language, found)
        return [raw for raw, _ in found[1]]

    def help_text(field, english, russian):
        expect(control(field).locator(".help-box")).to_have_text(term(english, russian))

    def button(field, english, russian):
        action = control(field).get_by_role("button", name=term(english, russian), exact=True)
        expect(action).to_be_visible()

    def label(field, english, russian):
        # Restrict to the active form: Desk may keep earlier forms mounted.
        actual = control(field).locator(".control-label, .label-area").first
        expect(actual).to_be_visible()
        expect(actual).to_have_text(term(english, russian))

    page.goto("/desk/education", wait_until="domcontentloaded")
    page.wait_for_function("() => !!window.frappe?.boot?.sysdefaults?.setup_complete")
    expect(page.locator(".links-widget-box .widget-title").get_by_text(
        term("Student Management", "Учёт обучающихся"), exact=True).first).to_be_visible(timeout=30000)
    expect(page.locator(".links-widget-box .widget-title").get_by_text(
        term("Admissions", "Приём"), exact=True).first).to_be_visible()
    applicant_link = page.locator('a.link-item[href$="/student-applicant"]').filter(
        has_text=term("Student Applicant", "Поступающий")).first
    expect(applicant_link).to_be_visible()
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
    label("nationality", "Nationality", "Национальность")
    _verify_blank_student_email(page, term, internal_email)
    print(f"{language}: blank Student email checked, internal mode = {internal_email}.", flush=True)
    assert page.evaluate("() => cur_frm.is_new()")
    page.get_by_role("tab", name=term("Exit", "Выбытие"), exact=True).click()
    label("reason_for_leaving", "Reason For Leaving", "Причина выбытия")
    page.get_by_role("tab", name=term("Address", "Адрес"), exact=True).click()
    label("pincode", "Pincode", "Почтовый индекс")
    label("state", "State", "Регион")

    new_form("Guardian")
    label("alternate_number", "Alternate Number", "Дополнительный телефон")
    label("designation", "Designation", "Должность")
    guardian_section = page.locator(
        '.page-container:visible .form-section[data-fieldname="section_break_13"] .section-head')
    # The pinned Desk renders this header but keeps its entire section hidden
    # while the new guardian has no linked students in the read-only grid.
    expect(guardian_section).to_have_count(1)
    expect(guardian_section).to_be_hidden()
    expect(guardian_section).to_have_text(term("Guardian Of", "Связанные обучающиеся"))

    new_form("Program Enrollment")
    label("student", "Student", "Обучающийся")
    label("program", "Program", "Образовательная программа")
    label("enrollment_date", "Enrollment Date", "Дата зачисления на программу")

    new_form("Student Group")
    label("student_group_name", "Student Group Name", "Название учебной группы")
    label("max_strength", "Max Strength", "Максимальное число обучающихся")
    help_text("max_strength", "Set 0 for no limit", "0 — без ограничения численности")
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

    open_single("Program Enrollment Tool")
    label("get_students_from", "Get Students From", "Источник списка обучающихся")
    sources = select("get_students_from", (("Student Applicant", "Поступающий"),
                                           ("Program Enrollment", "Зачисление на программу")))
    button("get_students", "Get Students", "Заполнить список обучающихся")
    button("enroll_students", "Enroll Students", "Зачислить обучающихся")
    sources.select_option("Student Applicant")
    comment = term('Only the Student Applicant with the status "Approved" will be selected in the table below.',
                   'В список попадут только поступающие с утверждённой заявкой.')
    expect(page.locator(".page-container:visible").get_by_text(comment, exact=True)).to_be_visible()
    sources.select_option("Program Enrollment")
    label("new_program", "New Program", "Программа зачисления")
    label("new_academic_year", "New Academic Year", "Учебный год зачисления")
    page.wait_for_function("() => cur_frm.doc.get_students_from === 'Program Enrollment'")

    open_single("Student Group Creation Tool")
    button("get_courses", "Get Courses", "Заполнить список курсов")
    expect(page.locator(".page-container:visible .primary-action").filter(
        has_text=term("Create Student Groups", "Создать учебные группы")).first).to_be_visible()
    label("separate_groups", "Separate course based Group for every Batch",
          "Создать отдельную группу по курсу для каждого потока")
    help_text("academic_term", "Leave blank if you make students groups per year",
              "Оставьте поле пустым, если формируете группы на весь учебный год.")

    open_single("Student Attendance Tool")
    label("based_on", "Based On", "Как отметить посещаемость")
    based_on = select("based_on", (("Student Group", "Учебная группа"),
                                  ("Course Schedule", "Расписание занятий")))
    based_on.select_option("Course Schedule")
    label("course_schedule", "Course Schedule", "Расписание занятий")
    based_on.select_option("Student Group")
    select("group_based_on", (("Batch", "Учебный поток"), ("Course", "Курс"), ("Activity", "Занятие")))
    page.wait_for_function("() => cur_frm.doc.based_on === 'Student Group'")

    new_form("Student Attendance")
    statuses = select("status", (("Present", "Присутствует"), ("Absent", "Отсутствует"),
                                 ("Leave", "Отсутствие по заявлению")))
    statuses.select_option("Leave")
    page.wait_for_function("() => cur_frm.doc.status === 'Leave'")
    assert page.evaluate("() => __('Leave', null, 'Employee')") == term("Leave", "Отпуск")
    print(f"{language}: native bulk enrollment, group creation, attendance tool and attendance status labels OK.",
          flush=True)


    def checked_program_link(doctype, fetch_from=None):
        # On both stock forms this is populated from the group and hidden
        # while empty. Check the exact native lookup without unhiding,
        # synthesizing record values or changing the raw metadata.
        program = page.evaluate("""() => {
            const df = cur_frm.fields_dict.program.df;
            return [__(df.label, null, df.parent), df.parent, df.options, Boolean(df.read_only)];
        }""")
        assert program == [term("Program", "Образовательная программа"), doctype, "Program", True]
        if fetch_from:
            assert page.evaluate("() => cur_frm.fields_dict.program.df.fetch_from") == fetch_from

    open_single("Course Scheduling Tool")
    checked_program_link("Course Scheduling Tool")
    label("course_start_date", "Course Start Date", "Дата начала курса")
    label("course_end_date", "Course End Date", "Дата окончания курса")
    label("from_time", "From Time", "Время начала")
    label("to_time", "To Time", "Время окончания")
    label("instructor", "Instructor", "Преподаватель")
    label("room", "Room", "Кабинет")
    expect(page.locator(".page-container:visible .primary-action").filter(
        has_text=term("Schedule Course", "Запланировать занятия")).first).to_be_visible()
    days = page.locator(".page-container:visible .days-editor")
    monday = days.get_by_role("checkbox", name=term("Monday", "Понедельник"), exact=True)
    expect(monday).to_be_visible()
    monday.check()
    page.wait_for_function("() => cur_frm.days.get_checked_options().includes('Monday')")
    label("class_schedule_color", "Class Schedule Color", "Цвет занятия")
    schedule_colors = (("teal", "зелёно-бирюзовый"), ("violet", "сине-фиолетовый"), ("amber", "янтарный"))
    select("class_schedule_color", schedule_colors).select_option("amber")
    page.wait_for_function("() => cur_frm.doc.class_schedule_color === 'amber'")

    new_form("Course Schedule")
    label("schedule_date", "Schedule Date", "Дата занятия")
    label("instructor", "Instructor", "Преподаватель")
    label("room", "Room", "Кабинет")
    checked_program_link("Course Schedule", "student_group.program")
    select("class_schedule_color", schedule_colors)
    assert page.evaluate("() => cur_frm.fields_dict.room.df.options") == "Room"
    assert page.evaluate("() => cur_frm.fields_dict.instructor.df.options") == "Instructor"
    assert page.evaluate("() => __('Room')") == term("Room", "Кабинет")
    print(f"{language}: stock course scheduling tool and event form render; weekday, color and Link IDs unchanged.",
          flush=True)


    new_form("Student Applicant")
    label("application_date", "Application Date", "Дата подачи заявления")
    label("program", "Program", "Образовательная программа")
    assert page.evaluate("""() => {
        const df = cur_frm.fields_dict.program.df;
        return [df.fieldtype, df.options];
    }""") == ["Link", "Program"]
    # This status is readonly and has no value on a new applicant; preserve
    # the stock field label/context and options without simulating a save.
    applicant_status = page.evaluate(r"""() => {
        const df = cur_frm.fields_dict.application_status.df;
        const raw = df.options.split("\n");
        return [__(df.label, null, df.parent), !!df.read_only, raw,
            raw.map(value => __(value, null, df.parent))];
    }""")
    assert applicant_status == [
        term("Application Status", "Статус заявления"), True,
        ["Applied", "Approved", "Rejected", "Admitted"],
        [term("Applied", "Подано"), term("Approved", "Утверждено"),
         term("Rejected", "Отклонено"), term("Admitted", "Зачислен")],
    ]
    assert page.evaluate("() => __('Applied')") == "Applied"
    assert page.evaluate("() => __('Application Status', null, 'Job Applicant')") == term(
        "Application Status", "Статус приложения")
    page.get_by_role("tab", name=term("Personal Details", "Личные данные"), exact=True).click()
    label("nationality", "Nationality", "Национальность")
    page.get_by_role("tab", name=term("Address", "Адрес"), exact=True).click()
    label("pincode", "Pincode", "Почтовый индекс")
    label("state", "State", "Регион")

    new_form("Student Admission")
    label("admission_start_date", "Admission Start Date", "Дата начала приёма")
    label("admission_end_date", "Admission End Date", "Дата окончания приёма")
    label("route", "Route", "Адрес страницы")
    requirements = page.locator(
        '.page-container:visible .form-section[data-fieldname="section_break_5"] .section-head'
    )
    expect(requirements).to_be_visible()
    expect(requirements).to_have_text(term("Eligibility and Details", "Условия приёма"))
    assert page.evaluate("() => cur_frm.fields_dict.program_details.df.options") == "Student Admission Program"
    # Exercise stock client validation on a disposable unsaved form. Do not
    # click Save, publish anything or issue a server-side workflow command.
    await_through_js = """async () => {
        await cur_frm.set_value("admission_start_date", "2099-09-02");
        try {
            await cur_frm.set_value("admission_end_date", "2099-09-01");
        } catch (_) {
            // The native validator displays its localized error in a dialog.
        }
    }"""
    page.evaluate(await_through_js)
    msg = term("Admission End Date should be greater than Admission Start Date.",
               "Дата окончания приёма должна быть позже даты начала.")
    dialog = page.locator(".modal:visible").filter(has_text=msg)
    expect(dialog.get_by_text(msg, exact=True).first).to_be_visible()
    dialog.locator(".btn-modal-close").click()
    expect(dialog).to_have_count(0)
    print(f"{language}: native admissions forms, raw statuses and date validation verified without saving.",
          flush=True)


    new_form("Academic Year")
    label("academic_year_name", "Academic Year Name", "Название учебного года")
    label("year_start_date", "Year Start Date", "Дата начала учебного года")
    label("year_end_date", "Year End Date", "Дата окончания учебного года")

    new_form("Academic Term")
    label("term_name", "Term Name", "Название учебного периода")
    label("term_start_date", "Term Start Date", "Дата начала учебного периода")
    label("term_end_date", "Term End Date", "Дата окончания учебного периода")
    assert page.evaluate("() => cur_frm.fields_dict.academic_year.df.options") == "Academic Year"

    new_form("Program")
    label("program_name", "Program Name", "Название образовательной программы")
    label("program_abbreviation", "Program Abbreviation", "Сокращённое название программы")
    label("department", "Department", "Подразделение")
    assert page.evaluate("() => cur_frm.fields_dict.department.df.options") == "Department"
    assert page.evaluate("() => cur_frm.fields_dict.courses.df.options") == "Program Course"

    new_form("Course")
    label("course_name", "Course Name", "Название курса")
    page.get_by_role("tab", name=term("Assessment", "Оценивание"), exact=True).click()
    label("default_grading_scale", "Default Grading Scale", "Шкала оценивания по умолчанию")

    new_form("Instructor")
    label("instructor_name", "Instructor Name", "ФИО преподавателя")
    select("status", (("Active", "Активен"), ("Left", "Выбыл")))
    assert page.evaluate("() => cur_frm.fields_dict.employee.df.options") == "Employee"
    assert page.evaluate("() => __('Left', null, 'Job Applicant')") == term("Left", "Слева")

    new_form("Room")
    label("room_name", "Room Name", "Название кабинета")
    label("room_number", "Room Number", "Номер кабинета")
    label("seating_capacity", "Seating Capacity", "Количество мест")

    open_single("Education Settings")
    label("current_academic_year", "Current Academic Year", "Текущий учебный год")
    label("current_academic_term", "Current Academic Term", "Текущий учебный период")
    label("user_creation_skip", "Skip User creation for new Student",
          "Не создавать учётную запись новому обучающемуся")
    account_help = term(
        "By default, a new User is created for every new Student. If enabled, no new User will be created when a new Student is created.",
        "По умолчанию при создании карточки обучающегося создаётся и учётная запись. При включении настройки учётная запись не создаётся.",
    )
    expect(control("user_creation_skip").get_by_text(account_help, exact=True)).to_be_visible()
    label("instructor_created_by", "Instructor Records to be created by", "Как формировать идентификаторы преподавателей")
    select("instructor_created_by", (("Full Name", "Полное имя"), ("Naming Series", "Серия названий"),
                                     ("Employee Number", "Табельный номер")))
    page.get_by_role("tab", name=term("Portal Settings", "Настройки портала"), exact=True).click()
    label("attendance_based_on_course_schedule", "Attendance Based on Course Schedule",
          "Вести посещаемость по расписанию занятий")
    label("school_college_name_abbreviation", "School / College Name Abbreviation",
          "Сокращённое название образовательной организации")
    print(f"{language}: stock school setup, calendar, programs and staff labels render; original codes unchanged.",
          flush=True)


    page.goto("/desk/education", wait_until="domcontentloaded")
    expect(page.locator(".links-widget-box .widget-title").get_by_text(
        term("Assessment", "Оценивание"), exact=True).first).to_be_visible(timeout=30000)
    expect(page.locator(".links-widget-box .widget-title").get_by_text(
        term("Fee Management", "Управление оплатой обучения"), exact=True).first).to_be_visible()
    expect(page.locator(".ce-header").get_by_text(
        term("Your Shortcuts", "Быстрый доступ"), exact=True).first).to_be_visible()
    expect(page.locator(".ce-header").get_by_text(
        term("Reports & Masters", "Отчёты и справочники"), exact=True).first).to_be_visible()
    for raw_path, source, russian in (
        ("program", "Program", "Образовательная программа"),
        ("instructor", "Instructor", "Преподаватель"),
        ("room", "Room", "Кабинет"),
    ):
        link = page.locator(f'a.link-item[href$="/{raw_path}"]').filter(has_text=term(source, russian)).first
        expect(link).to_be_visible()
    assert page.evaluate("() => __('{} Unpaid').replace('{}', 3)") == term("3 Unpaid", "Не оплачено: 3")
    plan_link = page.locator('a.link-item[href$="/assessment-plan"]').filter(
        has_text=term("Assessment Plan", "План оценивания")).first
    expect(plan_link).to_be_visible()
    plan_link.click()
    page.wait_for_function("""() => {
        const [view, dt] = frappe.get_route();
        return view === "List" && dt === "Assessment Plan";
    }""")

    new_form("Assessment Plan")
    label("assessment_name", "Assessment Name", "Название оценивания")
    label("assessment_group", "Assessment Group", "Группа оценивания")
    label("grading_scale", "Grading Scale", "Шкала оценивания")
    label("room", "Room", "Кабинет")
    label("examiner", "Examiner", "Экзаменатор")
    label("maximum_assessment_score", "Maximum Assessment Score", "Максимальный балл за работу")
    label("assessment_criteria", "Assessment Criteria", "Критерии оценивания")
    assert page.evaluate("""() => ["grading_scale", "room", "examiner", "assessment_criteria"]
        .map(f => cur_frm.fields_dict[f].df.options)""") == [
        "Grading Scale", "Room", "Instructor", "Assessment Plan Criteria"
    ]

    new_form("Grading Scale")
    label("grading_scale_name", "Grading Scale Name", "Название шкалы оценивания")
    label("intervals", "Intervals", "Интервалы оценок")
    assert page.evaluate("() => cur_frm.fields_dict.intervals.df.options") == "Grading Scale Interval"

    new_form("Assessment Result")
    label("assessment_plan", "Assessment Plan", "План оценивания")
    label("details", "Details", "Баллы по критериям")
    assert page.evaluate("""() => {
        const df = cur_frm.fields_dict.grade.df;
        return [__(df.label, null, df.parent), !!df.read_only, cur_frm.fields_dict.details.df.options];
    }""") == [term("Grade", "Оценка"), True, "Assessment Result Detail"]
    upstream_grade = page.evaluate("""() => [
        __('Grade', null, 'Payroll Entry'), __('Grade'), __('Maximum Score', null, 'Appraisal')
    ]""")
    assert upstream_grade[0] == upstream_grade[1]
    assert upstream_grade[0] == term("Grade", "Грейд")
    assert upstream_grade[2] == "Maximum Score"

    open_single("Assessment Result Tool")
    label("assessment_plan", "Assessment Plan", "План оценивания")
    assert page.evaluate("() => cur_frm.fields_dict.assessment_plan.df.options") == "Assessment Plan"

    open_single("Student Report Generation Tool")
    label("show_marks", "Show Marks", "Показывать баллы")
    label("assessment_group", "Assessment Group", "Группа оценивания")
    expect(page.locator(".page-container:visible .primary-action").filter(
        has_text=term("Print Report Card", "Печать ведомости")).first).to_be_visible()

    new_form("Question")
    label("question", "Question", "Вопрос")
    label("options", "Options", "Варианты ответа")
    assert read_only_choices("question_type", (
        ("Single Correct Answer", "Один правильный ответ"),
        ("Multiple Correct Answer", "Несколько правильных ответов"),
    )) == ["Single Correct Answer", "Multiple Correct Answer"]

    new_form("Quiz")
    label("passing_score", "Passing Score", "Проходной балл")
    help_text("max_attempts", "Enter 0 to waive limit", "0 — не ограничивать число попыток")
    selection = select("grading_basis", (
        ("Latest Highest Score", "Лучший балл среди попыток"),
        ("Latest Attempt", "Балл последней попытки"),
    ))
    selection.select_option("Latest Attempt")
    page.wait_for_function("() => cur_frm.doc.grading_basis === 'Latest Attempt'")
    # Call the same native duplicate detector as the Validate event, but with
    # synthetic rows and no save/publish/API request.
    page.evaluate("""() => {
        const row = {question_link: 'SYNTHETIC-QUESTION'};
        try { cur_frm.events.check_duplicate_question([row, {...row}]); }
        catch (_) { /* frappe.throw opened the normal Desk message dialog. */ }
    }""")
    duplicate_text = term("The question cannot be duplicate", "Вопросы в тесте не должны повторяться.")
    dialog = page.locator(".modal:visible").filter(has_text=duplicate_text)
    expect(dialog.get_by_text(duplicate_text, exact=True).first).to_be_visible()
    dialog.locator(".btn-modal-close").click()
    expect(dialog).to_have_count(0)
    print(f"{language}: native assessment/gradebook/report entry, question and quiz render; duplicate test validation OK.",
          flush=True)

    new_form("Fee Structure")
    label("company", "Company", "Организация")
    help_text("company", "Ledger Entries will be created against the company mentioned here.",
              "Проводки будут созданы для указанной организации.")
    label("components", "Components", "Позиции начисления")
    assert page.evaluate("""() => ["company", "components", "naming_series"]
        .map(f => cur_frm.fields_dict[f].df.options)""") == [
        "Company", "Fee Component", "EDU-FST-.YYYY.-",
    ]

    new_form("Fee Schedule")
    label("fee_structure", "Fee Structure", "Структура начислений")
    label("send_email", "Send Payment Request Email", "Отправить запрос оплаты по электронной почте")
    assert read_only_choices("status", (
        ("Invoice Pending", "Ожидает создания счёта"),
        ("Order Pending", "Ожидает создания заказа"),
        ("Invoice Created", "Счёт создан"),
        ("Order Created", "Заказ создан"),
    )) == ["Draft", "Cancelled", "Invoice Pending", "Order Pending", "In Process",
           "Invoice Created", "Order Created", "Failed"]
    assert page.evaluate("() => cur_frm.fields_dict.naming_series.df.options") == "EDU-FSH-.YYYY.-"

    new_form("Student Leave Application")
    label("mark_as_present", "Mark as Present", "Отметить как присутствующего")
    label("attendance_based_on", "Attendance Based On", "Как учитывать отсутствие")
    select("attendance_based_on", (("Student Group", "Учебная группа"),
                                   ("Course Schedule", "Расписание занятий"))).select_option("Course Schedule")
    page.wait_for_function("() => cur_frm.doc.attendance_based_on === 'Course Schedule'")
    label("course_schedule", "Course Schedule", "Расписание занятий")
    assert page.evaluate("() => cur_frm.fields_dict.course_schedule.df.options") == "Course Schedule"
    print(f"{language}: fee structure, fee schedule and student leave native UI verified without sending, billing or saving.",
          flush=True)


    new_form("Course Activity")
    label("activity_date", "Activity Date", "Дата активности")
    select("content_type", (("Article", "Статья"),)).select_option("Article")
    page.wait_for_function("() => cur_frm.doc.content_type === 'Article'")

    new_form("Course Enrollment")
    label("enrollment_date", "Enrollment Date", "Дата зачисления на курс")

    new_form("Student Log")
    select("type", (("Academic", "Учёба"), ("Achievement", "Достижение"))).select_option("Academic")
    page.wait_for_function("() => cur_frm.doc.type === 'Academic'")

    # The Web Form already exists and is published on this disposable upstream
    # fixture. Open it read-only as the same synthetic administrator, never
    # click Submit and never change publication or access.
    portal = page.context.new_page()
    try:
        # Use the existing authenticated User.language set by the caller,
        # not an unrecognised query-string language or injected messages.
        response = portal.goto("/student-applicant/new", wait_until="domcontentloaded")
        assert response is not None and response.ok
        expect(portal.locator("html")).to_have_attribute("lang", language)
        portal.wait_for_function("() => !!window.frappe?.web_form?.fields_dict?.program")
        for field, english, russian in (
            ("program", "Program", "Образовательная программа"),
            ("student_email_id", "Student Email ID", "Электронная почта обучающегося"),
        ):
            portal_label = portal.locator(f'.web-form [data-fieldname="{field}"]:visible .control-label').first
            expect(portal_label).to_be_visible()
            expect(portal_label).to_have_text(term(english, russian))
        # Pinned Web Form converts Link to Autocomplete and supplies the
        # eligible record IDs, not the Desk control's DocType name.
        programs = portal.request.get("/api/resource/Program", params={
            "fields": '["name"]', "limit_page_length": 0,
        })
        assert programs.ok
        ids = sorted(record["name"] for record in programs.json()["data"])
        autocomplete = portal.evaluate("""() => {
            const control = frappe.web_form.fields_dict.program;
            return [control.df.fieldtype, control.df.fieldname,
                control.get_data().map(option => option.value).sort()];
        }""")
        assert autocomplete == ["Autocomplete", "program", ids], autocomplete
    finally:
        portal.close()
    print(f"{language}: native content and public applicant labels render; raw routes and controls unchanged.",
          flush=True)

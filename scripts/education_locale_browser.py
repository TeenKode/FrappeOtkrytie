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
    assert page.evaluate("() => __('Room', null, 'Employee')") == "Room"
    print(f"{language}: stock course scheduling tool and event form render; weekday, color and Link IDs unchanged.",
          flush=True)

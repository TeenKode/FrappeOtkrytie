import csv
import gettext
import io
from pathlib import Path
import re
from string import Formatter
from tempfile import TemporaryDirectory
import unittest

from babel.messages import mofile, pofile

from scripts.education_locale_inventory import APPS, COLUMNS, DOCTYPES, ROOT, SNAPSHOT, format_tsv, read_catalogs
from scripts.frappe_admin_locale_inventory import catalog_keys as frappe_admin_keys


# Existing Education inventory does not pretend to count other apps' forms.
# These precise contextual exceptions are covered by the separate native admin
# Chromium smoke and the all-app extractor. Any unaccounted PO key still fails.
ADMIN_CONTEXT_KEYS = {
    ("User", "Dock"), ("User", "Floating"),
    ("User", "Pinned sits beside the sidebar. Floating slides in from the left edge."),
    ("User", "Show My Space"), ("User", "Add a link to your own private workspaces in the user menu."),
    ("User", "Report Settings"), ("User", "Split view in reports"),
    ("User", "Open linked documents in a side panel instead of navigating away from the report."),
    ("Department", "Company"), ("Shift Assignment", "Company"),
    ("Employee Onboarding", "Boarding Status"),
}


def slots(value):
    return sorted((field, fmt, conv or "") for _, field, fmt, conv in Formatter().parse(value)
                  if field is not None)


class EducationLocaleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with (ROOT / "otkrytie/locale/ru.po").open("rb") as src:
            cls.catalog = pofile.read_po(src, abort_invalid=True)
        mo = io.BytesIO()
        mofile.write_mo(mo, cls.catalog)
        cls.ru = gettext.GNUTranslations(io.BytesIO(mo.getvalue()))
        with SNAPSHOT.open(encoding="utf-8", newline="") as f:
            reader = csv.reader(f, delimiter="\t")
            if tuple(next(reader)) != COLUMNS:
                raise AssertionError("Unexpected inventory columns")
            cls.rows = [tuple(row) for row in reader]

    def test_installed_inventory_reads_the_bench_and_never_falls_back_to_checkout(self):
        with TemporaryDirectory() as directory:
            apps = Path(directory)
            for name in (*APPS, "otkrytie"):
                (apps / name / name / "locale").mkdir(parents=True)
            with self.assertRaisesRegex(ValueError, "Missing installed"):
                read_catalogs(apps, installed=True)
            (apps / "otkrytie/otkrytie/locale/ru.po").write_text(
                'msgid "Fixture"\nmsgstr "Пример"\n', encoding="utf-8")
            self.assertEqual(read_catalogs(apps, installed=True), {("Fixture", None): ("otkrytie", "Пример")})

    def test_inventory_round_trip_and_source_coverage(self):
        self.assertEqual(format_tsv(sorted(set(self.rows))), SNAPSHOT.read_text())
        self.assertTrue(set(DOCTYPES) <= {row[0] for row in self.rows})
        self.assertIn(("Student", "naming_series", "option", "EDU-STU-.YYYY.-",
                       "code", "EDU-STU-.YYYY.-"), self.rows)
        represented = set()
        for surface, ref, kind, src, origin, ru in self.rows:
            self.assertIn(origin, {"frappe", "erpnext", "education", "hrms", "otkrytie", "code", "internal", "unwrapped", "inactive", "hidden", "missing"})
            if origin == "missing":
                self.assertEqual(ru, "—")
            if origin in {"code", "internal", "unwrapped", "inactive", "hidden"}:
                self.assertEqual(ru, src)
            if origin != "otkrytie":
                continue
            ctx = surface if kind in {"label", "option", "description"} else None
            key = src.strip() if kind == "message" and ref.endswith(".py") else src
            message = self.catalog.get(key, context=ctx) if ctx else None
            if not message:
                message = self.catalog.get(key)
            with self.subTest(surface=surface, reference=ref, source=src):
                self.assertIsNotNone(message)
                self.assertEqual(message.string, ru)
                represented.add((message.context, message.id))
        self.assertFalse(ADMIN_CONTEXT_KEYS & represented)
        scoped = {(ctx or None, text) for ctx, text in frappe_admin_keys()}
        business = {(ctx or None, text) for ctx, text in frappe_admin_keys(profile="organization-hr")}
        operations = {(ctx or None, text) for ctx, text in frappe_admin_keys(profile="school-operations")}
        common = {(ctx or None, text) for ctx, text in frappe_admin_keys(profile="common-native-work")}
        staff = {(ctx or None, text) for ctx, text in frappe_admin_keys(profile="staff-navigation")}
        messages = {(ctx or None, text) for ctx, text in frappe_admin_keys(profile="education-desk-filters")}
        # These nine native keys are also measured in the bounded Education
        # inventory. All other keys are disjoint; no broad exemptions.
        self.assertEqual(staff & represented, {("Program Enrollment","School House"),
                         ("School House","House Name"), (None,"School House")})
        self.assertEqual(messages & represented, {(None, s) for s in (
            "This is based on the attendance of this Student", "Mandatory Fields",
            "{0} or {1} is mandatory", "Please select Course", "Please select Program",
            "Please fill in all the mandatory fields.")})
        self.assertFalse(staff & (scoped | business | operations | common))
        self.assertFalse(messages & (ADMIN_CONTEXT_KEYS | scoped | business | operations | common | staff))
        self.assertFalse((scoped | business | operations | common | staff) & ADMIN_CONTEXT_KEYS)
        self.assertFalse(common & (represented | scoped | business | operations))
        self.assertFalse(operations & (represented | scoped | business))
        self.assertFalse(scoped & represented)
        self.assertEqual(business & represented, {(None, "Company")})
        # These new plain keys have independent pinned source witnesses; only the
        # explicit overlap below is also covered by the older bounded Education slice.
        with (ROOT / "docs/localization/next/education-core.tsv").open(newline="",encoding="utf8") as f:
            next_keys = {(None, r["source"]) for r in csv.DictReader(f,delimiter="\t")}
        self.assertEqual(len(next_keys), 41)
        self.assertEqual(next_keys & represented, {(None,k) for k in ['Compare List function takes on list arguments', 'Newsletter', 'Programs', 'Topics']})
        self.assertFalse(next_keys & (ADMIN_CONTEXT_KEYS | scoped | business | operations | common | staff | messages))
        with (ROOT / "docs/localization/next/core-metadata.tsv").open(newline="",encoding="utf8") as f:
            core_keys = {(r["context"] or None,r["source"]) for r in csv.DictReader(f,delimiter="\t")}
        self.assertEqual(len(core_keys),61)
        self.assertFalse(core_keys & (represented | ADMIN_CONTEXT_KEYS | scoped | business | operations | common | staff | messages | next_keys))
        with (ROOT / "docs/localization/next/optional-metadata.tsv").open(newline="",encoding="utf8") as f:
            optional={(r["context"] or None,r["source"]) for r in csv.DictReader(f,delimiter="\t")}
        self.assertEqual(len(optional),366)
        self.assertFalse(optional & (represented | ADMIN_CONTEXT_KEYS | scoped | business | operations | common | staff | messages | next_keys | core_keys))
        with (ROOT / "docs/localization/next/accepted-layers.tsv").open(newline="",encoding="utf8") as f:
            accepted={(r["context"] or None,r["source"]) for r in csv.DictReader(f,delimiter="\t")}
        self.assertEqual(len(accepted),1520)
        self.assertFalse(accepted & (represented | ADMIN_CONTEXT_KEYS | scoped | business | operations | common | staff | messages | next_keys | core_keys | optional))
        with (ROOT / "docs/localization/next/desk-primary.tsv").open(newline="",encoding="utf8") as f:
            desk={(None,r["source"]) for r in csv.DictReader(f,delimiter="\t")}
        self.assertEqual(len(desk),66)
        self.assertFalse(desk & (represented | ADMIN_CONTEXT_KEYS | scoped | business | operations | common | staff | messages | next_keys | core_keys | optional | accepted))
        with (ROOT / "docs/localization/next/expansion-new.tsv").open(newline="",encoding="utf8") as f:
            expansion={(r["context"] or None,r["source"]) for r in csv.DictReader(f,delimiter="\t")}
        self.assertEqual(len(expansion),910)
        self.assertFalse(expansion & (represented | ADMIN_CONTEXT_KEYS | scoped | business | operations | common | staff | messages | next_keys | core_keys | optional | accepted | desk))
        with (ROOT / "docs/localization/next/print-stock.tsv").open(newline="",encoding="utf8") as f:
            printstock={(r["context"] or None,r["source"]) for r in csv.DictReader(f,delimiter="\t")}
        self.assertEqual(len(printstock),1034)
        self.assertFalse(printstock & (represented | ADMIN_CONTEXT_KEYS | scoped | business | operations | common | staff | messages | next_keys | core_keys | optional | accepted | desk | expansion))
        with (ROOT / "docs/localization/next/core-import-rights.tsv").open(newline="",encoding="utf8") as f:
            newcore={(r["context"] or None,r["source"]) for r in csv.DictReader(f,delimiter="\t")}
        self.assertEqual(len(newcore),201)
        self.assertFalse(newcore & (represented | ADMIN_CONTEXT_KEYS | scoped | business | operations | common | staff | messages | next_keys | core_keys | optional | accepted | desk | expansion | printstock))
        with (ROOT / "docs/localization/next/flow-navigation.tsv").open(newline="",encoding="utf8") as f:
            navflow={(r["context"] or None,r["source"]) for r in csv.DictReader(f,delimiter="\t")}
        self.assertEqual(len(navflow),421)
        self.assertFalse(navflow & (represented | ADMIN_CONTEXT_KEYS | scoped | business | operations | common | staff | messages | next_keys | core_keys | optional | accepted | desk | expansion | printstock | newcore))
        with (ROOT / "docs/localization/next/lists-kanban.tsv").open(newline="",encoding="utf8") as f:
            viewkeys={(r["context"] or None,r["source"]) for r in csv.DictReader(f,delimiter="\t")}
        self.assertEqual(len(viewkeys),217)
        self.assertFalse(viewkeys & (represented | ADMIN_CONTEXT_KEYS | scoped | business | operations | common | staff | messages | next_keys | core_keys | optional | accepted | desk | expansion | printstock | newcore | navflow))
        with (ROOT / "docs/localization/next/native-studio.tsv").open(newline="",encoding="utf8") as f:
            studiokeys={(r["context"] or None,r["source"]) for r in csv.DictReader(f,delimiter="\t")}
        self.assertEqual(len(studiokeys),223)
        self.assertFalse(studiokeys & (represented | ADMIN_CONTEXT_KEYS | scoped | business | operations | common | staff | messages | next_keys | core_keys | optional | accepted | desk | expansion | printstock | newcore | navflow | viewkeys))
        with (ROOT / "docs/localization/next/desk-editor-tail.tsv").open(newline="",encoding="utf8") as f:
            tailkeys={(r["context"] or None,r["source"]) for r in csv.DictReader(f,delimiter="\t")}
        self.assertEqual(len(tailkeys),302)
        self.assertFalse(tailkeys & (represented | ADMIN_CONTEXT_KEYS | scoped | business | operations | common | staff | messages | next_keys | core_keys | optional | accepted | desk | expansion | printstock | newcore | navflow | viewkeys | studiokeys))
        portalkeys=set()
        for filename in ("portal-auth-print.tsv","explorer-and-webform.tsv","hr-telemetry-display.tsv"):
            with (ROOT / "docs/localization/next" /filename).open(newline="",encoding="utf8") as f:
                portalkeys.update((r["context"] or None,r["source"]) for r in csv.DictReader(f,delimiter="\t"))
        self.assertEqual(len(portalkeys),268)
        self.assertFalse(portalkeys & (represented | ADMIN_CONTEXT_KEYS | scoped | business | operations | common | staff | messages | next_keys | core_keys | optional | accepted | desk | expansion | printstock | newcore | navflow | viewkeys | studiokeys | tailkeys))
        historical = represented | ADMIN_CONTEXT_KEYS | scoped | business | operations | common | staff | messages | next_keys | core_keys | optional | accepted | desk | expansion | printstock | newcore | navflow | viewkeys | studiokeys | tailkeys | portalkeys | {(None, "day")}
        with (ROOT / "docs/school-foundation/education-locale.tsv").open(newline="",encoding="utf8") as f:
            school = {(r["context"] or None,r["source"]):r["russian"] for r in csv.DictReader(f,delimiter="\t")}
        self.assertEqual(len(school),31)
        self.assertFalse(school.keys() & historical)
        with (ROOT / "docs/school-foundation/relationship-locale.tsv").open(newline="", encoding="utf8") as f:
            relationships = {(r["context"] or None, r["source"]): r["russian"]
                             for r in csv.DictReader(f, delimiter="\t")}
        self.assertEqual(len(relationships), 11)
        self.assertFalse(relationships.keys() & (historical | school.keys()))
        self.assertFalse({key for _, key in relationships} & {key for _, key in historical | school.keys()})
        with (ROOT / "docs/school-foundation/integrity-locale.tsv").open(newline="", encoding="utf8") as f:
            integrity = {(r["context"] or None, r["source"]): r["russian"]
                         for r in csv.DictReader(f, delimiter="\t")}
        self.assertEqual(len(integrity), 2)
        self.assertFalse(integrity.keys() & (historical | school.keys() | relationships.keys()))
        with (ROOT / "docs/school-foundation/registry-navigation-locale.tsv").open(newline="", encoding="utf8") as f:
            registry_navigation = {(r["context"] or None, r["source"]): r["russian"]
                                   for r in csv.DictReader(f, delimiter="\t")}
        self.assertEqual(len(registry_navigation), 18)
        with (ROOT / "docs/school-foundation/rooms-locale.tsv").open(newline="", encoding="utf8") as f:
            rooms = {(r["context"] or None, r["source"]): r["russian"]
                     for r in csv.DictReader(f, delimiter="\t")}
        self.assertEqual(len(rooms), 6)
        self.assertFalse(rooms.keys() & registry_navigation.keys())
        registry_navigation.update(rooms)
        self.assertFalse(registry_navigation.keys() & (historical | school.keys() | relationships.keys() | integrity.keys()))
        with (ROOT / "docs/localization/ru-repair.tsv").open(newline="", encoding="utf8") as f:
            repair = {(r["context"] or None, r["source"]): r["russian"]
                      for r in csv.DictReader(f, delimiter="\t")}
        self.assertEqual(len(repair), 25)
        self.assertEqual(repair.keys() & historical, {(None, "Nationality")})
        self.assertFalse(repair.keys() & (school.keys() | relationships.keys() | integrity.keys() | registry_navigation.keys()))
        self.assertEqual({(m.context, m.id) for m in self.catalog if m.id},
                         historical | school.keys() | relationships.keys() | integrity.keys() | registry_navigation.keys() | repair.keys())
        for (context, key), russian in (school | relationships | integrity | registry_navigation | repair).items():
            self.assertEqual(self.catalog.get(key,context=context).string,russian)
            self.assertEqual(self.ru.pgettext(context,key) if context else self.ru.gettext(key),russian)
        for ctx, source in ADMIN_CONTEXT_KEYS:
            self.assertIsNotNone(self.catalog.get(source, context=ctx))
            if source == "Company":
                self.assertEqual(self.ru.gettext(source), "Организация")
            elif (ctx, source) == ("User", "Dock"):
                # The User preference remains independently scoped. A verified Desk
                # DocType now has the same display label; neither raw value changes.
                self.assertIn((None,"Dock"),core_keys)
                self.assertEqual(self.ru.gettext("Dock"), "Панель навигации")
                self.assertEqual(self.ru.pgettext("User","Dock"), "Панель навигации")
            elif ctx=="User" and source in {"Floating","Show My Space","Add a link to your own private workspaces in the user menu."}:
                # The actual Desk settings renderer calls plain __(), but native DocField
                # labels still use the original context and retain all saved wire values.
                expected={
                    "Floating":("Выдвижная","Выдвижная"),
                    "Show My Space":("Показывать «Моё пространство»","Показывать «Моё пространство»"),
                    "Add a link to your own private workspaces in the user menu.":("Добавляет в меню пользователя ссылку на его личные рабочие пространства.","Добавить в меню пользователя ссылку на ваши личные рабочие области."),
                }
                self.assertIn((None,source),navflow)
                self.assertEqual(self.ru.pgettext(ctx,source),expected[source][0])
                self.assertEqual(self.ru.gettext(source),expected[source][1])
            else:
                self.assertIsNone(self.catalog.get(source))

    def test_context_isolation_and_english_keys(self):
        expected = {
            ("Student", "Exit"): "Выбытие", ("Student", "State"): "Регион",
            ("Student", "Pincode"): "Почтовый индекс", ("Student", "Joining Date"): "Дата зачисления",
            ("Guardian", "Designation"): "Должность",
            ("Program Enrollment", "Program"): "Образовательная программа",
            ("Student Group", "Batch"): "Учебный поток", ("Student Group", "Activity"): "Занятие",
            ("Student Guardian", "Relation"): "Кем приходится ребёнку",
            ("Student Attendance Tool", "Batch"): "Учебный поток",
            ("Student Attendance", "Leave"): "Отсутствие по заявлению",
            ("Student Attendance", "Absent"): "Отсутствует",
            ("Program Enrollment Tool", "Program"): "Образовательная программа",
            ("Course Scheduling Tool", "Room"): "Кабинет",
            ("Course Schedule", "Instructor"): "Преподаватель",
            ("Course Schedule", "amber"): "янтарный",
            ("Department", "Company"): "Организация",
            ("Shift Assignment", "Company"): "Организация",
            ("Employee Onboarding", "Boarding Status"): "Статус адаптации сотрудника",
            ("Academic Year", "Year Start Date"): "Дата начала учебного года",
            ("Course", "Department"): "Подразделение",
            ("Instructor", "Left"): "Выбыл",
            ("Student Sibling", "YES"): "Да",
            ("Student Sibling", "NO"): "Нет",
        }
        for (ctx, source), russian in expected.items():
            with self.subTest(ctx=ctx, source=source):
                self.assertEqual(self.ru.pgettext(ctx, source), russian)
                board_titles = {"Program", "Room", "Instructor"}
                if source == "Company":
                    self.assertEqual(self.ru.gettext(source), "Организация")
                else:
                    self.assertEqual(self.ru.gettext(source), russian if source in board_titles else source)
                for other in ("Employee", "Stock Entry Detail", "Task"):
                    self.assertEqual(self.ru.pgettext(other, source), source)

    def test_preserve_every_format_argument_including_reordering(self):
        patterns = set()
        for m in self.catalog:
            if not m.id:
                continue
            with self.subTest(source=m.id, context=m.context):
                self.assertEqual(slots(m.id), slots(m.string))
                self.assertEqual(re.findall(r"<[^>]+>", m.id), re.findall(r"<[^>]+>", m.string))
                if slots(m.id):
                    self.assertIn("python-brace-format", m.flags)
                    patterns.add(m.id)
        self.assertGreaterEqual(len(patterns), 5)
        example = self.ru.gettext("{0} - {1} is not enrolled in the Batch {2}")
        self.assertEqual(example.format("7", "А", "Б"),
                         "Обучающийся А (номер в списке: 7) не зачислен в поток Б.")

    def test_company_holiday_list_keeps_erpnext_global_translation(self):
        source = "Please set a default Holiday List for Company {0}"
        self.assertIsNone(self.catalog.get(source))
        self.assertIn(("Student Attendance", "student_attendance.py", "message", source,
                       "erpnext", "Пожалуйста, установите список праздников по умолчанию для компании {0}"),
                      self.rows)

    def test_admissions_labels_keep_hr_status_and_raw_school_options(self):
        self.assertIsNone(self.catalog.get("Applied"))
        self.assertIsNone(self.catalog.get("Application Status"))
        self.assertEqual(self.ru.pgettext("Student Applicant", "Applied"), "Подано")
        self.assertEqual(self.ru.pgettext("Student Applicant", "Application Status"), "Статус заявления")
        self.assertEqual(self.ru.pgettext("Job Applicant", "Application Status"), "Application Status")
        self.assertEqual(self.ru.gettext("Admitted"), "Зачислен")
        self.assertIn(("Student Applicant", "naming_series", "option", "EDU-APP-.YYYY.-",
                       "code", "EDU-APP-.YYYY.-"), self.rows)
        self.assertIn(("Student Applicant", "student_applicant_list.js", "message", "Applied",
                       "missing", "—"), self.rows)
        raw = {src for surface, ref, kind, src, _, _ in self.rows if
               (surface, ref, kind) == ("Student Applicant", "application_status", "option")}
        self.assertEqual(raw, {"Applied", "Approved", "Rejected", "Admitted"})

    def test_setup_keeps_nominal_codes_and_global_ledger_terms(self):
        self.assertIsNone(self.catalog.get("Left"))
        self.assertIsNone(self.catalog.get("Department"))
        self.assertEqual(self.ru.gettext("Instructor"), "Преподаватель")
        self.assertIn(("Course", "hero_image", "label", "Hero Image", "hidden", "Hero Image"), self.rows)
        self.assertIn(("Instructor", "naming_series", "option", "EDU-INS-.YYYY.-",
                       "code", "EDU-INS-.YYYY.-"), self.rows)
        self.assertIn(("Education Settings", "user_creation_skip", "label", "Skip User creation for new Student",
                       "otkrytie", "Не создавать учётную запись новому обучающемуся"), self.rows)
        rows = {text for dt, field, kind, text, _, _ in self.rows
                if (dt, field, kind) == ("Education Settings", "instructor_created_by", "option")}
        self.assertEqual(rows, {"Full Name", "Naming Series", "Employee Number"})

    def test_classroom_terms_do_not_override_hr_grades_or_business_labels(self):
        for source in ("Maximum Score", "Grade", "Score", "Result", "Threshold",
                       "Total Students", "Correct", "Wrong", "Term"):
            self.assertIsNone(self.catalog.get(source))
        # The component explorer asks for the technical caption without a context.
        # Education's fee tables must still choose their original accounting caption.
        self.assertEqual(self.ru.gettext("Components"), "Компоненты")
        self.assertEqual(self.ru.pgettext("BOM", "Components"), "Компоненты")
        for context in ("Fee Schedule", "Fee Structure", "Fees"):
            self.assertEqual(self.ru.pgettext(context, "Components"), "Позиции начисления")
        for context, text, translate in (
            ("Assessment Result", "Grade", "Оценка"),
            ("Assessment Result Detail", "Score", "Балл"),
            ("Grading Scale Interval", "Threshold", "Нижний порог, %"),
            ("Assessment Plan", "Assessment Criteria", "Критерии оценивания"),
            ("Fee Category Default", "Company", "Организация"),
            ("Fee Schedule", "Invoice Created", "Счёт создан"),
            ("Quiz Result", "Correct", "Верно"),
        ):
            with self.subTest(context=context, text=text):
                self.assertEqual(self.ru.pgettext(context, text), translate)
                self.assertEqual(self.ru.pgettext("Payroll Entry", text), text)
        self.assertEqual(self.ru.gettext("Assessment Criteria"), "Критерий оценивания")
        self.assertIn(("Assessment Result", "assessment_result.js", "literal", "Maximum Score",
                       "unwrapped", "Maximum Score"), self.rows)

    def test_fee_school_leave_and_quiz_raw_codes_are_not_renamed(self):
        def options(doctype, field):
            return {src for dt, ref, kind, src, _, _ in self.rows
                    if (dt, ref, kind) == (doctype, field, "option")}
        self.assertEqual(options("Fee Schedule", "status"),
                         {"Draft", "Cancelled", "Invoice Pending", "Order Pending", "In Process",
                          "Invoice Created", "Order Created", "Failed"})
        self.assertEqual(options("Quiz", "grading_basis"), {"Latest Highest Score", "Latest Attempt"})
        self.assertEqual(options("Question", "question_type"),
                         {"Single Correct Answer", "Multiple Correct Answer"})
        self.assertEqual(options("Student Leave Application", "attendance_based_on"),
                         {"Student Group", "Course Schedule"})
        for doctype, code in (("Fee Schedule", "EDU-FSH-.YYYY.-"), ("Fee Structure", "EDU-FST-.YYYY.-"),
                              ("Fees", "EDU-FEE-.YYYY.-")):
            self.assertIn((doctype, "naming_series", "option", code, "code", code), self.rows)
            self.assertIsNone(self.catalog.get(code))

    def test_source_lookup_trims_python_but_not_docfield_description_keys(self):
        py_key = "Accounting Defaults are not set in row {0} for component {1}"
        self.assertIsNotNone(self.catalog.get(py_key))
        self.assertIsNone(self.catalog.get(py_key + " "))
        self.assertIn(("Fee Structure", "fee_structure.py", "message", py_key + " ",
                       "otkrytie", "В строке {0} не заданы параметры учёта для позиции {1}."), self.rows)
        js_key = "Leave unchecked if you don't want to consider batch while making course based groups. "
        self.assertIsNotNone(self.catalog.get(js_key, context="Student Group Creation Tool"))
        self.assertIsNone(self.catalog.get(js_key.rstrip(), context="Student Group Creation Tool"))

    def test_workspace_markup_and_public_form_translation_keep_boundaries(self):
        self.assertEqual(self.ru.gettext("{} Unpaid").format(3), "Не оплачено: 3")
        heading = '<span class="h4"><b>Your Shortcuts</b></span>'
        self.assertEqual(self.ru.gettext(heading), '<span class="h4"><b>Быстрый доступ</b></span>')
        for field, raw, translated in (
            ("program", "Program", "Образовательная программа"),
            ("application_date", "Application Date", "Дата подачи заявления"),
            ("student_email_id", "Student Email ID", "Электронная почта обучающегося"),
        ):
            self.assertIn(("Student Applicant Web Form", field, "label", raw, "otkrytie", translated),
                          self.rows)
        for key in ("EDU-APP-.YYYY.-", "Razorpay"):
            self.assertIsNone(self.catalog.get(key))
        self.assertEqual(self.ru.gettext("Nationality"), "Национальность")
        for form in ("Student", "Student Applicant", "Student Applicant Web Form"):
            self.assertIn((form, "nationality", "label", "Nationality", "otkrytie", "Национальность"),
                          self.rows)
        self.assertIn(("Student Applicant Web Form", "company", "label", "Company", "otkrytie", "Организация"),
                      self.rows)
        self.assertIsNotNone(self.catalog.get("Guardian Of ", context="Guardian"))
        self.assertIsNone(self.catalog.get("Guardian Of", context="Guardian"))
        self.assertIsNotNone(self.catalog.get("Payment ID ", context="Payment Record"))

    def test_workspace_disambiguates_list_and_tool_destinations(self):
        workspace = {(ref, ru) for section, ref, kind, key, _, ru in self.rows
                     if section == "Education Workspace" and kind == "links" and key == "Program Enrollment"}
        self.assertEqual(workspace, {("Program Enrollment", "Зачисление на программу"),
                                     ("Program Enrollment Tool", "Зачисление на программу")})

    def test_operation_keys_remain_distinct_from_internal_identifiers(self):
        self.assertIn(("Education Sidebar", "Program Enrollment Tool", "sidebar",
                       "Program Enrollment Tool", "otkrytie", "Массовое зачисление"), self.rows)
        self.assertIn(("Student Attendance", "naming_series", "option", "EDU-ATT-.YYYY.-",
                       "code", "EDU-ATT-.YYYY.-"), self.rows)
        self.assertIn(("Student Attendance Tool", "students_html", "label", "Students HTML",
                       "internal", "Students HTML"), self.rows)
        self.assertIn(("Student Attendance Tool", "student_attendance_tool.js", "literal", "Fetching...",
                       "unwrapped", "Fetching..."), self.rows)
        for option, translated in (("teal", "зелёно-бирюзовый"), ("violet", "сине-фиолетовый"),
                                   ("amber", "янтарный")):
            for form in ("Course Schedule", "Course Scheduling Tool"):
                self.assertIn((form, "class_schedule_color", "option", option, "otkrytie", translated),
                              self.rows)
        self.assertIn(("Course Schedule", "naming_series", "option", "EDU-CSH-.YYYY.-",
                       "code", "EDU-CSH-.YYYY.-"), self.rows)
        for key in ("students_html", "EDU-ATT-.YYYY.-", "EDU-CSH-.YYYY.-", "Days HTML",
                    "Fetching...", "/desk/program-enrollment-tool"):
            self.assertIsNone(self.catalog.get(key))

if __name__ == "__main__":
    unittest.main()

import csv
import gettext
import io
import re
from string import Formatter
import unittest

from babel.messages import mofile, pofile

from scripts.education_locale_inventory import COLUMNS, DOCTYPES, ROOT, SNAPSHOT, format_tsv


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

    def test_inventory_round_trip_and_source_coverage(self):
        self.assertEqual(format_tsv(sorted(set(self.rows))), SNAPSHOT.read_text())
        self.assertTrue(set(DOCTYPES) <= {row[0] for row in self.rows})
        self.assertIn(("Student", "naming_series", "option", "EDU-STU-.YYYY.-",
                       "code", "EDU-STU-.YYYY.-"), self.rows)
        represented = set()
        for surface, ref, kind, src, origin, ru in self.rows:
            self.assertIn(origin, {"frappe", "erpnext", "education", "hrms", "otkrytie", "code", "internal", "unwrapped", "inactive", "missing"})
            if origin == "missing":
                self.assertEqual(ru, "—")
            if origin in {"code", "internal", "unwrapped", "inactive"}:
                self.assertEqual(ru, src)
            if origin != "otkrytie":
                continue
            ctx = surface if kind in {"label", "option"} else None
            message = self.catalog.get(src, context=ctx) if ctx else None
            if not message:
                message = self.catalog.get(src)
            with self.subTest(surface=surface, reference=ref, source=src):
                self.assertIsNotNone(message)
                self.assertEqual(message.string, ru)
                represented.add((message.context, message.id))
        self.assertFalse(ADMIN_CONTEXT_KEYS & represented)
        self.assertEqual({(m.context, m.id) for m in self.catalog if m.id}, represented | ADMIN_CONTEXT_KEYS)
        for ctx, source in ADMIN_CONTEXT_KEYS:
            self.assertIsNotNone(self.catalog.get(source, context=ctx))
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
        }
        for (ctx, source), russian in expected.items():
            with self.subTest(ctx=ctx, source=source):
                self.assertEqual(self.ru.pgettext(ctx, source), russian)
                self.assertEqual(self.ru.gettext(source), source)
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

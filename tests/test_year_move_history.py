"""Approved year move evidence covers prior records without copying their values into the CSV."""
from copy import deepcopy
from datetime import date
import importlib
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch


class YearHistory(unittest.TestCase):
    def setUp(self):
        fixture = ModuleType("history_fixture")
        fixture.__path__ = [str(Path(__file__).resolve().parents[1] / "otkrytie/school_foundation")]
        self.f = ModuleType("frappe")
        self.registry = Mock(return_value="admin_only")
        self.enrolled = Mock(return_value=[{"student": "S1"}])
        modules = patch.dict(sys.modules, {
            "history_fixture": fixture, "frappe": self.f, "frappe.utils": SimpleNamespace(cint=int),
            "history_fixture.education": SimpleNamespace(DEPT="custom_otkrytie_department",
                                                        ENROLL="Program Enrollment", _baseline=Mock()),
            "history_fixture.education_restricted": SimpleNamespace(ORDER="Orders", _state=self.registry),
            "education.education.doctype.student_group.student_group":
                SimpleNamespace(get_program_enrollment=self.enrolled),
        })
        modules.start()
        self.addCleanup(modules.stop)
        self.h = importlib.import_module("history_fixture.year_move_history")
        self.move = importlib.import_module("history_fixture.year_move")
        self.review = importlib.import_module("history_fixture.year_move_review")
        self.f.db = SimpleNamespace(get_single_value=lambda *a, **k: 0, get_value=lambda *a, **k: "Import")
        self.f.defaults = SimpleNamespace(get_defaults=lambda: {"validate_batch": 0})
        self.f.ValidationError = ValueError
        self.f.get_meta = lambda dt: SimpleNamespace(has_field=lambda field: True)
        self.f.get_all = Mock(side_effect=self.rows)
        self.years = {"Y1": (date(2026, 9, 1), date(2027, 8, 31)),
                      "Y2": (date(2027, 9, 1), date(2028, 8, 31))}
        self.h._year = self.years.get
        self.data = {
            "Student Group": [dict(name="Old", program="P1", batch="B1", academic_year="Y1", group_based_on="Batch")],
            "Student Group Student": [dict(name=f"Row{i}", parent="Old", student=f"S{i}", idx=i,
                                           active=1, group_roll_number=i) for i in [1, 2]],
            "Student": [dict(name=s, joining_date="2026-09-01", date_of_leaving=None, enabled=1)
                        for s in ("S1", "S2")],
            "Program": [dict(name="P1", department="Preschool"), dict(name="P2", department="School")],
            "Program Enrollment": [
                dict(name=f"E{i}", student="S1", academic_year="Y2", academic_term=f"T{i}", program="P2",
                     student_batch_name="B2", enrollment_date="2027-09-01", docstatus=1,
                     custom_otkrytie_department="School") for i in [1, 2]],
            "Orders": [dict(name=f"O{i}", program_enrollment=f"E{i}", order_number="Private 001",
                            order_date="2027-08-31") for i in [1, 2]],
        }
        self.move._snapshot = lambda *a: (["Old"], [], self.data["Student Group Student"], [], 0,
                                          set(), self.years["Y2"])
        self.args = dict(source_year="Y1", target_year="Y2",
                         targets=[dict(name="New", program="P2", batch="B2")],
                         routes=[dict(source="Old", target="New")],
                         exceptions=[dict(student="S2", target=None, reason="Graduate")])
        self.f.get_doc = lambda *a: SimpleNamespace(name="Import", reference_doctype="Student Group",
            import_type="Insert New Records", google_sheets_url=None, status="Success")
        self.review._check_log = Mock()
        self.review._check_groups = Mock()

    def rows(self, dt, filters, fields, **kwargs):
        rows = self.data[dt]
        for key, value in filters.items():
            if key in ("parenttype", "parentfield"):
                continue
            values = value[1] if isinstance(value, list) else [value]
            rows = [r for r in rows if r[key] in values]
        return [{k: row.get(k) for k in fields} for row in rows]

    def plan(self, required=True, emit=True):
        return self.move.plan_year_move(**self.args, require_orders=required, include_csv=emit)

    def verify(self, plan):
        self.review.read_private_csv = lambda *a, **k: plan["csv"]
        return self.review.verify_year_move("Import", plan["csv_sha256"], history=plan["history"])

    def test_strict_check_uses_all_terms_but_only_matching_submitted_enrollments(self):
        for i, changes in enumerate([{"docstatus": 0}, {"docstatus": 2}, {"program": "Other"},
                                     {"student_batch_name": "Other"}, {"academic_year": "Y1"},
                                     {"student": "S2"}]):
            self.data["Program Enrollment"].append(dict(self.data["Program Enrollment"][0],
                                                        name=f"Skip{i}", **changes))
        plan = self.plan()
        self.assertEqual(plan, self.plan())
        self.assertTrue(plan["require_enrollments"] and plan["history"]["require_orders"])
        self.assertNotIn("Private 001", json.dumps(plan))
        self.assertNotIn("2027-08-31", json.dumps(plan))
        self.assertNotIn("S2", plan["csv"])
        self.assertTrue(self.verify(plan)["history_verified"])
        self.data["Orders"].pop()
        for emit in (True, False):
            result = self.plan(emit=emit)
            self.assertEqual(result["status"], "blocked")
            self.assertEqual(result["issues"], [dict(code="missing_enrollment_order",
                                                     target="New", student="S1", enrollment="E2")])
            self.assertFalse({"csv", "csv_sha256", "history"} & result.keys())
        self.assertEqual(self.verify(plan)["status"], "blocked")

    def test_each_history_change_is_detected_and_reversible(self):
        plan = self.plan()
        for dt, i, field, value, section in [
            ("Student Group", 0, "batch", "XYZ", "source_groups"),
            ("Student Group Student", 1, "name", "replacement", "source_members"),
            ("Student Group Student", 0, "group_roll_number", 3, "source_members"),
            ("Student", 1, "date_of_leaving", "2027-08-31", "student_dates"),
            ("Student", 0, "joining_date", "2026-09-02", "student_dates"),
            ("Program", 1, "department", "Other", "programs"),
            ("Program Enrollment", 1, "custom_otkrytie_department", "Other", "enrollments"),
            ("Program Enrollment", 0, "enrollment_date", "2027-09-02", "enrollments"),
            ("Orders", 0, "order_number", "Private 002", "orders"),
            ("Orders", 0, "order_date", "2027-09-01", "orders"),
        ]:
            with self.subTest(section=section, field=field):
                with patch.dict(self.data[dt][i], {field: value}):
                    result = self.verify(plan)
                    self.assertFalse(result["history_verified"])
                    self.assertEqual(result["issues"], [dict(code="history_changed", section=section)])
                self.assertTrue(self.verify(plan)["history_verified"])
        self.years["Y1"] = (date(2026, 8, 1), date(2027, 8, 31))
        self.assertEqual(self.verify(plan)["issues"], [dict(code="history_changed", section="years")])

    def test_no_register_access_without_explicit_opt_in_and_replacement_detected(self):
        plan = self.plan(required=False)
        self.assertTrue(self.verify(plan)["history_verified"])
        self.data["Program Enrollment"][0]["name"] = "Replacement"
        self.assertEqual(self.verify(plan)["issues"], [dict(code="history_changed", section="enrollments")])
        self.registry.assert_not_called()
        self.assertNotIn("Orders", [call.args[0] for call in self.f.get_all.call_args_list])

    def test_registry_unavailable_or_customized_never_silently_skips_orders(self):
        self.registry.return_value = "available"
        self.assertEqual(self.plan()["issues"], [{"code": "order_register_required"}])
        self.registry.side_effect = ValueError
        self.assertEqual(self.plan()["issues"], [{"code": "order_register_conflict"}])
        self.assertNotIn("Orders", [call.args[0] for call in self.f.get_all.call_args_list])

    def test_invalid_missing_or_duplicate_order(self):
        for changes in ({"order_number": "  "}, {"order_date": None}, {"order_date": "2027-02-29"}):
            with patch.dict(self.data["Orders"][0], changes):
                self.assertEqual(self.plan()["issues"][0]["code"], "missing_enrollment_order")
        self.data["Orders"].append(self.data["Orders"][0])
        self.assertEqual(self.plan()["issues"], [{"code": "ambiguous_enrollment_order"}])

    def test_history_does_not_allow_mixing_plans_or_losing_strict_checks(self):
        plan = self.plan()
        for value in (False, [], {}, dict(plan["history"], checks={}),
                      dict(plan["history"], require_orders=1), dict(plan["history"], require_enrollments=False)):
            self.assertEqual(self.verify(dict(plan, history=value))["issues"], [dict(code="invalid_history")])
        mixed = deepcopy(plan)
        mixed["history"]["csv_sha256"] = "a" * 64
        self.assertEqual(self.verify(mixed)["issues"], [dict(code="history_csv_mismatch")])
        mixed = deepcopy(plan)
        mixed["history"]["require_orders"] = False
        self.assertEqual(self.verify(mixed)["status"], "blocked")
        self.enrolled.return_value = []
        self.assertEqual(self.verify(plan)["issues"][0]["code"], "missing_enrollment")

    def test_truncated_or_missing_source_not_accepted(self):
        plan = self.plan()
        with patch.object(self.h, "MAX_ENROLLMENTS", 1):
            self.assertEqual(self.plan()["issues"], [{"code": "history_limit"}])
            self.assertEqual(self.verify(plan)["issues"], [{"code": "history_limit"}])
        self.data["Student"].pop()
        self.assertEqual(self.verify(plan)["issues"], [{"code": "history_student_missing"}])

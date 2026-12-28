"""Model tests of Otkrytie preview and native CSV, not upstream authorization."""
from collections import Counter
from copy import deepcopy
from datetime import date
import csv
import importlib.util
import io
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

PATH = Path(__file__).resolve().parents[1] / "otkrytie/school_foundation/year_move.py"


def load():
    fake = ModuleType("frappe")
    def unescape(value):
        return value[1:] if value.startswith(("'=", "'+", "'-", "'@")) else value

    spec = importlib.util.spec_from_file_location("fake_year.year_move", PATH)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"frappe": fake,
                                 "frappe.utils": SimpleNamespace(cint=lambda x: int(x or 0)),
                                 "frappe.utils.csvutils": SimpleNamespace(unescape_formula_injection=unescape),
                                 "fake_year.education": SimpleNamespace(_baseline=Mock())}):
        spec.loader.exec_module(module)
    return module, fake


def row(group, student, idx, active=1):
    return {"name": f"{group}-{idx}", "parent": group, "student": student, "idx": idx, "active": active}


class YearMove(unittest.TestCase):
    def setUp(self):
        self.m, self.fr = load()
        self.targets = [
            {"name": "5А 2027/28", "program": "Пятая", "batch": "А"},
            {"name": "4А 2027/28", "program": "Четвёртая", "batch": "А"},
        ]
        self.routes = [{"source": "4А 2026/27", "target": "5А 2027/28"},
                       {"source": "4Б 2026/27", "target": None, "reason": "выпуск"}]
        self.overrides = [{"student": "002", "target": "4А 2027/28", "reason": "повтор класса"},
                          {"student": "004", "target": None, "reason": "выбыл"}]
        self.new = [{"student": "005", "target": "5А 2027/28"}]
        self.old = [row("4А 2026/27", "001", 1), row("4А 2026/27", "002", 2),
                    row("4А 2026/27", "004", 3), row("4Б 2026/27", "003", 1)]
        self.students = {s: {"enabled": s != "004", "joining_date": "2020-09-01", "date_of_leaving": None}
                         for s in ("001", "002", "003", "004", "005")}
        self.bounds = (date(2027, 9, 1), date(2028, 8, 31))
        self.snap = (["4А 2026/27", "4Б 2026/27"], [], self.old, [], 1, set(), self.bounds)

    def plan(self, include_csv=True):
        dst, routes, overrides, newcomers, issues = self.m._parse(
            "2026/27", "2027/28", self.targets, self.routes, self.overrides, self.new, include_csv)
        if issues:
            return {"status": "blocked", "issues": issues}
        return self.m._plan("2026/27", "2027/28", dst, routes, overrides, newcomers,
                            self.snap, self.students, issues, include_csv)

    def blocked(self, code):
        report = self.plan()
        self.assertEqual(report["status"], "blocked")
        self.assertNotIn("csv", report)
        self.assertIn(code, [i["code"] for i in report["issues"]])

    def test_preview_and_csv_are_deterministic_with_exact_native_layout(self):
        before = deepcopy(self.snap)
        summary = self.plan(False)
        self.assertEqual(summary["status"], "ready")
        self.assertNotIn("csv", summary)
        result = self.plan()
        self.assertEqual(self.plan(), result)
        self.assertEqual(before, self.snap)
        self.assertEqual([x["members"] for x in result["targets"]], [2, 1])
        self.assertEqual([(x["student"], x["reason"]) for x in result["excluded"]],
                         [("004", "выбыл"), ("003", "выпуск")])
        self.assertEqual(list(csv.reader(io.StringIO(result["csv"]))), [
            list(self.m.HEADERS),
            ["", "5А 2027/28", "2027/28", "Batch", "Пятая", "А", "001", "1"],
            ["", "", "", "", "", "", "005", "1"],
            ["", "4А 2027/28", "2027/28", "Batch", "Четвёртая", "А", "002", "1"],
        ])

    def test_missing_and_unknown_source_mapping_rejected(self):
        self.routes.pop()
        self.blocked("missing_source_route")
        self.routes.append({"source": "чужая", "target": "5А 2027/28"})
        self.blocked("unknown_source_group")

    def test_only_exported_ids_must_survive_native_csv_unescaping(self):
        for prefix in ("'=", "'+", "'-", "'@"):
            with self.subTest(prefix=prefix):
                self.targets[0]["program"] = prefix + "Пятая"
                self.blocked("csv_id_changed")
                self.assertEqual(self.plan(False)["status"], "blocked")
        self.targets[0]["program"] = "'Пятая"
        self.old[0]["student"] = "'+001"
        self.students["'+001"] = self.students.pop("001")
        self.blocked("csv_id_changed")
        self.overrides.append({"student": "'+001", "target": None, "reason": "выбыл"})
        self.assertIn("'Пятая", self.plan()["csv"])

    def imported(self):
        self.params = dict(source_year="2026/27", target_year="2027/28", targets=self.targets,
                           routes=self.routes, exceptions=self.overrides, new_students=self.new)
        self.digest = self.plan()["csv_sha256"]
        self.groups = [dict(t, student_group_name=t["name"], academic_year="2027/28",
                            group_based_on="Batch", disabled=0) for t in self.targets]
        self.imported_rows = [row("5А 2027/28", "001", 1), row("5А 2027/28", "005", 2),
                              row("4А 2027/28", "002", 1)]
        self.m._year = lambda year: (date(2026, 9, 1), date(2027, 8, 31)) if year == "2026/27" else self.bounds
        self.m._schema = lambda: True
        self.m._name_collisions = Mock()
        self.fr.db = SimpleNamespace(get_single_value=Mock(return_value=0), get_value=Mock(side_effect=lambda dt, n, f: n))
        self.fr.defaults = SimpleNamespace(get_defaults=lambda: {})
        self.m._exact = lambda dt, ids: ids

        def get_all(dt, filters, **kw):
            if dt == "Student":
                return [dict(v, name=k) for k, v in self.students.items()]
            if dt == self.m.GROUP:
                if filters["academic_year"] == "2027/28":
                    return self.groups
                return [dict(name=n, group_based_on="Batch", disabled=0) for n in self.snap[0]]
            self.assertEqual(dt, self.m.CHILD)
            return [r for r in self.old + self.imported_rows if r["parent"] in filters["parent"][1]]
        self.fr.get_all = get_all

    def verify(self):
        result = self.m.verify_year_move(**self.params, csv_sha256=self.digest)
        self.assertNotIn("csv", result)
        return result

    def test_verified_roster_does_not_authorize_replay(self):
        self.imported()
        self.imported_rows.reverse()
        verified = self.verify()
        self.assertEqual(verified["status"], "matched")
        self.assertEqual(verified, self.verify())
        self.assertEqual([r["actual"] for r in verified["targets"]], [2, 1])
        self.fr.db.get_value.assert_not_called()
        replay = self.m.plan_year_move(**self.params, include_csv=True)
        self.assertNotIn("csv", replay)
        self.assertIn("target_exists", {i["code"] for i in replay["issues"]})
        self.assertIn("already_in_target_year", {i["code"] for i in replay["issues"]})

    def test_verification_requires_original_plan_and_admin(self):
        self.imported()
        self.params["targets"][0]["program"] = "Другая"
        self.assertEqual(self.verify()["issues"], [{"code": "plan_changed"}])
        for digest in (None, 1, "a" * 63, "g" * 64):
            self.digest = digest
            self.assertEqual(self.verify()["issues"], [{"code": "invalid_csv_sha256"}])
        self.m._baseline.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            self.verify()

    def test_partial_import_and_modified_group(self):
        self.imported()
        self.groups.pop()
        self.groups[0].update(program="Другая", disabled=1)
        result = self.verify()
        self.assertEqual(result["status"], "mismatch")
        self.assertEqual(result["issues"], [
            {"code": "target_fields_changed", "target": "5А 2027/28", "fields": ["program", "disabled"]},
            {"code": "missing_target_group", "target": "4А 2027/28"}])

    def test_same_size_swapped_and_inactive_members(self):
        self.imported()
        self.imported_rows[0].update(student="002", active=0)
        self.imported_rows[2]["student"] = "001"
        result = self.verify()
        self.assertEqual(result["status"], "mismatch")
        self.assertEqual(Counter(i["code"] for i in result["issues"]),
                         {"missing_target_student": 2, "unexpected_target_student": 2, "inactive_target_student": 1})

    def test_duplicate_inside_and_outside_planned_groups(self):
        self.imported()
        self.groups.append(dict(self.groups[0], name="5В"))
        self.imported_rows.extend([row("5В", "001", 1), row("5В", "003", 2), row("5А 2027/28", "005", 3)])
        result = self.verify()
        self.assertEqual(result["issues"], [
            {"code": "other_target_group", "target": "5А 2027/28", "student": "001", "group": "5В"},
            {"code": "duplicate_target_student", "target": "5А 2027/28", "student": "005", "count": 2}])

    def test_duplicate_source_student_and_ambiguous_order_rejected(self):
        self.old.append(row("4Б 2026/27", "001", 2))
        self.blocked("duplicate_source_student")
        self.old[-1]["idx"] = 1
        self.blocked("ambiguous_source_order")

    def test_inactive_requires_decision_and_disabled_cannot_move(self):
        self.old[0]["active"] = 0
        self.blocked("inactive_source_requires_decision")
        self.overrides.append({"student": "001", "target": "5А 2027/28", "reason": "вернулся"})
        self.assertEqual(self.plan()["status"], "ready")
        self.students["001"]["enabled"] = False
        self.blocked("disabled_student")

    def test_mismatched_source_group_must_not_silently_drop_a_student(self):
        self.old[0]["parent"] = "4а 2026/27"
        self.blocked("invalid_source_membership")

    def test_target_membership_requires_canonical_student_and_group(self):
        self.old[0]["student"] = "EDU-001"
        self.students["EDU-001"] = self.students.pop("001")
        self.fr.get_all = Mock(return_value=["EDU-001"])
        for group, sid in (("5В", "edu-001"), ("5В", ""), ("5в", "EDU-001")):
            with self.subTest(group=group, sid=sid):
                self.snap = self.snap[:1] + (["5В"], self.old, [row(group, sid, 1)], 1, set(), self.bounds)
                self.blocked("invalid_target_membership")
        self.fr.get_all.assert_called_once_with("Student", filters={"name":["in",["edu-001"]]}, pluck="name")

    def test_unrelated_target_memberships_need_one_bulk_lookup(self):
        self.fr.get_all = Mock(return_value=["008", "009"])
        self.snap = self.snap[:1] + (["5В"], self.old, [row("5В","008",1), row("5В","009",2)], 1, set(), self.bounds)
        self.assertEqual(self.plan()["status"], "ready")
        self.fr.get_all.assert_called_once_with("Student", filters={"name":["in",["008","009"]]}, pluck="name")

    def test_existing_new_year_roster_blocks_duplicate(self):
        self.snap = self.snap[:1] + (["5В"], self.old, [row("5В", "001", 1)], 1, set(), self.bounds)
        self.blocked("already_in_target_year")

    def test_already_old_new_student_and_unused_exception(self):
        self.new.append({"student": "003", "target": "5А 2027/28"})
        self.blocked("new_student_already_in_source")
        self.overrides.append({"student": "999", "target": None, "reason": "выход"})
        self.blocked("exception_not_in_planned_source")

    def test_ignored_group_explicitly_not_transferred(self):
        self.routes[1]["ignore"] = True
        report = self.plan()
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["routes"][1]["ignored_members"], 1)
        self.assertNotIn("003", report["csv"])

    def test_unknown_student_and_empty_target_blocked(self):
        del self.students["001"]
        self.blocked("unknown_student")
        self.overrides.pop(0)
        self.blocked("empty_target")

    def test_typos_wrong_target_new_group_and_formula_names_blocked(self):
        self.routes[0]["other"] = "oops"
        self.blocked("invalid_item")
        del self.routes[0]["other"]
        self.routes[0]["target"] = "неизвестная"
        self.blocked("unknown_target")
        self.targets[0]["name"] = "=unsafe"
        self.blocked("invalid_target")
        self.targets[0]["name"] = "New Student Group Foo"
        self.blocked("invalid_target_name")

    def test_duplicate_targets_or_route_or_exception_rejected(self):
        self.targets.append(dict(self.targets[0]))
        self.blocked("duplicate_target_name")
        self.targets.pop()
        self.routes.append(dict(self.routes[0]))
        self.blocked("duplicate_decision")
        self.routes.pop()
        self.overrides.append(dict(self.overrides[0]))
        self.blocked("duplicate_decision")

    def test_disabled_source_needs_explicit_archival_decision(self):
        self.snap = self.snap[:5] + ({"4А 2026/27"}, self.bounds)
        self.blocked("disabled_source_requires_decision")
        self.routes[0]["include_disabled"] = True
        self.blocked("invalid_decision")
        self.routes[0]["reason"] = "архив прошлого года"
        self.assertEqual(self.plan()["status"], "ready")

    def test_contradictory_student_dates_and_missing_date_report(self):
        self.students["005"]["joining_date"] = "2029-09-01"
        self.blocked("student_dates_outside_target_year")
        self.students["005"]["joining_date"] = None
        self.students["005"]["date_of_leaving"] = "2027-08-31"
        self.blocked("student_dates_outside_target_year")
        self.students["005"]["date_of_leaving"] = None
        self.assertEqual(self.plan()["warnings"], [{"code": "joining_date_missing", "student": "005"}])

    def test_batch_validation_and_year_dates_fail_before_membership_reads(self):
        self.m._year = Mock(side_effect=[(1, 2), (3, 4)])
        self.fr.db = SimpleNamespace(get_single_value=Mock(return_value=0))
        self.fr.defaults = SimpleNamespace(get_defaults=Mock(return_value={"validate_batch": 1}))
        self.m._groups = Mock()
        issues = []
        self.assertIsNone(self.m._snapshot("a", "b", {}, issues))
        self.assertEqual(issues, [{"code": "batch_validation_enabled"}])
        self.m._groups.assert_not_called()
        self.m._year = Mock(side_effect=[(1, 3), (3, 4)])
        issues = []
        self.assertIsNone(self.m._snapshot("a", "b", {}, issues))
        self.assertEqual(issues, [{"code": "years_missing_or_overlap"}])

    def test_schema_blocks_omitted_metadata_and_effective_defaults(self):
        class Field(dict):
            __getattr__ = dict.get

        class Meta:
            allow_import = 1
            autoname = "field:student_group_name"
            def __init__(self, fields):
                self.fields = [Field(fieldname=f, fieldtype=t, options=o, reqd=0)
                               for f, t, o in fields]
            def get_field(self, name):
                return next((x for x in self.fields if x.fieldname == name), None)

        group = Meta([("student_group_name", "Data", None), ("academic_year", "Link", "Academic Year"),
                      ("group_based_on", "Select", "Batch\nCourse"), ("program", "Link", "Program"),
                      ("batch", "Link", "Student Batch Name"), ("students", "Table", self.m.CHILD),
                      ("academic_term", "Link", "Academic Term"), ("disabled", "Check", None),
                      ("max_strength", "Int", None)])
        child = Meta([("student", "Link", "Student"), ("active", "Check", None)])
        self.fr.get_meta = lambda dt, **kw: group if dt == self.m.GROUP else child
        self.fr.new_doc = Mock(return_value={"disabled": 0})
        self.assertTrue(self.m._schema())
        self.fr.new_doc.return_value["academic_term"] = "Old term"
        self.assertFalse(self.m._schema())
        self.fr.new_doc.return_value.pop("academic_term")
        group.get_field("max_strength")["default"] = "20"
        self.assertFalse(self.m._schema())
        group.get_field("max_strength")["default"] = "0"
        group.fields.append(Field(fieldname="custom_required", fieldtype="Data", reqd=1))
        self.assertFalse(self.m._schema())

    def test_mariadb_collation_collision_is_bound_and_actionable(self):
        self.fr.db = SimpleNamespace(db_type="mariadb",
                                     sql=Mock(side_effect=[[("utf8mb4_unicode_ci",)], [(b"x", b"x")]]))
        issues = []
        self.m._name_collisions(["Класс ё", "Класс е"], issues)
        self.assertEqual(issues, [{"code": "duplicate_target_name", "target": "Класс е", "other_target": "Класс ё"}])
        self.assertEqual(self.fr.db.sql.call_args.args[1], ("Класс ё", "Класс е"))
        self.assertNotIn("Класс", self.fr.db.sql.call_args.args[0])

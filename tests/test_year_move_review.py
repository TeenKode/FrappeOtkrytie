"""Read-only reconciliation against synthetic Frappe rows and an actual private file."""

from hashlib import sha256
import importlib
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch


class YearMoveReview(unittest.TestCase):
    def setUp(self):
        self.fr = ModuleType("frappe")
        self.guard = Mock()
        package = ModuleType("review_fixture")
        package.__path__ = [str(Path(__file__).resolve().parents[1] / "otkrytie/school_foundation")]
        with patch.dict(sys.modules, {
            "frappe": self.fr, "frappe.utils": SimpleNamespace(cint=int),
            "review_fixture": package,
            "review_fixture.education": SimpleNamespace(_baseline=self.guard),
        }):
            self.review = importlib.import_module("review_fixture.year_move_review")

        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "move.csv"
        self.fr.get_site_path = lambda *parts: tmp.name
        self.content = (",".join(self.review.HEADERS) + "\r\n"
                        ',"5, А",2027/28,Batch,Пятая,А,001,1\r\n'
                        ",,,,,,003,1\r\n"
                        ",4Б,2027/28,Batch,Четвёртая,Б,002,1\r\n")
        self.path.write_bytes(self.content.encode("utf-8-sig"))
        self.digest = sha256(self.content.encode()).hexdigest()
        self.doc = SimpleNamespace(name="TEST-001", reference_doctype="Student Group", status="Success",
                                   import_type="Insert New Records", import_file="/private/files/move.csv",
                                   google_sheets_url=None, payload_count=2)
        self.file = SimpleNamespace(file_url=self.doc.import_file, file_name=self.path.name,
                                    is_private=1, is_folder=0, attached_to_doctype="Data Import",
                                    attached_to_name=self.doc.name, attached_to_field="import_file")
        self.logs = [
            dict(docname="4Б", success=1, row_indexes="[4]", import_action=None),
            dict(docname="5, А", success=1, row_indexes="[2, 3]", import_action=""),
        ]
        self.groups = [dict(name=name, student_group_name=name, academic_year="2027/28",
                            group_based_on="Batch", program=program, batch=batch, disabled=0)
                       for name, program, batch in (("5, А", "Пятая", "А"), ("4Б", "Четвёртая", "Б"))]
        self.members = [dict(parent=group, student=sid, active=1, idx=i, group_roll_number=i)
                        for group, sid, i in (("5, А", "001", 1), ("5, А", "003", 2), ("4Б", "002", 1))]
        self.tables = {"File": [self.file], "Data Import Log": self.logs,
                       "Student Group": self.groups, "Student Group Student": self.members}
        self.fr.db = SimpleNamespace(get_value=Mock(return_value=self.doc.name), get_single_value=Mock(return_value=0))
        self.fr.defaults = SimpleNamespace(get_defaults=Mock(return_value={"validate_batch": 0}))
        self.fr.get_doc = Mock(return_value=self.doc)
        self.fr.get_all = Mock(side_effect=lambda dt, **kw: self.tables[dt])

    def verify(self):
        return self.review.verify_year_move(self.doc.name, self.digest)

    def blocked(self, code):
        result = self.verify()
        self.assertEqual(result["status"], "blocked")
        self.assertIn(code, [issue["code"] for issue in result["issues"]])
        self.assertNotIn("csv", result)
        return result

    def test_exact_csv_with_or_without_bom_and_reordered_logs(self):
        result = self.verify()
        self.assertEqual(result, {"status": "verified", "target_year": "2027/28",
                                  "groups": 2, "members": 3, "issues": [], "require_enrollments": False})
        self.path.write_bytes(self.content.encode())
        self.assertEqual(self.verify(), result)
        self.assertEqual(self.guard.call_count, 2)
        self.assertEqual(self.fr.get_all.call_args.kwargs["filters"],
                         {"parent": ["in", ["5, А", "4Б"]], "parenttype": "Student Group",
                          "parentfield": "students"})

    def test_recheck_enrollments_after_import_even_if_setting_changed(self):
        query = Mock(return_value=[{"student": "001"}, {"student": "002"}])
        with patch.dict(sys.modules, {"education.education.doctype.student_group.student_group":
                                      SimpleNamespace(get_program_enrollment=query)}):
            self.fr.db.get_single_value.return_value = 1
            missing = self.blocked("missing_enrollment")
            self.assertTrue(missing["require_enrollments"])
            self.assertEqual(missing["issues"], [dict(code="missing_enrollment", student="003",
                                                       target="5, А", program="Пятая", batch="А")])
            self.fr.db.get_single_value.return_value = 0
            self.assertEqual(self.review.verify_year_move(self.doc.name, self.digest, True), missing)
            query.return_value.append({"student": "003"})
            self.assertEqual(self.review.verify_year_move(self.doc.name, self.digest, True)["status"], "verified")
            query.reset_mock()
            self.assertEqual(self.review.verify_year_move(self.doc.name, self.digest, "false")["issues"],
                             [{"code": "invalid_enrollment_option"}])
            self.digest = "0" * 64
            self.assertEqual(self.review.verify_year_move(self.doc.name, self.digest, True)["status"], "blocked")
            query.assert_not_called()

    def test_admin_guard_precedes_any_lookup(self):
        self.guard.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            self.verify()
        self.fr.db.get_value.assert_not_called()
        self.fr.get_all.assert_not_called()

    def test_exact_id_and_completed_insert_only(self):
        self.fr.db.get_value.return_value = "test-001"
        self.blocked("unknown_import")
        self.fr.db.get_value.return_value = self.doc.name
        for key, value in (("status", "In Progress"), ("status", "Pending"), ("reference_doctype", "Student"),
                           ("google_sheets_url", "external"), ("import_type", "Update Existing Records")):
            with patch.object(self.doc, key, value):
                self.blocked("unsupported_import")
        self.fr.get_all.assert_not_called()

    def test_private_attachment_bound_to_this_import(self):
        for key, value in (("is_private", 0), ("attached_to_name", "TEST-002"), ("attached_to_field", "other")):
            with patch.object(self.file, key, value):
                self.blocked("private_attachment_required")
        self.tables["File"].append(self.file)
        self.blocked("private_attachment_required")
        self.tables["File"].pop()
        self.path.unlink()
        self.path.symlink_to("elsewhere.csv")
        self.blocked("private_attachment_required")

    def test_checksum_preserves_line_endings_and_precedes_log_reads(self):
        self.path.write_bytes(self.content.replace("\r\n", "\n").encode())
        self.blocked("csv_hash_mismatch")
        self.assertEqual([c.args[0] for c in self.fr.get_all.call_args_list], ["File"])
        self.digest = ""
        self.blocked("invalid_csv_hash")

    def test_structural_errors_even_with_matching_hash(self):
        for old, new in (("student_group_name", "unknown"), ("003", "001"), (",4Б,", ',"5, А",'),
                         ("4Б,2027/28", "4Б,2028/29"), ("003,1", "003,0"),
                         (",,,,,,003", ",,,Batch,,,003"), ("Batch", "Course"), ("002", "=x")):
            with self.subTest(old=old):
                data = self.content.replace(old, new).encode()
                self.path.write_bytes(data)
                self.digest = sha256(data).hexdigest()
                self.blocked("invalid_csv")
        with patch.object(self.review, "MAX_BYTES", 1):
            self.blocked("file_limit")

    def test_partial_import_identifies_missing_and_unconfirmed_group(self):
        self.doc.status = "Partial Success"
        self.logs[0].update(success=0, docname=None)
        self.groups.pop()
        self.members.pop()
        result = self.blocked("import_incomplete")
        for code in ("unconfirmed_target", "missing_target"):
            self.assertIn({"code": code, "target": "4Б"}, result["issues"])

    def test_success_requires_exact_coverage_of_log_and_rows(self):
        for value in ("[3,2]", "[2]", "[2.0,3]", "null", None, "invalid"):
            self.logs[1]["row_indexes"] = value
            self.blocked("import_rows_mismatch")
        self.logs[1]["row_indexes"] = "[2,3]"
        self.logs[1]["import_action"] = "Update"
        self.blocked("unexpected_import_log")
        self.logs[1] = self.logs[0]
        self.blocked("unconfirmed_target")
        self.logs.pop()
        self.blocked("import_count_mismatch")

    def test_exact_group_and_membership_fields(self):
        for key, value in (("program", "Другая"), ("batch", "Б"), ("disabled", 1), ("group_based_on", "Course"),
                           ("student_group_name", "5, а"), ("academic_year", "other"),
                           ("academic_term", "1"), ("course", "C"), ("student_category", "S")):
            with patch.dict(self.groups[0], {key: value}):
                self.blocked("group_mismatch")
        for key, value in (("idx", 2), ("active", 0), ("student", "1"), ("group_roll_number", 3)):
            with patch.dict(self.members[0], {key: value}):
                result = self.blocked("member_mismatch")
                self.assertIn({"code": "member_mismatch", "target": "5, А", "row": 2}, result["issues"])
        self.members.pop()
        self.blocked("member_count_mismatch")

    def test_unrelated_batch_allowed_until_a_planned_student_is_added(self):
        self.groups.append(dict(self.groups[0], name="5Б"))
        self.members.append(dict(self.members[0], parent="5Б", student="004"))
        self.assertEqual(self.verify()["status"], "verified")
        self.members[-1].update(student="001", active=0)
        self.blocked("other_batch_membership")

    def test_bounded_input_and_database_reads(self):
        for key, code in (("MAX_GROUPS", "group_limit"), ("MAX_STUDENTS", "membership_limit")):
            with patch.object(self.review, key, 1):
                self.blocked(code)
        with patch.object(self.review, "MAX_STUDENTS", 3):
            self.members.extend(self.members * 2)
            self.blocked("membership_limit")

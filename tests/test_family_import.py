"""Deterministic synthetic tests of add-only parsing and comparison; native smoke in scripts/."""
import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch


def module():
    path = Path(__file__).resolve().parents[1] / "otkrytie/school_foundation/family_import.py"
    spec = importlib.util.spec_from_file_location("fakefamily.family_import", path)
    m = importlib.util.module_from_spec(spec)
    package = ModuleType("fakefamily")
    package.__path__ = [str(path.parent)]
    with patch.dict(sys.modules, {"frappe": ModuleType("frappe"), "fakefamily": package,
                    "fakefamily.education": SimpleNamespace(_baseline=lambda: None, _skip_enabled=lambda: True)}):
        spec.loader.exec_module(m)
    return m


M = module()


def row(s, child, guardian, relation=None):
    return dict(zip(("name", "guardians.name", "guardians.guardian", "guardians.relation"),
                    (s, child, guardian, relation), strict=True))


class FamilyImport(unittest.TestCase):
    def setUp(self):
        self.existing = {"001": [dict(name="01", guardian="A", relation="Others"),
                                dict(name="02", guardian="B", relation="Mother")]}
        self.rows = [row("001", "01", "A", "Others"), row(None, "02", "B")]
        self.new = row(None, None, "C", "Father")

    def check(self, rows):
        return M._compare(M._groups(rows), {"001", "002"}, {"A", "B", "C"}, self.existing)

    def blocked(self, rows, code, line):
        with self.assertRaises(M._Blocked) as err:
            self.check(rows)
        self.assertEqual(err.exception.issue, {"code": code, "row": line})

    def test_shared_guardian_add_or_keep_and_mixed_no_op(self):
        self.assertEqual(self.check(self.rows + [self.new, row("002", None, "C")]), (2, 2, 0))
        self.assertEqual(self.check(self.rows), (2, 0, 1))
        self.assertEqual(self.check(self.rows + [row("002", None, "C")]), (2, 1, 1))
        self.assertEqual(self.check([row("002", None, "A")]), (0, 1, 0))

    def test_partial_rebuilt_or_reordered_rows(self):
        self.blocked(self.rows[:1] + [self.new], "would_remove_or_recreate", 2)
        self.blocked(self.rows[:1] + [row(None, None, "B")], "would_remove_or_recreate", 2)
        self.blocked([row("001", "02", "B"), row(None, "01", "A")], "would_reorder", 2)

    def test_new_rows_must_follow_all_old_rows(self):
        self.blocked([row("001", None, "C"), row(None, "01", "A"), row(None, "02", "B")], "would_reorder", 3)
        self.blocked([self.rows[0], self.new, self.rows[1]], "would_reorder", 4)

    def test_ownership_repoint_and_exact_keys(self):
        self.blocked([row("002", "01", "A")], "unknown_child_row", 2)
        self.blocked([row("1", None, "A")], "unknown_student", 2)
        self.blocked([row("001", "01", "a")], "unknown_guardian", 2)
        self.blocked([row("001", "01", "C")], "would_change_link", 2)
        self.blocked([row("001", "01", "A", "Father")], "would_change_link", 2)

    def test_duplicate_groups_links_or_ambiguous_input(self):
        self.blocked([self.new], "student_required", 2)
        self.blocked(self.rows + [self.rows[0]], "repeated_student", 4)
        self.blocked(self.rows + [row(None, None, "A")], "duplicate_guardian", 4)
        self.blocked([row("001", None, None)], "guardian_required", 2)
        self.blocked([row("001", None, "A", "Мать")], "relation_value", 2)
        self.blocked([row("x" * 141, None, "A")], "invalid_id", 2)

    def test_only_default_draft_options_allowed(self):
        for v in (None, "{}", '{"column_to_field_map":{}}'):
            self.assertTrue(M._blank_options(v, ("column_to_field_map",)))
        for v in ("[]", "null", "{", '{"bad":{}}', '{"column_to_field_map":{"0":"name"}}'):
            self.assertFalse(M._blank_options(v, ("column_to_field_map",)))


if __name__ == "__main__":
    unittest.main()

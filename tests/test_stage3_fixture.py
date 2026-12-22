import unittest

from scripts.stage3_fixture import positive_scope


class ScopedPositiveGrantTests(unittest.TestCase):
    def test_only_an_explicit_matching_scope_creates_a_grant(self):
        units = {"a": "Department A", "b": "Department B", "blank": None, "empty": ""}
        cases = {"a": "Department A", "b": "Department B", "none": None, "empty": "", "other": "Unknown"}
        self.assertEqual(positive_scope(cases, units), {
            "a": ["a"], "b": ["b"], "none": [], "empty": [], "other": [],
        })

    def test_last_scope_revocation_never_increases_entitlement(self):
        units = {"student": "Department A"}
        self.assertEqual(positive_scope({"actor": "Department A"}, units)["actor"], ["student"])
        self.assertEqual(positive_scope({"actor": None}, units)["actor"], [])

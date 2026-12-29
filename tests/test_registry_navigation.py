"""The school desk is an app-owned set of native links, not a new data surface."""
import json
from pathlib import Path
import runpy
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "otkrytie"
NAME = "Otkrytie Registry"
TARGETS = (
    "Student", "Guardian", "Employee",
    "Student Applicant", "Program Enrollment", "Student Group", "Student Attendance", "Course Schedule",
    "Program Enrollment Tool", "Student Group Creation Tool",
    "Academic Year", "Program", "Student Batch Name", "Department", "Room",
)


def fixture(relative):
    return json.loads((APP / relative).read_text(encoding="utf-8"))


class RegistryNavigation(unittest.TestCase):
    def test_workspace_native_lists_and_create_actions(self):
        w = fixture("otkrytie/workspace/otkrytie_registry/otkrytie_registry.json")
        self.assertEqual((w["doctype"], w["name"], w["module"], w["standard"]),
                         ("Workspace", NAME, "Otkrytie", 1))
        self.assertEqual(w["roles"], [])
        self.assertEqual(w["public"], 1)
        self.assertEqual(w["hide_custom"], 1)
        links = [l for l in w["links"] if l["type"] == "Link"]
        self.assertEqual(tuple(l["link_to"] for l in links), TARGETS)
        self.assertTrue(all(l["link_type"] == "DocType" for l in links))
        cards = [l for l in w["links"] if l["type"] == "Card Break"]
        self.assertEqual([l["link_count"] for l in cards], [3, 7, 5])
        content = json.loads(w["content"])
        self.assertEqual([b["type"] for b in content], ["shortcut"] * 4 + ["card"] * 3)
        self.assertEqual([b["data"]["col"] for b in content], [6] * 4 + [4] * 3)
        self.assertEqual(len({b["id"] for b in content}), len(content))
        self.assertEqual([b["data"]["card_name"] for b in content[4:]], [l["label"] for l in cards])
        self.assertEqual([b["data"]["shortcut_name"] for b in content[:4]],
                         [s["label"] for s in w["shortcuts"]])
        *actions, drafts = w["shortcuts"]
        self.assertEqual([s["link_to"] for s in actions], ["Student", "Guardian", "Program Enrollment"])
        for action in actions:
            self.assertEqual((action["type"], action["doc_view"]), ("DocType", "New"))
            self.assertNotIn("url", action)
        self.assertEqual((drafts["type"], drafts["link_to"], drafts["doc_view"], drafts["label"]),
                         ("DocType", "Program Enrollment", "List", "Draft enrollments"))
        self.assertEqual(json.loads(drafts["stats_filter"]), [["Program Enrollment", "docstatus", "=", "0"]])
        self.assertNotIn("url", drafts)
        for key in ("charts", "number_cards", "quick_lists", "custom_blocks"):
            self.assertEqual(w[key], [])

    def test_sidebar_keeps_native_module_assignment_and_dock_is_own(self):
        s = fixture("otkrytie/sidebar/otkrytie_registry/otkrytie_registry.json")
        self.assertEqual((s["doctype"], s["name"], s["module"], s["app"], s["standard"]),
                         ("Sidebar", NAME, "Otkrytie", "otkrytie", 1))
        items = [i for i in s["items"] if i["type"] == "Link"]
        self.assertEqual((items[0]["link_type"], items[0]["link_to"]), ("Workspace", NAME))
        self.assertEqual(len(items), 1)
        self.assertEqual(len(s["items"]), 1)
        self.assertTrue(all(not i["is_default_module"] for i in items))
        dock = fixture("dock/otkrytie/otkrytie.json")
        self.assertEqual((dock["doctype"], dock["app"], dock["standard"], dock["user"]),
                         ("Dock", "otkrytie", 1, ""))
        self.assertEqual([(r["link_type"], r["link_to"], r["hidden"]) for r in dock["items"]],
                         [("Sidebar", NAME, 0)])

    def test_only_declarative_own_app_launcher(self):
        hooks = runpy.run_path(str(APP / "hooks.py"))
        for target in TARGETS:
            self.assertNotIn(target, hooks.get("doctype_js", {}))
            self.assertNotIn(target, hooks.get("override_doctype_class", {}))
        self.assertEqual(hooks["add_to_apps_screen"],
                         [{"name": "otkrytie", "title": NAME,
                           "route": "/desk/otkrytie-registry", "logo": None}])

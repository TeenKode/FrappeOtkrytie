"""Map a bounded native Education UI slice to source locale catalogues (no site access)."""
import argparse
import ast
from collections import Counter
import csv
import io
import json
from pathlib import Path
import re
import sys

from babel.messages import pofile

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "docs" / "education-locale.tsv"
DOCTYPES = ("Student", "Guardian", "Program Enrollment", "Student Group",
            "Student Guardian", "Guardian Student", "Student Group Student",
            "Student Batch Name", "Program Enrollment Tool", "Program Enrollment Tool Student",
            "Student Group Creation Tool", "Student Group Creation Tool Course", "Student Attendance Tool",
            "Student Attendance", "Course Schedule", "Course Scheduling Tool")
OPERATIONS_TOOLS = ("Program Enrollment Tool", "Student Group Creation Tool", "Student Attendance Tool",
                    "Course Scheduling Tool")
PY_MESSAGES = ("Student Group", "Program Enrollment Tool", "Student Group Creation Tool",
               "Student Attendance", "Course Schedule", "Course Scheduling Tool")
# Deliberately limited to literal gettext calls in the three pinned client controllers.
JS_GETTEXT = re.compile(r"""(?<![\w.])__\(\s*('(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")\s*(?=[,)])""")
APPS = ("frappe", "erpnext", "education", "hrms")
COLUMNS = ("surface", "reference", "kind", "source", "coverage", "russian")
# Do not treat identifier patterns, international codes or empty rendering anchors
# as staff-facing English words. The raw enum storage values are never renamed.
CODED_FIELDS = {("Student", "blood_group"), ("Student", "naming_series"),
                ("Student Attendance", "naming_series"), ("Course Schedule", "naming_series")}
# Known visible strings with no gettext call; these cannot be fixed in an app PO.
UNWRAPPED = ("Student Attendance Tool", "student_attendance_tool.js", "Fetching...")


def read_catalogs(apps_dir):
    merged = {}
    for app in (*APPS, "otkrytie"):
        app_dir = ROOT / "otkrytie" if app == "otkrytie" else apps_dir / app / app
        if not app_dir.is_dir():
            raise ValueError(f"Missing upstream app directory: {app_dir}")
        file = app_dir / "translations/ru.csv"
        if file.is_file():
            with file.open(encoding="utf-8-sig", newline="") as f:
                for row in csv.reader(f):
                    if len(row) in (2, 3) and row[1].strip():
                        merged[(row[0], (row[2] or None) if len(row) == 3 else None)] = (
                            app, row[1].strip())
        file = app_dir / "locale/ru.po"
        if file.is_file():
            with file.open("rb") as f:
                catalog = pofile.read_po(f, abort_invalid=True)
            for m in catalog:
                if m.id and isinstance(m.id, str) and m.string and not m.fuzzy:
                    merged[(m.id, m.context)] = (app, m.string)
    return merged


def doctype_source(education, dt, suffix):
    slug = dt.lower().replace(" ", "_")
    return education / "education/doctype" / slug / (slug + suffix)


def python_gettext(tree):
    return {node.args[0].value for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == "_" and node.args and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)}


def native_sources(education):
    for dt in DOCTYPES:
        doctype = json.loads(doctype_source(education, dt, ".json").read_text())
        if not doctype.get("istable"):
            yield dt, "DocType.name", "title", dt, None, None
        for f in doctype["fields"]:
            field = f["fieldname"]
            if label := f.get("label"):
                # Frappe ControlHTML renders the container without a DocField label.
                treatment = "internal" if f["fieldtype"] == "HTML" else None
                yield dt, field, "label", label, dt, treatment
            if f["fieldtype"] == "Select":
                for option in f.get("options", "").splitlines():
                    if option:
                        treatment = "code" if (dt, field) in CODED_FIELDS else None
                        yield dt, field, "option", option, dt, treatment
    ws = json.loads((education / "education/workspace/education/education.json").read_text())
    for section in ("shortcuts", "links"):
        # One row per distinct visible label / technical destination pair. Do not
        # accidentally merge the Program Enrollment list link with the Tool link.
        pairs = {(r.get("link_to") or r.get("report_ref_doctype") or r["label"], r["label"])
                 for r in ws[section]}
        for reference, label in pairs:
            yield "Education Workspace", reference, section, label, None, None

    sidebar = json.loads((education / "workspace_sidebar/education.json").read_text())
    for item in sidebar["items"]:
        if label := item.get("label"):
            yield "Education Sidebar", item.get("link_to") or label, "sidebar", label, None, None

    for dt in PY_MESSAGES:
        module = doctype_source(education, dt, ".py")
        source = ast.parse(module.read_text())
        inactive = set()
        if dt == "Student Attendance" and not any(
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "validate_date" for node in ast.walk(source)
        ):
            for node in ast.walk(source):
                if isinstance(node, ast.FunctionDef) and node.name == "validate_date":
                    inactive = python_gettext(node)
                    break
        for msg in python_gettext(source):
            yield dt, module.name, "message", msg, None, "inactive" if msg in inactive else None
    for dt in OPERATIONS_TOOLS:
        module = doctype_source(education, dt, ".js")
        for msg in {ast.literal_eval(m.group(1)) for m in JS_GETTEXT.finditer(module.read_text())}:
            yield dt, module.name, "message", msg, None, None
    dt, filename, raw = UNWRAPPED
    if raw in doctype_source(education, dt, ".js").read_text():
        yield dt, filename, "literal", raw, None, "unwrapped"


def inventory(apps_dir):
    merged = read_catalogs(apps_dir)
    rows = []
    for surface, reference, kind, msg, ctx, treatment in native_sources(apps_dir / "education/education"):
        hits = merged.get((msg, ctx)) or merged.get((msg, None))
        origin, value = (treatment, msg) if treatment else hits or ("missing", "—")
        rows.append((surface, reference, kind, msg, origin, value))
    return sorted(rows)


def format_tsv(rows):
    out = io.StringIO(newline="")
    writer = csv.writer(out, delimiter="\t", lineterminator="\n")
    writer.writerow(COLUMNS)
    writer.writerows(rows)
    return out.getvalue()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("apps", type=Path, help="Bench apps/ or equivalent pinned source tree")
    p.add_argument("--check", action="store_true", help="compare with committed inventory")
    args = p.parse_args()
    rows = inventory(args.apps)
    tsv = format_tsv(rows)
    print("Surface / source-reference rows:", dict(sorted(Counter(r[-2] for r in rows).items())),
          file=sys.stderr)
    if args.check:
        if SNAPSHOT.read_text() != tsv:
            raise SystemExit("Inventory differs. Inspect versions, labels, translations and re-generate intentionally.")
    else:
        sys.stdout.write(tsv)


if __name__ == "__main__":
    main()

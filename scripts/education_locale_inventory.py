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
            "Student Attendance", "Course Schedule", "Course Scheduling Tool",
            "Student Applicant", "Student Admission", "Student Admission Program",
            "Academic Year", "Academic Term", "Program", "Program Course", "Course", "Course Topic",
            "Instructor", "Instructor Log", "Room", "Education Settings", "Student Category", "Student Sibling",
            "Assessment Criteria", "Assessment Criteria Group", "Assessment Group", "Assessment Plan",
            "Assessment Plan Criteria", "Assessment Result", "Assessment Result Detail", "Assessment Result Tool",
            "Course Assessment Criteria", "Grading Scale", "Grading Scale Interval", "Student Report Generation Tool",
            "Quiz", "Question", "Options", "Quiz Question", "Quiz Activity", "Quiz Result", "Topic Content",
            "Fee Category", "Fee Category Default", "Fee Component", "Fee Schedule", "Fee Schedule Program",
            "Fee Schedule Student Group", "Fee Structure", "Fees", "Program Enrollment Fee", "Program Fee",
            "Student Group Instructor", "Student Leave Application", "Article", "Course Activity",
            "Course Enrollment", "Payment Record", "Program Enrollment Course", "Student Language",
            "School House", "Student Log", "Topic")
REPORTS = ("Assessment Plan Status", "Course Wise Assessment Report", "Final Assessment Grades",
           "Student Fee Collection", "Program wise Fee Collection")
OPERATIONS_TOOLS = ("Program Enrollment Tool", "Student Group Creation Tool", "Student Attendance Tool",
                    "Course Scheduling Tool", "Student Applicant", "Student Admission", "Course", "Instructor",
                    "Student Group", "Assessment Plan", "Assessment Result", "Assessment Result Tool",
                    "Student Report Generation Tool", "Quiz", "Fee Schedule", "Fee Structure", "Fees")
PY_MESSAGES = ("Student Group", "Program Enrollment Tool", "Student Group Creation Tool",
               "Student Attendance", "Course Schedule", "Course Scheduling Tool",
            "Student Applicant", "Student Admission", "Student Admission Program",
            "Academic Year", "Academic Term", "Program", "Program Course", "Course", "Course Topic",
            "Instructor", "Instructor Log", "Room", "Education Settings", "Student Category", "Student Sibling",
            "Assessment Criteria", "Assessment Plan", "Assessment Result", "Grading Scale", "Question", "Quiz",
            "Student Report Generation Tool", "Fee Category", "Fee Schedule", "Fee Structure", "Fees",
            "Student Leave Application")
DASHBOARDS = ("Course", "Instructor", "Student", "Student Group", "Assessment Group", "Assessment Plan",
              "Grading Scale", "Room")
# Literal gettext calls only in the selected pinned client controllers.
JS_GETTEXT = re.compile(r"""(?<![\w.])__\(\s*('(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")\s*(?=[,)])""")
APPS = ("frappe", "erpnext", "education", "hrms")
COLUMNS = ("surface", "reference", "kind", "source", "coverage", "russian")
# Do not treat identifier patterns, international codes or empty rendering anchors
# as staff-facing English words. The raw enum storage values are never renamed.
CODED_FIELDS = {("Student", "blood_group"), ("Student", "naming_series"),
                ("Student Attendance", "naming_series"), ("Course Schedule", "naming_series"),
                ("Student Applicant", "blood_group"), ("Student Applicant", "naming_series"),
                ("Instructor", "naming_series"), ("Fee Schedule", "naming_series"),
                ("Fee Structure", "naming_series"), ("Fees", "naming_series")}
# Known visible strings with no gettext call; these cannot be fixed in an app PO.
UNWRAPPED = {
    "Student Attendance Tool": ("Fetching...",),
    "Assessment Result": ("Assessment Results", "Maximum Score", "Score Obtained"),
}


def read_catalogs(apps_dir, *, installed=False):
    merged = {}
    for app in (*APPS, "otkrytie"):
        app_dir = apps_dir / app / app if installed or app != "otkrytie" else ROOT / "otkrytie"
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
        if installed and app == "otkrytie" and not file.is_file():
            raise ValueError("Missing installed otkrytie Russian catalogue")
        if file.is_file():
            with file.open("rb") as f:
                catalog = pofile.read_po(f, abort_invalid=True)
            for m in catalog:
                if m.id and isinstance(m.id, str) and m.string and not m.fuzzy:
                    merged[(m.id, m.context)] = (app, m.string)
    return merged


def doctype_source(education, dt, suffix, kind="doctype"):
    slug = dt.lower().replace(" ", "_")
    return education / "education" / kind / slug / (slug + suffix)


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
        for group, destination in {(d.get("group"), d.get("link_doctype")) for d in doctype.get("links", [])}:
            if group and destination:
                yield dt, destination, "connection_group", group, None, None
        for f in doctype["fields"]:
            field = f["fieldname"]
            hidden = "hidden" if f.get("hidden") else None
            if label := f.get("label"):
                # Frappe ControlHTML renders the container without a DocField label.
                treatment = "internal" if f["fieldtype"] == "HTML" else hidden
                yield dt, field, "label", label, dt, treatment
            if description := f.get("description"):
                ctx = None if f["fieldtype"] == "Section Break" else dt
                yield dt, field, "description", description, ctx, hidden
            if f["fieldtype"] == "Select":
                for option in f.get("options", "").splitlines():
                    if option:
                        treatment = "code" if (dt, field) in CODED_FIELDS else hidden
                        yield dt, field, "option", option, dt, treatment
    ws = json.loads((education / "education/workspace/education/education.json").read_text())
    for section in ("shortcuts", "links"):
        # One row per distinct visible label / technical destination pair. Do not
        # accidentally merge the Program Enrollment list link with the Tool link.
        pairs = {(r.get("link_to") or r.get("report_ref_doctype") or r["label"], r["label"])
                 for r in ws[section]}
        for reference, label in pairs:
            yield "Education Workspace", reference, section, label, None, None

    for i, item in enumerate(json.loads(ws["content"])):
        if item["type"] == "header" and (text := item.get("data", {}).get("text")):
            yield "Education Workspace", f"content/{i}/text", "header", text, None, None
    for item in ws["shortcuts"]:
        if fmt := item.get("format"):
            yield "Education Workspace", item["link_to"], "shortcut_format", fmt, None, None
    # The pinned Web Form context serializes plain field translations, even
    # though the browser's Control objects know their parent DocType.
    portal = json.loads((education / "education/web_form/student_applicant/student_applicant.json").read_text())
    for field in portal["web_form_fields"]:
        if label := field.get("label"):
            yield "Student Applicant Web Form", field["fieldname"], "label", label, None, (
                "hidden" if field.get("hidden") else None)
    sidebar = json.loads((education / "workspace_sidebar/education.json").read_text())
    for item in sidebar["items"]:
        if label := item.get("label"):
            yield "Education Sidebar", item.get("link_to") or label, "sidebar", label, None, None

    py_sources = [(dt, ".py") for dt in PY_MESSAGES] + [(dt, "_dashboard.py") for dt in DASHBOARDS]
    for dt, suffix in py_sources:
        module = doctype_source(education, dt, suffix)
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
    js_sources = [(dt, ".js") for dt in OPERATIONS_TOOLS] + [("Student Applicant", "_list.js")]
    for dt, suffix in js_sources:
        module = doctype_source(education, dt, suffix)
        for msg in {ast.literal_eval(m.group(1)) for m in JS_GETTEXT.finditer(module.read_text())}:
            yield dt, module.name, "message", msg, None, None
    for dt, literals in UNWRAPPED.items():
        module = doctype_source(education, dt, ".js")
        contents = module.read_text()
        for raw in literals:
            if raw in contents:
                yield dt, module.name, "literal", raw, None, "unwrapped"
    for report in REPORTS:
        module = doctype_source(education, report, ".json", kind="report")
        data = json.loads(module.read_text())
        yield report, "Report.report_name", "report_title", data["report_name"], None, None
        module = doctype_source(education, report, ".py", kind="report")
        if module.is_file():
            for msg in python_gettext(ast.parse(module.read_text())):
                yield report, module.name, "message", msg, None, None
        module = doctype_source(education, report, ".js", kind="report")
        if module.is_file():
            for msg in {ast.literal_eval(m.group(1)) for m in JS_GETTEXT.finditer(module.read_text())}:
                yield report, module.name, "message", msg, None, None


def inventory(apps_dir, *, installed=False):
    merged = read_catalogs(apps_dir, installed=installed)
    rows = []
    for surface, reference, kind, msg, ctx, treatment in native_sources(apps_dir / "education/education"):
        # The pinned Frappe Python translator strips the source text; JS lookup
        # (including DocField descriptions) uses the original key verbatim.
        key = msg.strip() if kind == "message" and reference.endswith(".py") else msg
        hits = merged.get((key, ctx)) or merged.get((key, None))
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
    p.add_argument("--installed", action="store_true", help="read otkrytie from the same bench as the other apps")
    args = p.parse_args()
    rows = inventory(args.apps, installed=args.installed)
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

"""Map a bounded native Education UI slice to source locale catalogues (no site access)."""
import argparse
import ast
from collections import Counter
import csv
import io
import json
from pathlib import Path
import sys

from babel.messages import pofile

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "docs" / "education-locale.tsv"
DOCTYPES = ("Student", "Guardian", "Program Enrollment", "Student Group",
            "Student Guardian", "Guardian Student", "Student Group Student")
APPS = ("frappe", "erpnext", "education", "hrms")
COLUMNS = ("surface", "reference", "kind", "source", "coverage", "russian")
# Upstream Select values ending in +/- here are internationally used blood-group codes.
CODED_FIELDS = {("Student", "blood_group"), ("Student", "naming_series")}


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


def native_sources(education):
    for dt in DOCTYPES:
        slug = dt.lower().replace(" ", "_")
        fields = json.loads((education / "education/doctype" / slug / (slug + ".json")).read_text())["fields"]
        for f in fields:
            field = f["fieldname"]
            if label := f.get("label"):
                yield dt, field, "label", label, dt, False
            if f["fieldtype"] == "Select":
                for option in f.get("options", "").splitlines():
                    if option:
                        yield dt, field, "option", option, dt, (dt, field) in CODED_FIELDS
    ws = json.loads((education / "education/workspace/education/education.json").read_text())
    for section in ("shortcuts", "links"):
        # One row per distinct visible label / technical destination pair. Do not
        # accidentally merge the Program Enrollment list link with the Tool link.
        pairs = {(r.get("link_to") or r.get("report_ref_doctype") or r["label"], r["label"])
                 for r in ws[section]}
        for reference, label in pairs:
            yield "Education Workspace", reference, section, label, None, False
    module = education / "education/doctype/student_group/student_group.py"
    messages = {node.args[0].value for node in ast.walk(ast.parse(module.read_text()))
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "_" and node.args and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)}
    for msg in messages:
        yield "Student Group", "student_group.py", "message", msg, None, False


def inventory(apps_dir):
    merged = read_catalogs(apps_dir)
    rows = []
    for surface, reference, kind, msg, ctx, coded in native_sources(apps_dir / "education/education"):
        hits = merged.get((msg, ctx)) or merged.get((msg, None))
        origin, value = ("code", msg) if coded else hits or ("missing", "—")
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

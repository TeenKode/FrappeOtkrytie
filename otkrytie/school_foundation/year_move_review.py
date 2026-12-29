"""Reconcile one native Student Group import with the approved year-move CSV."""

from collections import defaultdict
import csv
from hashlib import sha256
import io
import json
import re

import frappe

from .education import _baseline
from .import_csv import ImportBlocked, read_private_csv
from .year_move import (
    CHILD, GROUP, HEADERS, MAX_GROUPS, MAX_STUDENTS, _check_enrollments, _enrollments_required, _issue, _key,
)

# Bound the private file even before parsing the group and student limits.
MAX_BYTES = 16 * 1024 * 1024


def _read_plan(content):
    reader = csv.reader(io.StringIO(content, newline=""), strict=True)
    if next(reader, None) != list(HEADERS):
        raise ImportBlocked("invalid_csv", 1)
    groups = {}
    students = set()
    year = current = None
    for line, row in enumerate(reader, 2):
        if line > MAX_STUDENTS + 1:
            raise ImportBlocked("membership_limit")
        if len(row) != len(HEADERS) or reader.line_num != line:
            raise ImportBlocked("invalid_csv", line)
        doc_id, name, academic_year, kind, program, batch, student, active = row
        if name:
            if len(groups) >= MAX_GROUPS:
                raise ImportBlocked("group_limit")
            if (doc_id or kind != "Batch" or name in groups
                    or not all(map(_key, (name, academic_year, program, batch)))
                    or (year and academic_year != year)):
                raise ImportBlocked("invalid_csv", line)
            year = academic_year
            current = groups[name] = {"program": program, "batch": batch, "first": line, "students": []}
        elif current is None or any(row[:6]):
            raise ImportBlocked("invalid_csv", line)
        if active != "1" or not _key(student) or student in students:
            raise ImportBlocked("invalid_csv", line)
        students.add(student)
        current["students"].append(student)
    if not groups:
        raise ImportBlocked("invalid_csv")
    return year, groups, students


def _check_log(doc, groups, issues):
    if doc.status != "Success":
        _issue(issues, "import_incomplete", status=doc.status)
    logs = frappe.get_all("Data Import Log", filters={"data_import": doc.name},
                          fields=["docname", "success", "row_indexes", "import_action"],
                          order_by="log_index asc", limit_page_length=MAX_GROUPS + 1)
    if len(logs) != len(groups) or doc.payload_count != len(groups):
        _issue(issues, "import_count_mismatch")
    # Successful entries can survive a native retry. Match by ID and exact
    # one-based CSV lines, independent of the order of the log entries.
    confirmed = set()
    for entry in logs:
        name = entry["docname"]
        if (entry["success"] != 1 or name not in groups or name in confirmed
                or entry["import_action"] not in (None, "", "Insert")):
            _issue(issues, "unexpected_import_log")
            continue
        plan = groups[name]
        first = plan["first"]
        try:
            lines = json.loads(entry["row_indexes"])
        except (ValueError, TypeError, RecursionError):
            lines = None
        if (not isinstance(lines, list) or len(lines) != len(plan["students"])
                or any(type(n) is not int or n != i for i, n in enumerate(lines, first))):
            _issue(issues, "import_rows_mismatch", target=name)
            continue
        confirmed.add(name)
    for name in sorted(groups.keys() - confirmed):
        _issue(issues, "unconfirmed_target", target=name)


def _check_groups(year, groups, students, issues):
    # The year may already have up to MAX_GROUPS / MAX_STUDENTS before
    # importing this file. Include them to detect a second Batch placement.
    existing = frappe.get_all(GROUP, filters={"academic_year": year},
                              fields=["name", "student_group_name", "academic_year", "group_based_on",
                                      "program", "batch", "disabled", "academic_term", "student_category", "course"],
                              limit_page_length=MAX_GROUPS + len(groups) + 1)
    if len(existing) > MAX_GROUPS + len(groups):
        raise ImportBlocked("group_limit")
    actual = {g["name"]: g for g in existing}
    names = [name for name, g in actual.items() if g["group_based_on"] == "Batch" or name in groups]
    members = frappe.get_all(CHILD, filters={"parent": ["in", names], "parenttype": GROUP,
                                             "parentfield": "students"},
                             fields=["parent", "student", "active", "idx", "group_roll_number"],
                             order_by="parent asc, idx asc, name asc",
                             limit_page_length=MAX_STUDENTS + len(students) + 1) if names else []
    if len(members) > MAX_STUDENTS + len(students):
        raise ImportBlocked("membership_limit")
    by_group = defaultdict(list)
    conflicts = set()
    for row in members:
        parent = row["parent"]
        if parent in groups:
            by_group[parent].append(row)
        elif row["student"] in students:
            conflicts.add(parent)
    for name in sorted(conflicts):
        _issue(issues, "other_batch_membership", target=name)
    for name, plan in groups.items():
        group = actual.get(name)
        if not group:
            _issue(issues, "missing_target", target=name)
            continue
        expected = {"student_group_name": name, "academic_year": year, "group_based_on": "Batch",
                    "program": plan["program"], "batch": plan["batch"], "disabled": 0}
        changed = [key for key, value in expected.items() if group[key] != value]
        # Plans describe whole-year Batch groups without additional enrollment filters.
        changed.extend(key for key in ("academic_term", "student_category", "course") if group.get(key))
        if changed:
            _issue(issues, "group_mismatch", target=name, fields=changed)
        rows = by_group[name]
        if len(rows) != len(plan["students"]):
            _issue(issues, "member_count_mismatch", target=name, actual=len(rows), expected=len(plan["students"]))
        for index, (student, row) in enumerate(zip(plan["students"], rows), 1):
            if (row["student"], row["active"], row["idx"], row["group_roll_number"]) != (student, 1, index, index):
                _issue(issues, "member_mismatch", target=name, row=plan["first"] + index - 1)
                break  # Only the first difference; an insertion can shift the entire roster.


def verify_year_move(data_import, csv_sha256, require_enrollments=False, history=None):
    """Administrator-only, read-only Bench command. Never start or retry an import."""
    _baseline()
    issues = []
    try:
        if not isinstance(require_enrollments, bool):
            raise ImportBlocked("invalid_enrollment_option")
        if not isinstance(csv_sha256, str) or not re.fullmatch("[0-9a-f]{64}", csv_sha256):
            raise ImportBlocked("invalid_csv_hash")
        if history is not None:
            from .year_move_history import compare, validate

            validate(history, csv_sha256)
            require_enrollments = require_enrollments or history["require_enrollments"]
        if not _key(data_import) or frappe.db.get_value("Data Import", data_import, "name") != data_import:
            raise ImportBlocked("unknown_import")
        doc = frappe.get_doc("Data Import", data_import)
        if (doc.reference_doctype != GROUP or doc.import_type != "Insert New Records"
                or doc.google_sheets_url or doc.status not in ("Success", "Partial Success", "Error", "Timed Out")):
            raise ImportBlocked("unsupported_import")
        try:
            content = read_private_csv(doc, limit_bytes=MAX_BYTES)
        except OSError as exc:
            raise ImportBlocked("private_attachment_required") from exc
        if sha256(content.encode("utf-8")).hexdigest() != csv_sha256:
            raise ImportBlocked("csv_hash_mismatch")
        year, groups, students = _read_plan(content)
        _check_log(doc, groups, issues)
        _check_groups(year, groups, students, issues)
        required = _enrollments_required(require_enrollments)
        placements = {name: g["students"] for name, g in groups.items()}
        if required and not issues:
            _check_enrollments(year, groups, placements, issues)
        if history is not None and not issues:
            compare(history, year, groups, placements, issues)
    except ImportBlocked as exc:
        return {"status": "blocked", "issues": [exc.issue]}
    except (UnicodeDecodeError, csv.Error):
        return {"status": "blocked", "issues": [{"code": "invalid_csv"}]}
    report = {"status": "blocked" if issues else "verified", "issues": issues,
              "target_year": year, "groups": len(groups), "members": len(students),
              "require_enrollments": required}
    if history is not None:
        report.update(history_verified=not issues, require_orders=history["require_orders"])
    return report

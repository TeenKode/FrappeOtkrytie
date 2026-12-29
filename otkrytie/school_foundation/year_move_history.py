"""Read-only comparison of native records that a class import must leave intact."""

from datetime import date
from hashlib import sha256
import json
import re

import frappe

from .education import DEPT, ENROLL
from .import_csv import ImportBlocked
from .year_move import GROUP, MAX_GROUPS, MAX_STUDENTS, _issue, _key, _members, _year

# Several academic terms can have separate enrollments in each of the two years.
MAX_ENROLLMENTS = 12 * MAX_STUDENTS
SECTIONS = ("years", "source_groups", "source_members", "student_dates", "programs", "enrollments", "orders")


def validate(history, csv_sha256):
    if (not isinstance(history, dict)
            or set(history) != {"source_year", "require_enrollments", "require_orders", "csv_sha256", "checks"}
            or not _key(history["source_year"])
            or not isinstance(history["require_enrollments"], bool)
            or not isinstance(history["require_orders"], bool)
            or (history["require_orders"] and not history["require_enrollments"])
            or not isinstance(history["checks"], dict) or set(history["checks"]) != set(SECTIONS)
            or not all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v)
                       for v in history["checks"].values())):
        raise ImportBlocked("invalid_history")
    if history["csv_sha256"] != csv_sha256:
        raise ImportBlocked("history_csv_mismatch")


def _digest(context, section, rows):
    # Stable across Bench processes and database row order. Never return the input rows.
    digest = sha256()
    for item in (context, section):
        digest.update(json.dumps(item, sort_keys=True).encode() + b"\n")
    for row in rows:
        digest.update(json.dumps(row, sort_keys=True, default=str, ensure_ascii=False,
                                 separators=(",", ":")).encode() + b"\n")
    return digest.hexdigest()


def _rows(dt, fields, filters, limit):
    rows = frappe.get_all(dt, fields=fields.split(), filters=filters,
                          order_by="name asc", limit_page_length=limit + 1)
    if len(rows) > limit:
        raise ImportBlocked("history_limit")
    return rows


def _orders(enrollments, target_year, targets, placements, issues):
    from .education_restricted import ORDER, _state

    # Only the existing restricted register is eligible. No automatic creation or grants.
    try:
        state = _state(ORDER)
    except frappe.ValidationError as exc:
        raise ImportBlocked("order_register_conflict") from exc
    if state != "admin_only":
        raise ImportBlocked("order_register_required")
    assigned = {(sid, targets[name]["program"], targets[name]["batch"]): name
                for name, members in placements.items() for sid in members}
    matching = {}
    for row in enrollments:
        key = (row["student"], row["program"], row["student_batch_name"])
        if row["academic_year"] == target_year and row["docstatus"] == 1 and key in assigned:
            matching[row["name"]] = key
    rows = _rows(ORDER, "name program_enrollment order_number order_date",
                 {"program_enrollment": ["in", sorted(matching)]}, MAX_ENROLLMENTS) if matching else []
    confirmed = set()
    for row in rows:
        enrollment = row["program_enrollment"]
        if enrollment not in matching or enrollment in confirmed:
            raise ImportBlocked("ambiguous_enrollment_order")
        try:
            date.fromisoformat(str(row["order_date"]))
        except ValueError:
            continue
        if isinstance(row["order_number"], str) and row["order_number"].strip():
            confirmed.add(enrollment)
    covered = set()
    for enrollment, key in matching.items():
        covered.add(key)
        if enrollment not in confirmed:
            _issue(issues, "missing_enrollment_order", student=key[0], target=assigned[key], enrollment=enrollment)
    for key in sorted(assigned.keys() - covered):
        _issue(issues, "missing_enrollment", student=key[0], target=assigned[key], program=key[1], batch=key[2])
    return rows


def capture(source_year, target_year, targets, placements, csv_sha256, require_enrollments,
            require_orders, issues):
    """Cover the original Batch population, including exits, and incoming students."""
    years = [_year(source_year), _year(target_year)]
    if not all(years) or years[0][1] >= years[1][0]:
        raise ImportBlocked("years_missing_or_overlap")
    groups = _rows(GROUP, "name student_group_name academic_year group_based_on program batch "
                   "disabled academic_term student_category course",
                   {"academic_year": source_year, "group_based_on": "Batch"}, MAX_GROUPS)
    members = _members([g["name"] for g in groups])
    ids = {sid for students in placements.values() for sid in students}
    ids.update(row["student"] for row in members if _key(row["student"]))
    if len(ids) > MAX_STUDENTS or len(members) > MAX_STUDENTS:
        raise ImportBlocked("history_limit")
    students = _rows("Student", "name enabled joining_date date_of_leaving",
                     {"name": ["in", sorted(ids)]}, MAX_STUDENTS)
    if {r["name"] for r in students} != ids:
        raise ImportBlocked("history_student_missing")
    programs = {t["program"] for t in targets.values()} | {g["program"] for g in groups if g["program"]}
    departments = _rows("Program", "name department", {"name": ["in", sorted(programs)]}, 2 * MAX_GROUPS)
    if {p["name"] for p in departments} != programs:
        raise ImportBlocked("history_program_missing")
    fields = "name student academic_year academic_term program student_batch_name enrollment_date docstatus"
    if frappe.get_meta(ENROLL).has_field(DEPT):
        fields += " " + DEPT
    enrollments = _rows(ENROLL, fields, {"academic_year": ["in", [source_year, target_year]],
                                         "student": ["in", sorted(ids)]}, MAX_ENROLLMENTS)
    orders = _orders(enrollments, target_year, targets, placements, issues) if require_orders else []
    context = dict(source_year=source_year, csv_sha256=csv_sha256,
                   require_enrollments=require_enrollments, require_orders=require_orders)
    data = (years, groups, members, students, departments, enrollments, orders)
    return {**context, "checks": {key: _digest(context, key, rows)
                                  for key, rows in zip(SECTIONS, data, strict=True)}}


def compare(history, target_year, targets, placements, issues):
    current = capture(history["source_year"], target_year, targets, placements, history["csv_sha256"],
                      history["require_enrollments"], history["require_orders"], issues)
    for section in SECTIONS:
        if history["checks"][section] != current["checks"][section]:
            _issue(issues, "history_changed", section=section)

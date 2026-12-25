"""Read-only quality review of the native school records.

Run through bench as the built-in Administrator on a quiescent copy. No hooks,
web APIs, new DocTypes, writes, auto-linking or automatic merge. Raw comparison
values stay in memory; even optional examples contain document IDs only.
"""
from collections import defaultdict
from datetime import date
import re
import unicodedata

import frappe

from .education import _baseline, _stop
from .education_restricted import _state as _register_state
from .relationships import REGISTER, SCHEMA

PEOPLE_FIELDS = {
    "Student": {"first_name": "Data", "middle_name": "Data", "last_name": "Data",
                "date_of_birth": "Date"},
    "Guardian": {"guardian_name": "Data", "date_of_birth": "Date",
                 "email_address": "Data", "mobile_number": "Data"},
    "Employee": {"first_name": "Data", "middle_name": "Data", "last_name": "Data",
                 "date_of_birth": "Date", "personal_email": "Data", "cell_number": "Data"},
}
CODES = (
    "broken_student_guardian", "duplicate_student_guardian", "stale_guardian_label",
    "student_without_guardian", "guardian_without_student",
    "possible_duplicate_student", "possible_duplicate_guardian", "possible_duplicate_employee",
    "broken_guardian_employee", "multiple_employee_links_for_guardian",
    "multiple_guardians_for_employee", "confirmed_link_birth_date_differs",
    "possible_guardian_employee",
)
MAX_RECORDS_PER_EXAMPLE = 20
MAX_EXAMPLES = 50


def _text(value):
    return " ".join(unicodedata.normalize("NFC", value).casefold().split()) if isinstance(value, str) else ""


def _name(dt, row):
    if dt == "Guardian":
        parts = _text(row.get("guardian_name")).split()
    else:
        first, last = (_text(row.get(k)) for k in ("first_name", "last_name"))
        if not first or not last:
            return ()
        parts = (first + " " + _text(row.get("middle_name")) + " " + last).split()
    # Guardian stores free-form FIO; compare exact tokens irrespective of
    # surname-first/given-name-first display. No fuzzy match or transliteration.
    return tuple(sorted(parts)) if len(parts) >= 2 else ()


def _birth(value):
    if value is None:
        return ""
    try:
        parsed = date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return ""
    return parsed.isoformat()


def _email(value):
    if not isinstance(value, str):
        return ""
    value = value.strip().casefold()
    if re.fullmatch(r"[^\s,;<>@]+@[^\s,;<>@]+", value):
        return value
    return ""


def _phone(value):
    if not isinstance(value, str) or not re.fullmatch(r"\+?[0-9 ().-]+", value.strip()):
        return ""
    digits = "".join(c for c in value if c in "0123456789")
    if 7 <= len(digits) <= 15 and len(set(digits)) > 1:
        return digits
    return ""


def _keys(dt, row):
    name = _name(dt, row)
    if not name:
        return ()
    evidence = {"birth_date": _birth(row.get("date_of_birth"))}
    if dt == "Guardian":
        evidence.update(email=_email(row.get("email_address")), phone=_phone(row.get("mobile_number")))
    if dt == "Employee":
        evidence.update(email=_email(row.get("personal_email")), phone=_phone(row.get("cell_number")))
    return [(kind, name, value) for kind, value in evidence.items() if value]


def _require_schema():
    expected_fields = {
        **PEOPLE_FIELDS, "Student Guardian": {
            "guardian": ("Link", "Guardian"), "guardian_name": "Data", "relation": "Select",
        },
    }
    for dt, specs in expected_fields.items():
        meta = frappe.get_meta(dt, cached=False)
        if bool(meta.get("istable")) != (dt == "Student Guardian") or meta.get("is_virtual") or meta.get("issingle"):
            _stop("Native people metadata differs from the checked integrity schema.")
        for name, spec in specs.items():
            field = meta.get_field(name)
            kind, link = spec if isinstance(spec, tuple) else (spec, None)
            if (not field or field.fieldtype != kind or field.get("is_virtual")
                    or (link is not None and field.options != link)):
                _stop("Native people metadata differs from the checked integrity schema.")
    student = frappe.get_meta("Student", cached=False).get_field("guardians")
    if (not student or student.fieldtype != "Table" or student.options != "Student Guardian"
            or student.get("is_virtual")):
        _stop("Native people metadata differs from the checked integrity schema.")


def _read(dt, fields):
    return frappe.get_all(dt, fields=["name", *fields], order_by="name asc", limit_page_length=0)


class _Report:
    def __init__(self, limit):
        self.limit = limit
        self.issues = {code: {"count": 0, "examples": []} for code in CODES}

    def add(self, code, refs, evidence=()):
        item = self.issues[code]
        item["count"] += 1
        if len(item["examples"]) < self.limit:
            refs = sorted(set((dt, identifier) for dt, identifier in refs if identifier))
            item["examples"].append({
                "records": [{"doctype": dt, "id": identifier} for dt, identifier in refs[:MAX_RECORDS_PER_EXAMPLE]],
                "record_count": len(refs),
                "evidence": sorted(set(evidence)),
            })


def _family(report, people, edges):
    valid = defaultdict(list)
    guardian_students = defaultdict(set)
    student_guardians = defaultdict(set)
    for row in edges:
        student, guardian = row.get("parent"), row.get("guardian")
        refs = [("Student Guardian", row["name"]), ("Guardian", guardian)]
        if row.get("parenttype") == "Student" and row.get("parentfield") == "guardians":
            refs.append(("Student", student))
        if (row.get("parenttype") != "Student" or row.get("parentfield") != "guardians"
                or student not in people["Student"] or guardian not in people["Guardian"]):
            report.add("broken_student_guardian", refs)
            continue
        valid[(student, guardian)].append(row)
        guardian_students[guardian].add(student)
        student_guardians[student].add(guardian)
        if _text(row.get("guardian_name")) != _text(people["Guardian"][guardian].get("guardian_name")):
            report.add("stale_guardian_label", refs)
    for (student, guardian), rows in valid.items():
        if len(rows) > 1:
            report.add("duplicate_student_guardian", [("Student", student), ("Guardian", guardian),
                       *[("Student Guardian", r["name"]) for r in rows]])
    for student in people["Student"]:
        if student not in student_guardians:
            report.add("student_without_guardian", [("Student", student)])
    for guardian in people["Guardian"]:
        if guardian not in guardian_students:
            report.add("guardian_without_student", [("Guardian", guardian)])


def _role_links(report, people, links):
    confirmed = set()
    by_guardian, by_employee = defaultdict(list), defaultdict(list)
    for row in links:
        guardian, employee = row.get("guardian"), row.get("employee")
        refs = [(REGISTER, row["name"]), ("Guardian", guardian), ("Employee", employee)]
        if guardian not in people["Guardian"] or employee not in people["Employee"]:
            report.add("broken_guardian_employee", refs)
            continue
        confirmed.add((guardian, employee))
        by_guardian[guardian].append(row)
        by_employee[employee].append(row)
        g_date = _birth(people["Guardian"][guardian].get("date_of_birth"))
        e_date = _birth(people["Employee"][employee].get("date_of_birth"))
        if g_date and e_date and g_date != e_date:
            report.add("confirmed_link_birth_date_differs", refs)
    for guardian, rows in by_guardian.items():
        if len(rows) > 1:
            report.add("multiple_employee_links_for_guardian", [("Guardian", guardian),
                       *[(REGISTER, row["name"]) for row in rows], *[("Employee", row["employee"]) for row in rows]])
    for employee, rows in by_employee.items():
        guardians = {row["guardian"] for row in rows}
        if len(guardians) > 1:
            report.add("multiple_guardians_for_employee", [("Employee", employee),
                       *[("Guardian", guardian) for guardian in guardians]])
    return confirmed


def _duplicates(report, people, confirmed):
    buckets = defaultdict(lambda: defaultdict(set))
    for dt, records in people.items():
        for identifier, row in records.items():
            for key in _keys(dt, row):
                buckets[key][dt].add(identifier)

    # A group with identical IDs and several independent signals is reported
    # once. Overlapping but unequal groups remain separate for manual review.
    candidates = defaultdict(set)
    for (signal, _, _), groups in buckets.items():
        for dt, ids in groups.items():
            if len(ids) > 1:
                refs = tuple((dt, x) for x in sorted(ids))
                candidates[("possible_duplicate_" + dt.lower(), refs)].add(signal)
        guardians, employees = groups.get("Guardian", set()), groups.get("Employee", set())
        if guardians and employees:
            # Skip only a single unambiguous and already confirmed pair.
            if len(guardians) == len(employees) == 1 and (next(iter(guardians)), next(iter(employees))) in confirmed:
                continue
            refs = tuple([("Guardian", x) for x in sorted(guardians)] + [("Employee", x) for x in sorted(employees)])
            candidates[("possible_guardian_employee", refs)].add(signal)
    for (code, refs), evidence in sorted(candidates.items()):
        report.add(code, refs, evidence)


def review_people(max_examples=0, confirm=None):
    """Admin-only native Bench command. By default return aggregate counts only.

    max_examples > 0 requires explicit REVIEW. The cap applies per category
    and each example has a bounded record count; IDs are local references, not
    raw names, birth dates, emails or phone numbers. This is not an identity
    resolver or a legal determination. No data are changed.
    """
    _baseline()  # built-in Administrator and fixed upstream versions, before reads
    if (type(max_examples) is not int or not 0 <= max_examples <= MAX_EXAMPLES
            or (max_examples and confirm != "REVIEW")):
        _stop("Use an integer example limit from 0 to 50 and explicit REVIEW for document IDs.")
    _require_schema()
    # Inspect optional restricted metadata first. Never read an unknown or
    # locally expanded register. A conflicting definition blocks the audit.
    register = _register_state(REGISTER, SCHEMA)
    people = {dt: {r["name"]: r for r in _read(dt, fields)} for dt, fields in PEOPLE_FIELDS.items()}
    edges = _read("Student Guardian", ("parent", "parenttype", "parentfield", "guardian", "guardian_name"))
    links = _read(REGISTER, ("guardian", "employee")) if register == "admin_only" else []
    report = _Report(max_examples)
    _family(report, people, edges)
    confirmed = _role_links(report, people, links)
    _duplicates(report, people, confirmed)
    return {
        "read_only": True, "scope": "whole site, built-in Administrator",
        "records": {**{dt: len(rows) for dt, rows in people.items()},
                    "Student Guardian": len(edges), REGISTER: len(links)},
        "guardian_employee_register": register,
        "issues": report.issues,
        "max_examples_per_category": max_examples,
        "max_ids_per_example": MAX_RECORDS_PER_EXAMPLE,
        "merges_performed": 0,
    }

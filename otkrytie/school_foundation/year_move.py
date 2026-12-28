"""Preview and verify a new-year class roster without importing or writing records."""

import csv
from collections import Counter, defaultdict
from datetime import date
from hashlib import sha256
import io
import re

import frappe
from frappe.utils import cint
from frappe.utils.csvutils import unescape_formula_injection

from .education import _baseline

GROUP = "Student Group"
CHILD = "Student Group Student"
HEADERS = ("name", "student_group_name", "academic_year", "group_based_on", "program", "batch",
           "students.student", "students.active")
# Scope this tool to a whole educational center, not unbounded queries or arbitrary spreadsheets.
MAX_GROUPS = 1000
MAX_STUDENTS = 20000


def _key(value):
    # Exact existing IDs, not names matched approximately. Avoid formula-like
    # cells if the operator previews the CSV in spreadsheet software.
    return (isinstance(value, str) and 0 < len(value) <= 140 and value == value.strip()
            and value[0] not in "=+-@" and not any(ord(c) < 32 for c in value))


def _reason(value):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= 300 and not any(ord(c) < 32 for c in value)


def _issue(issues, code, **fields):
    issues.append({"code": code, **fields})


def _records(raw, required, optional, limit, section, issues):
    if not isinstance(raw, list) or len(raw) > limit:
        _issue(issues, "invalid_list", section=section)
        return []
    valid = []
    for num, row in enumerate(raw, 1):
        if (not isinstance(row, dict) or not required <= row.keys()
                or row.keys() - required - optional):
            _issue(issues, "invalid_item", section=section, row=num)
            continue
        valid.append((num, row))
    return valid


def _parse(source_year, target_year, targets, routes, exceptions, new_students, include_csv):
    issues = []
    if not _key(source_year) or not _key(target_year) or source_year == target_year:
        _issue(issues, "invalid_years")
    if not isinstance(include_csv, bool):
        _issue(issues, "invalid_csv_option")
    dst = {}
    folded_names = set()
    for num, row in _records(targets, {"name", "program", "batch"}, set(), MAX_GROUPS, "targets", issues):
        if not all(_key(row[f]) for f in ("name", "program", "batch")):
            _issue(issues, "invalid_target", row=num)
            continue
        key = row["name"]
        if key == GROUP or key.startswith("New " + GROUP) or any(c in key for c in "<>"):
            _issue(issues, "invalid_target_name", row=num, target=key)
            continue
        if key.casefold() in folded_names:
            _issue(issues, "duplicate_target_name", target=key)
            continue
        dst[key] = row
        folded_names.add(key.casefold())
    if not dst:
        _issue(issues, "targets_required")

    def decisions(raw, section, identity, required, optional, limit):
        parsed = {}
        for num, row in _records(raw, required, optional, limit, section, issues):
            key = row[identity]
            target = row["target"]
            ignore = row.get("ignore", False)
            archived = row.get("include_disabled", False)
            reason_required = section == "exceptions" or target is None or archived
            if (not _key(key) or (target is not None and not _key(target))
                    or (reason_required and not _reason(row.get("reason")))
                    or ("reason" in row and not _reason(row["reason"]))
                    or not isinstance(ignore, bool) or not isinstance(archived, bool)
                    or (ignore and (target is not None or archived))
                    or (section == "new_students" and target is None)):
                _issue(issues, "invalid_decision", section=section, row=num)
                continue
            if key in parsed:
                _issue(issues, "duplicate_decision", section=section, record=key)
                continue
            if target is not None and target not in dst:
                _issue(issues, "unknown_target", section=section, record=key, target=target)
            parsed[key] = row
        return parsed

    route_map = decisions(routes, "routes", "source", {"source", "target"}, {"reason", "ignore", "include_disabled"}, MAX_GROUPS)
    overrides = decisions(exceptions, "exceptions", "student", {"student", "target", "reason"}, set(), MAX_STUDENTS)
    newcomers = decisions(new_students, "new_students", "student", {"student", "target"}, set(), MAX_STUDENTS)
    return dst, route_map, overrides, newcomers, issues


def _schema():
    group = frappe.get_meta(GROUP, cached=False)
    child = frappe.get_meta(CHILD, cached=False)
    required = {
        "student_group_name": ("Data", None), "academic_year": ("Link", "Academic Year"),
        "group_based_on": ("Select", None), "program": ("Link", "Program"),
        "batch": ("Link", "Student Batch Name"), "students": ("Table", CHILD),
    }
    child_required = {"student": ("Link", "Student"), "active": ("Check", None)}
    for meta, expected in ((group, required), (child, child_required)):
        for field, (typ, options) in expected.items():
            df = meta.get_field(field)
            if not df or df.fieldtype != typ or (options and df.options != options):
                return False
        # Local additions may require extra information: don't invent it.
        if any((cint(df.reqd) or df.get("mandatory_depends_on")) and df.fieldname not in expected
               for df in meta.fields):
            return False
    # These omitted columns have no nonempty standard default. Local values
    # could silently close a new group, attach a different term/course, assign
    # a class teacher, or impose a capacity not selected in the plan.
    example = frappe.new_doc(GROUP)  # unsaved, as the native Data Import creates one
    for field in ("max_strength", "disabled", "academic_term", "course", "student_category",
                  "custom_otkrytie_class_teacher"):
        df = group.get_field(field)
        empty = (None, "", "0", 0) if field in {"max_strength", "disabled"} else (None, "")
        if df and (df.default not in empty or example.get(field) not in empty):
            return False
    if example.get("instructors") or example.get("students"):
        return False
    return (bool(cint(group.allow_import)) and group.autoname == "field:student_group_name"
            and "Batch" in (group.get_field("group_based_on").options or "").splitlines())


def _year(name):
    value = frappe.db.get_value("Academic Year", name, ["name", "year_start_date", "year_end_date"], as_dict=True)
    if not value or value["name"] != name:
        return None
    try:
        start, end = (date.fromisoformat(str(value[k])) for k in ("year_start_date", "year_end_date"))
    except (TypeError, ValueError):
        return None
    return (start, end) if start <= end else None


def _groups(year):
    return frappe.get_all(GROUP, filters={"academic_year": year},
                          fields=["name", "student_group_name", "academic_year", "group_based_on",
                                  "disabled", "program", "batch"],
                          order_by="name asc", limit_page_length=MAX_GROUPS + 1)


def _members(names):
    if not names:
        return []
    return frappe.get_all(CHILD, filters={"parent": ["in", names], "parenttype": GROUP, "parentfield": "students"},
                          fields=["name", "parent", "student", "idx", "active"],
                          order_by="parent asc, idx asc", limit_page_length=MAX_STUDENTS + 1)


def _exact(dt, ids):
    if not ids:
        return set()
    return set(frappe.get_all(dt, filters={"name": ["in", sorted(ids)]}, pluck="name"))


def _name_collisions(names, issues):
    # Compare candidate new names under the *same* collation as Student Group.name,
    # so two different Unicode spellings cannot collide only when imported.
    if frappe.db.db_type != "mariadb":
        _issue(issues, "unsupported_name_collation")
        return
    rows = frappe.db.sql(
        "SELECT COLLATION_NAME FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND COLUMN_NAME=%s", (f"tab{GROUP}", "name"))
    collation = rows[0][0] if len(rows) == 1 else None
    if not collation or not re.fullmatch(r"utf8mb4_[a-zA-Z0-9_]+", collation):
        _issue(issues, "unsupported_name_collation")
        return
    values = list(names)
    seen = {}
    for offset in range(0, len(values), 100):
        chunk = values[offset:offset + 100]
        # Only the validated DB collation identifier enters SQL; all names are bound values.
        one = f"WEIGHT_STRING(CONVERT(%s USING utf8mb4) COLLATE {collation})"
        weights, = frappe.db.sql("SELECT " + ", ".join([one] * len(chunk)), tuple(chunk))
        for name, weight in zip(chunk, weights):
            weight = bytes(weight) if isinstance(weight, (bytearray, memoryview)) else weight
            if weight in seen:
                _issue(issues, "duplicate_target_name", target=name, other_target=seen[weight])
            else:
                seen[weight] = name


def _snapshot(source_year, target_year, dst, issues, *, verifying=False):
    start, end = _year(source_year), _year(target_year)
    if start is None or end is None or start[1] >= end[0]:
        _issue(issues, "years_missing_or_overlap")
        return None
    if (cint(frappe.db.get_single_value("Education Settings", "validate_batch", cache=False))
            or cint(frappe.defaults.get_defaults().get("validate_batch"))):
        _issue(issues, "batch_validation_enabled")
        return None
    if not _schema():
        _issue(issues, "unsupported_form")
        return None
    _name_collisions(dst, issues)
    prev, next_ = _groups(source_year), _groups(target_year)
    if len(prev) > MAX_GROUPS or len(next_) > MAX_GROUPS:
        _issue(issues, "group_limit")
        return None
    old_groups = sorted(r["name"] for r in prev if r["group_based_on"] == "Batch")
    next_groups = {r["name"]: r for r in next_ if r["group_based_on"] == "Batch"}
    old, new = _members(old_groups), _members(sorted(next_groups))
    if len(old) > MAX_STUDENTS or len(new) > MAX_STUDENTS:
        _issue(issues, "membership_limit")
        return None
    programs = _exact("Program", {r["program"] for r in dst.values()})
    batches = _exact("Student Batch Name", {r["batch"] for r in dst.values()})
    for name, target in dst.items():
        if target["program"] not in programs:
            _issue(issues, "unknown_program", target=name, program=target["program"])
        if target["batch"] not in batches:
            _issue(issues, "unknown_batch", target=name, batch=target["batch"])
        if not verifying:
            existing = frappe.db.get_value(GROUP, name, "name")
            if existing:
                _issue(issues, "target_exists", target=name, existing=existing)
    disabled_groups = {r["name"] for r in prev if r["group_based_on"] == "Batch" and cint(r["disabled"])}
    return old_groups, next_groups, old, new, len(prev) - len(old_groups), disabled_groups, end


def _plan(source_year, target_year, dst, routes, overrides, newcomers, snap, students, issues, include_csv,
          expected_hash=None):
    old_groups, next_groups, old, existing, other_count, disabled_groups, year_bounds = snap
    old_set = set(old_groups)
    for name in sorted(old_set - routes.keys()):
        _issue(issues, "missing_source_route", group=name)
    for name in sorted(routes.keys() - old_set):
        _issue(issues, "unknown_source_group", group=name)
    # Source membership comes from native rows, not a second registry.
    by_group = defaultdict(list)
    seen_old = set()
    for row in old:
        student, group = row["student"], row["parent"]
        if group not in old_set or not _key(student) or cint(row["idx"]) <= 0:
            _issue(issues, "invalid_source_membership", group=group, row=row["name"])
            continue
        seen_old.add(student)
        by_group[group].append(row)
    existing_by_student = defaultdict(list)
    # MariaDB may match a different spelling under its collation. Only use
    # exact stored IDs as Python keys, including pupils outside this plan.
    next_set = set(next_groups)
    missing = {r["student"] for r in existing if _key(r["student"])} - students.keys()
    known = students.keys() | _exact("Student", missing)
    for row in existing:
        if row["parent"] not in next_set or not _key(row["student"]) or row["student"] not in known:
            _issue(issues, "invalid_target_membership", group=row["parent"], row=row["name"])
            continue
        if expected_hash is None:
            existing_by_student[row["student"]].append(row["parent"])

    placements = {n: [] for n in dst}
    used = {}
    stats = []
    excluded = []
    decisions = []
    applied = set()
    warnings = []

    def eligible(sid, target, group=None):
        info = students.get(sid)
        if info is None:
            _issue(issues, "unknown_student", student=sid, group=group, target=target)
            return False
        if not cint(info["enabled"]):
            _issue(issues, "disabled_student", student=sid, group=group, target=target)
            return False
        try:
            joined, left = (date.fromisoformat(str(info[k])) if info[k] else None
                            for k in ("joining_date", "date_of_leaving"))
        except ValueError:
            _issue(issues, "invalid_student_dates", student=sid, target=target)
            return False
        if ((joined and joined > year_bounds[1]) or (left and left < year_bounds[0])
                or (joined and left and joined > left)):
            _issue(issues, "student_dates_outside_target_year", student=sid, target=target)
            return False
        if joined is None:
            warnings.append({"code": "joining_date_missing", "student": sid})
        return True

    for group in old_groups:
        route = routes.get(group)
        if route is None:
            continue
        rows = by_group[group]
        counts = Counter()
        archived = group in disabled_groups
        if archived and route["target"] is not None and not route.get("include_disabled"):
            _issue(issues, "disabled_source_requires_decision", group=group)
        if len({r["idx"] for r in rows}) != len(rows):
            _issue(issues, "ambiguous_source_order", group=group)
        for row in rows:
            sid = row["student"]
            if route.get("ignore"):
                counts["ignored"] += 1
                continue
            if sid in used:
                _issue(issues, "duplicate_source_student", student=sid, group=group, other_group=used[sid])
                continue
            used[sid] = group
            override = overrides.get(sid)
            target = override["target"] if override else route["target"]
            if override:
                applied.add(sid)
                decisions.append({"student": sid, "source": group, "target": target, "reason": override["reason"]})
            if sid not in students:
                _issue(issues, "unknown_student", group=group, student=sid)
                continue
            if target is None:
                counts["excluded"] += 1
                excluded.append({"student": sid, "source": group,
                                 "reason": (override or route)["reason"]})
                continue
            if archived and not route.get("include_disabled"):
                _issue(issues, "disabled_source_requires_decision", group=group, student=sid)
                continue
            if not eligible(sid, target, group):
                continue
            if not cint(row["active"]) and not override:
                _issue(issues, "inactive_source_requires_decision", group=group, student=sid)
                continue
            if sid in existing_by_student:
                _issue(issues, "already_in_target_year", student=sid, target=target,
                       groups=sorted(set(existing_by_student[sid])))
                continue
            if target not in placements:
                continue  # already reported by _parse
            placements[target].append(sid)
            counts["moved" if target == route["target"] else "redirected"] += 1
        stats.append({"source": group, "target": route["target"], "members": len(rows),
                      "ignored": bool(route.get("ignore")), "disabled_source": archived, "reason": route.get("reason", ""),
                      **{k: counts[k] for k in ("moved", "redirected", "excluded")},
                      "ignored_members": counts["ignored"]})
    for sid in sorted(overrides.keys() - applied):
        _issue(issues, "exception_not_in_planned_source", student=sid)
    for sid, decision in newcomers.items():
        target = decision["target"]
        if sid in seen_old:
            _issue(issues, "new_student_already_in_source", student=sid)
            continue
        if not eligible(sid, target):
            continue
        if sid in existing_by_student:
            _issue(issues, "already_in_target_year", student=sid, target=target,
                   groups=sorted(set(existing_by_student[sid])))
            continue
        if target in placements:
            placements[target].append(sid)
            decisions.append({"student": sid, "source": None, "target": target, "reason": "new_student"})
    # Frappe treats a leading apostrophe before a formula trigger as an
    # escape. Only IDs actually exported must survive the native CSV reader.
    if unescape_formula_injection(target_year) != target_year:
        _issue(issues, "csv_id_changed", field="academic_year")
    for name, members in placements.items():
        for field, value in dst[name].items():
            if unescape_formula_injection(value) != value:
                _issue(issues, "csv_id_changed", target=name, field=field)
        for sid in members:
            if unescape_formula_injection(sid) != sid:
                _issue(issues, "csv_id_changed", target=name, field="student", student=sid)
        if not members:
            _issue(issues, "empty_target", target=name)
        if len(members) != len(set(members)):
            _issue(issues, "duplicate_target_student", target=name)
    report = {
        "status": "blocked" if issues else "ready",
        "issues": issues, "warnings": warnings, "source_year": source_year, "target_year": target_year,
        "source_batch_groups": len(old_groups), "other_source_groups": other_count,
        "routes": stats, "excluded": excluded, "decisions": decisions,
        "targets": [{"name": name, "program": row["program"], "batch": row["batch"],
                     "members": len(placements[name])} for name, row in dst.items()],
        "existing_target_year_batch_groups": len(next_groups),
    }
    if issues or (not include_csv and expected_hash is None):
        return report
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\r\n")
    writer.writerow(HEADERS)
    for name, target in dst.items():
        for i, sid in enumerate(placements[name]):
            main = ("", name, target_year, "Batch", target["program"], target["batch"]) if i == 0 else ("",) * 6
            writer.writerow((*main, sid, 1))
    content = stream.getvalue()
    digest = sha256(content.encode("utf-8")).hexdigest()
    if expected_hash is not None:
        if expected_hash != digest:
            return {"status": "blocked", "issues": [{"code": "plan_changed"}]}
        return _compare_rosters(target_year, dst, placements, next_groups, existing)
    report.update(csv=content, csv_sha256=digest)
    return report


def _compare_rosters(year, dst, placements, groups, rows):
    issues = []
    actual = defaultdict(Counter)
    assigned = {sid: name for name, members in placements.items() for sid in members}
    for row in rows:
        group, sid = row["parent"], row["student"]
        if group not in dst:
            if sid in assigned:
                _issue(issues, "other_target_group", target=assigned[sid], student=sid, group=group)
            continue
        actual[group][sid] += 1
        if not cint(row["active"]):
            _issue(issues, "inactive_target_student", target=group, student=sid)
    summary = []
    for name, members in placements.items():
        found = actual[name]
        summary.append({"name": name, "expected": len(members), "actual": sum(found.values())})
        if name not in groups:
            _issue(issues, "missing_target_group", target=name)
            continue
        group = groups[name]
        expected = {"student_group_name": name, "academic_year": year,
                    "program": dst[name]["program"], "batch": dst[name]["batch"]}
        fields = [k for k, v in expected.items() if group[k] != v]
        if cint(group["disabled"]):
            fields.append("disabled")
        if fields:
            _issue(issues, "target_fields_changed", target=name, fields=fields)
        for sid in sorted(set(members) - found.keys()):
            _issue(issues, "missing_target_student", target=name, student=sid)
        for sid in sorted(found.keys() - set(members)):
            _issue(issues, "unexpected_target_student", target=name, student=sid)
        for sid, count in found.items():
            if count > 1:
                _issue(issues, "duplicate_target_student", target=name, student=sid, count=count)
    return {"status": "mismatch" if issues else "matched", "target_year": year, "targets": summary,
            "issues": issues}


def _run(source_year, target_year, targets, routes, exceptions, new_students, include_csv, expected_hash=None):
    dst, routes, overrides, newcomers, issues = _parse(
        source_year, target_year, targets, routes,
        [] if exceptions is None else exceptions, [] if new_students is None else new_students, include_csv)
    if issues:
        return {"status": "blocked", "issues": issues}
    snap = _snapshot(source_year, target_year, dst, issues, verifying=expected_hash is not None)
    if snap is None:
        return {"status": "blocked", "issues": issues}
    ids = {r["student"] for r in snap[2] if _key(r["student"])} | newcomers.keys()
    if len(ids) > MAX_STUDENTS:
        return {"status": "blocked", "issues": [{"code": "membership_limit"}]}
    students = {r["name"]: r for r in frappe.get_all(
        "Student", filters={"name": ["in", sorted(ids)]},
        fields=["name", "enabled", "joining_date", "date_of_leaving"])} if ids else {}
    return _plan(source_year, target_year, dst, routes, overrides, newcomers, snap, students, issues,
                 include_csv, expected_hash)


def plan_year_move(source_year, target_year, targets, routes, exceptions=None, new_students=None, include_csv=False):
    """Administrator's read-only batch plan. Pass explicit native IDs in JSON."""
    _baseline()
    return _run(source_year, target_year, targets, routes, exceptions, new_students, include_csv)


def verify_year_move(source_year, target_year, targets, routes, csv_sha256, exceptions=None, new_students=None):
    """Compare current Batch groups to the previously exported plan, never emit another CSV."""
    _baseline()
    if not isinstance(csv_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", csv_sha256):
        return {"status": "blocked", "issues": [{"code": "invalid_csv_sha256"}]}
    return _run(source_year, target_year, targets, routes, exceptions, new_students, False, csv_sha256)

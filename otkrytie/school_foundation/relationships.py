"""Native people/class relationships, explicitly opt-in. No custom web APIs."""
import frappe

from .education import MODULE, _baseline, _match, _stop, _write_guard
from .education_restricted import COMMON, PERM, NOT_PUBLIC, _physical, _state as _register_state

GROUP = "Student Group"
TEACHER = "custom_otkrytie_class_teacher"
REGISTER = "Otkrytie Guardian Employee Link"
HOOK = "otkrytie.school_foundation.relationships.check_class_teacher"
TEACHER_FIELD = {
    "dt": GROUP, "fieldname": TEACHER, "label": "Class Teacher", "fieldtype": "Link",
    "options": "Employee", "insert_after": "batch", "module": MODULE,
    "reqd": 0, "unique": 0, "no_copy": 1, "print_hide": 1, "in_global_search": 0,
    "in_list_view": 0, "in_standard_filter": 0, "permlevel": 0, "hidden": 0,
    "read_only": 0, "ignore_user_permissions": 0, "is_virtual": 0,
}
FIELDS = {GROUP: (TEACHER_FIELD,)}
SCHEMA = {
    REGISTER: (
        {**NOT_PUBLIC, "fieldname": "guardian", "label": "Guardian", "fieldtype": "Link",
         "options": "Guardian", "unique": 1, "set_only_once": 1, "in_list_view": 1},
        # Guardian → one confirmed Employee record. We never auto-merge Guardian
        # duplicates, or assume that one existing Employee has only one Guardian ID.
        {**NOT_PUBLIC, "fieldname": "employee", "label": "Employee", "fieldtype": "Link",
         "options": "Employee", "unique": 0},
    ),
}


def _check_hook():
    if HOOK not in frappe.get_hooks("doc_events", {}).get(GROUP, {}).get("before_validate", []):
        _stop("Class teacher server guard is not installed.")


def _teacher_row():
    return frappe.db.get_value("Custom Field", {"dt": GROUP, "fieldname": TEACHER},
                              list(TEACHER_FIELD), as_dict=True)


def _physical_columns():
    if frappe.db.db_type != "mariadb":
        _stop("School intake has not been checked against this database engine.")
    return frappe.db.sql(
        "SELECT COLUMN_TYPE FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() "
        "AND TABLE_NAME=%s AND COLUMN_NAME=%s", ("tab" + GROUP, TEACHER)
    )


def _teacher_state():
    _check_hook()
    meta = frappe.get_meta(GROUP, cached=False)
    if (not meta.get_field("batch") or meta.get_field("batch").options != "Student Batch Name"
            or not meta.get_field("academic_year") or
            meta.get_field("academic_year").options != "Academic Year"):
        _stop("Class group metadata differs from the checked baseline.")
    labels = {"class teacher", "class leader", "homeroom teacher", "class supervisor",
              "классный руководитель", "руководитель класса"}
    for df in meta.fields:
        if df.fieldname == TEACHER:
            continue
        if (df.get("options") == "Employee" or (df.get("label") or "").strip().casefold() in labels
                or TEACHER in (df.get("fetch_from") or "").split(".")):
            _stop("A class teacher field or dependent field already exists. Review it first.")
    # A dangling setter or an orphan physical column can resurrect a foreign
    # field/value, so reject either even if the metadata row was deleted.
    if frappe.db.exists("Property Setter", {"doc_type": GROUP, "field_name": TEACHER}):
        _stop("Class teacher customization conflicts with this version. No change made.")
    field = meta.get_field(TEACHER)
    row = _teacher_row()
    columns = _physical_columns()
    if not row and not field and not columns:
        return "available"
    if (not row or not field or not columns or not _match(row, TEACHER_FIELD)
            or not columns[0][0].lower().startswith("varchar(")
            or frappe.db.get_column_index("tab" + GROUP, TEACHER, unique=True)):
        _stop("Class teacher customization conflicts with this version. No change made.")
    # Relevant unanticipated metadata properties are unsafe even if the fields
    # in TEACHER_FIELD agree. No auto-fetch or default HR data into Group.
    if any(field.get(k) for k in ("fetch_from", "default", "mandatory_depends_on", "depends_on",
                                  "set_only_once", "not_nullable", "is_virtual", "read_only_depends_on",
                                  "link_filters", "mask")):
        _stop("Class teacher customization conflicts with this version. No change made.")
    return "already_present"


def _guardian_state():
    # Don't duplicate a pre-existing role link even if owned by another solution.
    for df in frappe.get_meta("Guardian", cached=False).fields:
        if (df.get("options") == "Employee"
                or (df.get("label") or "").strip().casefold() in
                {"school employee", "related employee", "staff member", "сотрудник организации",
                 "сотрудник школы", "связанный сотрудник"}):
            _stop("A guardian employee field already exists. Review it instead of duplicating it.")
    for df in frappe.get_meta("Employee", cached=False).fields:
        if df.get("options") == "Guardian":
            _stop("A guardian employee field already exists. Review it instead of duplicating it.")
    # Also catch a preexisting independent two-link register with a different
    # name. Query only schema definitions, never Student/Employee/Guardian rows.
    by_dt = {}
    for dt, parent_field in (("DocField", "parent"), ("Custom Field", "dt")):
        for df in frappe.get_all(dt, filters={"fieldtype": "Link",
                 "options": ["in", ["Employee", "Guardian"]]}, fields=[parent_field, "options"]):
            by_dt.setdefault(df.get(parent_field), set()).add(df.get("options"))
    if any(dt != REGISTER and targets == {"Employee", "Guardian"} for dt, targets in by_dt.items()):
        _stop("A guardian employee link register already exists. Review it instead of duplicating it.")
    # Never show HR relationship on the generally readable Guardian or Employee.
    return _register_state(REGISTER, SCHEMA)


def relationships_plan():
    _baseline()
    return {"class_teacher": _teacher_state(), "guardian_employee_link": _guardian_state(),
            "guardian_link_scope": "built-in Administrator only",
            "class_teacher_scope": "existing Student Group readers",
            "permission_grants": 0, "records_seeded": 0}


def enable_relationships(confirm=None):
    """Preflight BOTH schemas before DDL; no staff/guardian data or grants written."""
    _baseline()
    _write_guard(confirm)
    plan = relationships_plan()
    if plan["class_teacher"] == "available":
        frappe.get_doc({"doctype": "Custom Field", **TEACHER_FIELD}).insert()
        frappe.clear_cache(doctype=GROUP)
    if plan["guardian_employee_link"] == "available":
        frappe.get_doc({"doctype": "DocType", "name": REGISTER, **COMMON,
                        "fields": [dict(spec) for spec in SCHEMA[REGISTER]],
                        "permissions": [dict(PERM)], "links": []}).insert()
        frappe.clear_cache(doctype=REGISTER)
    return relationships_plan()


def check_class_teacher(doc, method=None):
    """Don't allow REST/Data Import to assign an Employee invisible to the writer.

    Native validation proves existence, not Employee authorization. Unchanged
    links allow a secretary to edit the class roster without a new HR role.
    """
    if not doc.meta.has_field(TEACHER):
        return
    row = _teacher_row()
    if not row or row.module != MODULE:
        return  # Never claim a foreign customization.
    if not _match(row, TEACHER_FIELD):
        _stop("Class teacher customization conflicts with this version. No change made.")
    old = doc.get_doc_before_save()
    before = (old.get(TEACHER) or None) if old else None
    after = doc.get(TEACHER) or None
    if before == after:
        return
    # Clear requires the same authority on the previously assigned employee.
    # Permission check is document-level, including native User Permissions.
    for employee in (before, after):
        if employee and not (frappe.has_permission("Employee", "select", doc=employee)
                             or frappe.has_permission("Employee", "read", doc=employee)):
            frappe.throw(frappe._("Selecting or clearing a class teacher requires access to the referenced employee."),
                         frappe.PermissionError)
    # No hook creates an Instructor, copies HR data, or infers a person by name.


def before_uninstall():
    # Native uninstall deletes linked app metadata. Preserve populated links.
    row = _teacher_row()
    if row and row.module == MODULE and _physical_columns() and frappe.db.exists(GROUP, {TEACHER: ["is", "set"]}):
        _stop("Class teacher links exist. Preserve them before removing this application.")
    if (frappe.db.get_value("DocType", REGISTER, "module") == MODULE
            and _physical(REGISTER) and frappe.db.exists(REGISTER, {})):
        _stop("Guardian employee links exist. Preserve them before removing this application.")

"""Explicit, local-only onboarding tools. No hook installs metadata or writes settings.

Use separate calls for the two independent opt-ins. The Property Setter only
changes requiredness; it does not touch the upstream unique index or data.
"""
from importlib import import_module

import frappe
from frappe.utils import cint, validate_email_address

MODULE = "Otkrytie"
EMAIL = "student_email_id"
SETTER = "Student-student_email_id-reqd"
DEPT = "custom_otkrytie_department"
ENROLL = "Program Enrollment"
PREFIX = "otkrytie.school_foundation.education."
PINS = {"frappe": "16.67.1", "erpnext": "16.64.0", "education": "16.0.1", "hrms": "16.61.0"}
SETTER_FILTER = {"doc_type": "Student", "field_name": EMAIL, "property": "reqd"}
SETTER_VALUES = {**SETTER_FILTER, "doctype_or_field": "DocField", "module": MODULE,
                 "property_type": "Check", "value": "0", "is_system_generated": 1}
DEPT_VALUES = {"dt": ENROLL, "fieldname": DEPT, "fieldtype": "Link", "options": "Department",
               "label": "Enrollment Department", "insert_after": "program", "module": MODULE,
               "reqd": 0, "unique": 0, "allow_on_submit": 0, "no_copy": 1,
               "print_hide": 1, "in_global_search": 0, "in_list_view": 0, "permlevel": 0,
               "hidden": 0, "read_only": 0, "ignore_user_permissions": 0, "is_virtual": 0}


FIELDS = {ENROLL: (DEPT_VALUES,)}


def _stop(message):
    # Static diagnostics only: never interpolate student, email, or record values.
    frappe.throw(frappe._(message))


def _admin():
    if frappe.session.user != "Administrator":
        frappe.throw(frappe._("Administrator required."), frappe.PermissionError)


def _baseline():
    _admin()
    installed = set(frappe.get_installed_apps())
    if not set(PINS).union({"otkrytie"}).issubset(installed):
        _stop("School intake requires all pinned apps on this site.")
    if any(import_module(app).__version__ != version for app, version in PINS.items()):
        _stop("School intake has not been checked against this stack version.")


def _write_guard(confirm):
    if confirm != "APPLY" or not cint(frappe.conf.get("maintenance_mode")):
        _stop("Use maintenance mode and explicit APPLY to change school intake metadata.")


def _match(row, expected):
    return all(str(row.get(k)) == str(v) for k, v in expected.items())


def _setter():
    # Direct, uncached read. A foreign conventionally named setter is not ours.
    return frappe.db.get_value("Property Setter", SETTER, list(SETTER_VALUES), as_dict=True)


def _our_mode():
    row = _setter()
    if not row or row.module != MODULE:
        return False
    if not _match(row, SETTER_VALUES):
        _stop("School email configuration was modified. Review it before saving.")
    return True


def _skip_enabled():
    return cint(frappe.db.get_single_value("Education Settings", "user_creation_skip", cache=False)) == 1


def _check_hooks():
    hooks = frappe.get_hooks("doc_events", {})
    for dt, func in (("Student", "check_student"), ("Education Settings", "check_settings")):
        if PREFIX + func not in hooks.get(dt, {}).get("before_validate", []):
            _stop("School intake server guards are not installed.")


def check_student(doc, method=None):
    """Runs before upstream Student.validate, for Desk AND Data Import/API."""
    if not _our_mode():
        return
    if not _skip_enabled():
        _stop("Enable Skip User creation for new Student before saving students.")
    value = doc.get(EMAIL)
    if value is None or (isinstance(value, str) and not value.strip()):
        doc.set(EMAIL, None)
        return
    # Do not enable lists, display-name wrappers or email addresses with embedded
    # whitespace. Do not silently discard invalid values or disclose them in errors.
    if not isinstance(value, str):
        _stop("Enter one personal student email address or leave it blank.")
    value = value.strip()
    if any(c.isspace() or c in ",;<>" for c in value) or validate_email_address(value) != value:
        _stop("Enter one personal student email address or leave it blank.")
    # Education also looks up students by login email. Only compare contacts
    # visible to this operator, including unsaved changes to the family table.
    guardians = {row.get("guardian") for row in doc.get("guardians") or [] if row.get("guardian")}
    if guardians:
        contacts = frappe.get_list("Guardian", filters={"name": ["in", sorted(guardians)]},
                                   fields=["email_address"], limit=len(guardians))
        if any((row.get("email_address") or "").strip().casefold() == value.casefold() for row in contacts):
            _stop("This is a guardian's email. Enter the student's own address or leave it blank.")
    doc.set(EMAIL, value)


def check_settings(doc, method=None):
    if not cint(doc.get("user_creation_skip")) and _our_mode():
        _stop("Disable internal school email mode before enabling student portal account creation.")


def before_uninstall():
    if _our_mode():
        _stop("Disable internal school email mode before removing its server guards.")
    from .education_restricted import guard_register_removal
    guard_register_removal()


def _email_state():
    _check_hooks()
    # A setter on the target field could change schema, permissions, defaults,
    # unique semantics or requiredness. Never replace it or adopt it silently.
    field = frappe.get_meta("Student", cached=False).get_field(EMAIL)
    setters = frappe.get_all("Property Setter", filters={"doc_type": "Student", "field_name": EMAIL},
                             pluck="name")
    own = _our_mode()
    if (sorted(setters) != ([SETTER] if own else []) or not field or
        field.fieldtype != "Data" or not cint(field.unique) or
        cint(field.reqd) != int(not own) or field.get("not_nullable") or
        field.get("default") or field.get("mandatory_depends_on") or
        field.get("read_only") or field.get("hidden") or field.get("is_virtual") or
        field.get("options") not in ("", None)):
        _stop("Student email metadata conflicts with school intake. No change made.")
    if frappe.db.db_type != "mariadb" or not frappe.db.get_column_index("tabStudent", EMAIL, unique=True):
        _stop("The checked MariaDB unique student email index is missing.")
    nullable = frappe.db.sql(
        "SELECT IS_NULLABLE FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() "
        "AND TABLE_NAME='tabStudent' AND COLUMN_NAME='student_email_id'"
    )
    if not nullable or nullable[0][0] != "YES":
        _stop("Student email must be a nullable column for internal intake.")
    return own


def email_plan():
    _baseline()
    own = _email_state()
    return {"mode": "active" if own else "not_enabled", "skip_user_creation": _skip_enabled(),
            "email_unique": True, "customer_created_or_updated": True}


def enable_email_mode(confirm=None):
    _baseline()
    _write_guard(confirm)
    own = _email_state()
    if not _skip_enabled():
        _stop("First enable Skip User creation for new Student in Education Settings.")
    if not own:
        # No make_property_setter helper: it ignores permissions and replaces a setter.
        # Operator must quiesce all metadata changes (including other Bench jobs).
        # Native Property Setter.validate also replaces matches, so absence is checked above.
        doc = frappe.get_doc({"doctype": "Property Setter", **SETTER_VALUES})
        doc.flags.validate_fields_for_doctype = True
        doc.insert()
        frappe.clear_cache(doctype="Student")
    return email_plan()


def disable_email_mode(confirm=None):
    _baseline()
    _write_guard(confirm)
    if _email_state():
        # Existing internal students must remain editable without fabricated values.
        if frappe.db.exists("Student", {EMAIL: ["is", "not set"]}):
            _stop("Some students have no email. Keep internal mode or agree a transition first.")
        frappe.get_doc("Property Setter", SETTER).delete()
        frappe.clear_cache(doctype="Student")
    return email_plan()


def _dept_state():
    meta = frappe.get_meta(ENROLL, cached=False)
    if not meta.get_field("program") or meta.get_field("program").options != "Program":
        _stop("Program Enrollment metadata differs from the checked baseline.")
    wanted_labels = {"enrollment department", "school subdivision", "school division", "subdivision",
                     "department", "подразделение", "учебное подразделение", "подразделение зачисления"}
    for field in meta.fields:
        if field.fieldname != DEPT and (field.get("options") == "Department" or
                                        (field.get("label") or "").strip().casefold() in wanted_labels):
            _stop("An enrollment subdivision field already exists. Review it instead of duplicating it.")
    field = meta.get_field(DEPT)
    row = frappe.db.get_value("Custom Field", {"dt": ENROLL, "fieldname": DEPT},
                              list(DEPT_VALUES), as_dict=True)
    # Custom Field deletion can leave the physical MariaDB column (and its
    # values) behind. Fresh metadata must never resurrect those old records.
    if frappe.db.db_type != "mariadb":
        _stop("School intake has not been checked against this database engine.")
    columns = frappe.db.sql(
        "SELECT COLUMN_TYPE FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() "
        "AND TABLE_NAME=%s AND COLUMN_NAME=%s", ("tab" + ENROLL, DEPT)
    )
    if not row and not field:
        if columns:
            _stop("An old enrollment subdivision column remains. Review it before adding a field.")
        return False
    if not columns or not columns[0][0].lower().startswith("varchar("):
        _stop("The enrollment subdivision column differs from the checked schema.")
    if (not row or not field or not _match(row, DEPT_VALUES) or
        frappe.db.exists("Property Setter", {"doc_type": ENROLL, "field_name": DEPT})):
        _stop("An enrollment subdivision customization conflicts with this version. No change made.")
    return True


def department_plan():
    _baseline()
    return {"enrollment_department": "already_present" if _dept_state() else "available",
            "source": "Department", "permission_grants": 0, "records_seeded": 0}


def enable_department_field(confirm=None):
    _baseline()
    _write_guard(confirm)
    if not _dept_state():
        frappe.get_doc({"doctype": "Custom Field", **DEPT_VALUES}).insert()
        frappe.clear_cache(doctype=ENROLL)
    return department_plan()

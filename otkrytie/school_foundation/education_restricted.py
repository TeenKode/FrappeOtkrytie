"""Explicitly created, independent Frappe registers for administrative references.

No extra fields on broadly readable Student / Program Enrollment. No new role,
role assignments, print templates or permissions. Nothing is run on migrate.
Metadata only, except for the explicit existence-only uninstall safety guard.
"""
import frappe
from .education import _baseline, _stop, _write_guard

MODULE = "Otkrytie"
FILE = "Otkrytie Student File"
ORDER = "Otkrytie Enrollment Order"
COMMON = {"module": MODULE, "custom": 1, "autoname": "UUID", "allow_import": 1,
          "allow_rename": 0, "allow_copy": 0, "track_changes": 0, "track_views": 0,
          "show_name_in_global_search": 0, "allow_guest_to_view": 0, "is_submittable": 0,
          "is_virtual": 0, "istable": 0, "issingle": 0, "has_web_view": 0,
          "quick_entry": 0, "hide_toolbar": 1}
# Frappe inserts a permissive System Manager row on an empty permissions list.
# A nonempty explicit row for the built-in Administrator role prevents that.
# get_roles filters this automatic role from every other principal.
PERM = {"role": "Administrator", "read": 1, "permlevel": 0, "if_owner": 0,
        **{k: 0 for k in ("select","report","write","create","delete","email","export",
                          "import","share","print","submit","cancel","amend")}}
NOT_PUBLIC = {"reqd": 1, "no_copy": 1, "in_global_search": 0, "in_list_view": 0,
              "print_hide": 1, "in_standard_filter": 0, "permlevel": 0, "is_virtual": 0}
# The entire record is optional. An intentionally created register entry must
# identify the person/enrollment and the source reference; keep numbers as text.
SCHEMA = {
    FILE: (
        {**NOT_PUBLIC, "fieldname": "student", "label": "Student", "fieldtype": "Link",
         "options": "Student", "in_list_view": 1, "unique": 1, "set_only_once": 1},
        {**NOT_PUBLIC, "fieldname": "file_number", "label": "Student Personal File Number",
         "fieldtype": "Data"},
    ),
    ORDER: (
        {**NOT_PUBLIC, "fieldname": "program_enrollment", "label": "Program Enrollment",
         "fieldtype": "Link", "options": "Program Enrollment", "in_list_view": 1, "unique": 1, "set_only_once": 1},
        {**NOT_PUBLIC, "fieldname": "order_number", "label": "Enrollment Order Number",
         "fieldtype": "Data"},
        {**NOT_PUBLIC, "fieldname": "order_date", "label": "Enrollment Order Date", "fieldtype": "Date"},
    ),
}


def _same(row, expected):
    return all((int(row.get(k) or 0) == v if isinstance(v, int) else row.get(k) == v)
               for k, v in expected.items())


def _physical(dt):
    if frappe.db.db_type != "mariadb":
        _stop("School intake has not been checked against this database engine.")
    return bool(frappe.db.sql("SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() "
                              "AND TABLE_NAME=%s", ("tab"+dt,)))


def _state(dt, schema=SCHEMA):
    # No changes even to matching external metadata. Never adopt leftover tables
    # or recreate a name for which rights, shares or field overrides still exist.
    if any(frappe.db.exists(t, filt) for t, filt in (
        ("Custom DocPerm", {"parent": dt}), ("DocShare", {"share_doctype": dt}),
        ("Custom Field", {"dt": dt}), ("Property Setter", {"doc_type": dt}))):
        _stop("Register permissions, sharing or field overrides require a manual review.")
    present = frappe.db.exists("DocType", dt)
    if not present:
        if _physical(dt):
            _stop("An old register table remains. Do not recreate the register under this name.")
        return "available"
    doc = frappe.get_doc("DocType", dt)
    if (not _same(doc, COMMON) or len(doc.permissions) != 1 or
            not _same(doc.permissions[0], PERM) or doc.links or
            doc.get("title_field") or doc.get("search_fields") or
            len(doc.fields) != len(schema[dt]) or
            any(not _same(field, spec) for field, spec in zip(doc.fields, schema[dt])) or
            not _physical(dt) or not frappe.db.get_column_index(
                "tab"+dt, schema[dt][0]["fieldname"], unique=True)):
        _stop("An existing register differs from the admin-only school definition. No change made.")
    return "admin_only"


def restricted_plan():
    _baseline()
    return {"registers": {dt: _state(dt) for dt in SCHEMA},
            "role_grants": 0, "records_seeded": 0, "existing_register_values_read": 0}


def enable_registers(confirm=None):
    """Run only on a quiescent site with a verified backup; no real data written.

    MariaDB DDL can commit separately. Preflight BOTH before the first insert.
    A crash can leave one empty register; rerun after reviewing the read-only plan.
    Existing records, permission rows and foreign customizations are never rewritten.
    """
    _baseline()
    _write_guard(confirm)
    states = restricted_plan()["registers"]
    for dt, state in states.items():
        if state == "available":
            frappe.get_doc({"doctype": "DocType", "name": dt, **COMMON,
                            "fields": [dict(spec) for spec in SCHEMA[dt]],
                            "permissions": [dict(PERM)], "links": []}).insert()
            frappe.clear_cache(doctype=dt)
    return restricted_plan()


def guard_register_removal():
    """Native uninstall can delete module-linked metadata. Never erase populated registers."""
    for dt in SCHEMA:
        if frappe.db.exists("DocType", dt) and _physical(dt) and frappe.db.exists(dt, {}):
            _stop("A school register has records. Preserve them before removing this application.")

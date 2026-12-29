"""Optional link from an ERPNext asset location to its Education room."""
import frappe
from frappe.utils import cint

from .education import MODULE, _baseline, _match, _stop, _write_guard

ROOM = "custom_otkrytie_room"
FIELD = {
    "dt": "Location", "fieldname": ROOM, "label": "Teaching room", "fieldtype": "Link",
    "options": "Room", "insert_after": "parent_location", "module": MODULE,
    "unique": 1, "no_copy": 1, "print_hide": 1, "reqd": 0, "permlevel": 0,
    "hidden": 0, "read_only": 0, "in_global_search": 0, "in_list_view": 0,
    "ignore_user_permissions": 0, "is_virtual": 0,
}
CONFLICT = "Review the existing room and location configuration before enabling this link."


def _row():
    return frappe.db.get_value("Custom Field", {"dt": "Location", "fieldname": ROOM},
                               list(FIELD), as_dict=True)


def _column():
    return frappe.db.sql(
        "SELECT COLUMN_TYPE, IS_NULLABLE FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='tabLocation' AND COLUMN_NAME=%s", (ROOM,)
    )


def _check_alternatives():
    # A site may already have a direct link in either direction or a separate mapping.
    links = {}
    for dt, parent in (("DocField", "parent"), ("Custom Field", "dt")):
        for field in frappe.get_all(dt, fields=[parent, "fieldname", "options"],
                                    filters={"fieldtype": "Link", "options": ["in", ["Location", "Room"]]}):
            owner = field.get(parent)
            if owner == "Location" and field.fieldname == ROOM:
                continue
            links.setdefault(owner, set()).add(field.options)
            if links[owner] == {"Room", "Location"} or {owner, field.options} == {"Room", "Location"}:
                _stop(CONFLICT)


def rooms_plan():
    _baseline()
    hooks = frappe.get_hooks("doc_events", {}).get("Location", {})
    if (__name__ + ".check_room" not in hooks.get("before_validate", [])
            or any(__name__ + ".protect_link" not in hooks.get(event, [])
                   for event in ("before_rename", "on_trash"))
            or frappe.db.db_type != "mariadb"):
        _stop(CONFLICT)
    _check_alternatives()
    meta = frappe.get_meta("Location", cached=False)
    if (not meta.is_tree or not meta.track_changes or not meta.has_field("is_group")
            or not meta.has_field("parent_location") or meta.get_field("parent_location").options != "Location"
            or frappe.db.exists("Property Setter", {"doc_type": "Location", "field_name": ROOM})):
        _stop(CONFLICT)
    field, row, column = meta.get_field(ROOM), _row(), _column()
    if not field and not row and not column:
        state = "available"
    elif (field and row and column and _match(row, FIELD)
          and column[0][0].lower().startswith("varchar(") and column[0][1] == "YES"
          and frappe.db.get_column_index("tabLocation", ROOM, unique=True)
          and not any(field.get(k) for k in ("fetch_from", "default", "depends_on", "mandatory_depends_on",
                                             "read_only_depends_on", "set_only_once", "link_filters"))):
        state = "already_present"
    else:
        _stop(CONFLICT)
    return {"location_room": state, "permission_grants": 0, "records_seeded": 0}


def enable_rooms(confirm=None):
    """Bench only. No changes to existing locations, rooms, inventory or roles."""
    plan = rooms_plan()
    _write_guard(confirm)
    if plan["location_room"] == "available":
        frappe.get_doc({"doctype": "Custom Field", **FIELD}).insert()
        frappe.clear_cache(doctype="Location")
        return rooms_plan()
    return plan


def check_room(doc, method=None):
    if not doc.meta.has_field(ROOM):
        return
    row = _row()
    if not row or row.module != MODULE:
        return
    if not _match(row, FIELD):
        _stop(CONFLICT)
    old = doc.get_doc_before_save()
    before = old.get(ROOM) if old else None
    after = doc.get(ROOM) or None
    if before != after:
        # A Location writer need not have access to Education. Check both ends of a reassignment.
        for room in (before, after):
            if room and not frappe.has_permission("Room", "read", doc=room):
                frappe.throw(frappe._("Changing a teaching room requires read access to that room."),
                             frappe.PermissionError)
    # Native tree validation checks children when saving a parent, but a new
    # child could otherwise reference an already linked leaf through Data Import.
    if ((after and cint(doc.is_group)) or
            (doc.parent_location and frappe.db.get_value("Location", doc.parent_location, ROOM))):
        _stop("Select a teaching room only for an individual location.")


def protect_link(doc, method, old=None, new=None, merge=False):
    """Normal renames preserve the field. A merge discards the source row."""
    if (method == "on_trash" or cint(merge)) and doc.get(ROOM):
        row = _row()
        if row and row.module == MODULE:
            _stop("Clear the teaching room link before deleting or merging this location.")


def before_uninstall():
    row = _row()
    if (row and row.module == MODULE and _column()
            and frappe.db.exists("Location", {ROOM: ["is", "set"]})):
        _stop("Preserve the links between locations and teaching rooms before uninstalling.")

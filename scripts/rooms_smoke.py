"""Probe native scheduling and the optional asset link on the disposable CI site."""
from contextlib import contextmanager
import sys

import frappe
from education.education.utils import OverlapError
from frappe.utils import getdate
from otkrytie.school_foundation import rooms

SITE = "school-smoke.localhost"
SECRETARY = "secretary-smoke-ru@example.test"


def add(dt, **values):
    return frappe.get_doc({"doctype": dt, **values}).insert()


@contextmanager
def rejected(error):
    frappe.db.savepoint("room_rejection")
    try:
        yield
    except error:
        frappe.clear_messages()
    else:
        raise AssertionError(f"Expected {error.__name__}")
    finally:
        frappe.db.rollback(save_point="room_rejection")


def enable():
    assert rooms.enable_rooms not in frappe.whitelisted and rooms.rooms_plan not in frappe.whitelisted
    assert rooms.rooms_plan()["location_room"] == "available"
    original = add("Location", location_name="Synthetic Existing Site", is_group=1)
    modified = frappe.db.get_value("Location", original.name, "modified")
    frappe.db.commit()
    with rejected(frappe.ValidationError):
        rooms.enable_rooms()
    plan = rooms.enable_rooms("APPLY")
    assert plan == {"location_room": "already_present", "permission_grants": 0, "records_seeded": 0}
    assert rooms.enable_rooms("APPLY") == plan
    link, updated = frappe.db.get_value("Location", original.name, [rooms.ROOM, "modified"])
    assert link is None and updated == modified
    frappe.db.commit()
    print("Room link opt-in is repeatable and preserves existing locations.")


def exercise():
    assert rooms.rooms_plan()["location_room"] == "already_present"
    assert frappe.db.exists("User", SECRETARY)
    assert frappe.get_meta("Asset").get_field("location").options == "Location"
    buildings, teachers = [], []
    for suffix in ("A", "B"):
        dept = add("Department", department_name="Synthetic Section " + suffix, company="Smoke School")
        teachers.append(add("Instructor", instructor_name="Synthetic Instructor " + suffix, department=dept.name))
        buildings.append(add("Location", location_name="Synthetic Building " + suffix, is_group=1,
                             parent_location="Synthetic Existing Site"))
    course = add("Course", course_name="Synthetic Course", department=dept.name)
    stock = add("User", email="stock-smoke@example.test", first_name="Synthetic Stock",
                send_welcome_email=0, user_type="System User", roles=[{"role": "Stock User"}])
    frappe.set_user(SECRETARY)
    assert not frappe.has_permission("Location", "read")
    with rejected(frappe.PermissionError):
        frappe.get_list("Location", fields=["name"])
    with rejected(frappe.PermissionError):
        rooms.rooms_plan()
    first, second = [add("Room", room_name=f"Synthetic {suffix} 101", room_number="101",
                         seating_capacity="24") for suffix in ("A", "B")]
    assert first.name != second.name
    booking = dict(naming_series="EDU-CSH-.YYYY.-", course=course.name, schedule_date=getdate(),
                   from_time="09:00:00", to_time="09:45:00")
    add("Course Schedule", **booking, room=first.name, student_group="Synthetic Secretary Group RU",
        instructor=teachers[0].name)
    booking.update(student_group="Synthetic Secretary Group EN", instructor=teachers[1].name)
    with rejected(OverlapError):
        add("Course Schedule", **booking, room=first.name)
    add("Course Schedule", **booking, room=second.name)
    frappe.set_user("Administrator")
    with rejected(frappe.ValidationError):
        add("Location", location_name="Synthetic Bad Group", is_group=1, **{rooms.ROOM: first.name})
    leaf = add("Location", location_name="Synthetic A 101", parent_location=buildings[0].name)
    leaf.set(rooms.ROOM, first.name)
    leaf.save()
    assert frappe.db.exists("Version", {"ref_doctype": "Location", "docname": leaf.name})
    with rejected(frappe.UniqueValidationError):
        add("Location", location_name="Synthetic B 101", parent_location=buildings[1].name,
            **{rooms.ROOM: first.name})
    add("Location", location_name="Synthetic B 101", parent_location=buildings[1].name,
        **{rooms.ROOM: second.name})
    with rejected(frappe.ValidationError):
        rooms.before_uninstall()
    frappe.set_user(stock.name)
    assert frappe.has_permission("Location", "write") and not frappe.has_permission("Room", "read")
    with rejected(frappe.PermissionError):
        doc = frappe.get_doc("Location", leaf.name)
        doc.set(rooms.ROOM, None)
        doc.save()
    assert frappe.db.get_value("Location", leaf.name, rooms.ROOM) == first.name
    frappe.set_user("Administrator")
    frappe.db.rollback()
    print("Native room scheduling, overlap, two buildings, history, uniqueness and separate roles passed.")


if __name__ == "__main__":
    if sys.argv[1:] not in ([SITE, "enable"], [SITE, "exercise"]):
        raise SystemExit("Expected the disposable clean-site fixture")
    frappe.init(site=SITE, sites_path="sites")
    try:
        frappe.connect()
        frappe.set_user("Administrator")
        assert set(frappe.get_installed_apps()) == {"frappe", "erpnext", "education", "hrms", "otkrytie"}
        assert frappe.get_all("Company", pluck="name") == ["Smoke School"]
        (enable if sys.argv[2] == "enable" else exercise)()
    finally:
        frappe.destroy()

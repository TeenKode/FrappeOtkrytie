app_name = "otkrytie"
app_title = "Otkrytie"
app_publisher = "FrappeOtkrytie contributors"
app_description = "School-specific extensions for Frappe Education"
app_email = ""
app_license = "GPL-3.0-only"
required_apps = ["erpnext", "education", "hrms"]

# Integrate into otkrytie/hooks.py (merge existing dict/list values, don't replace).
doc_events = {
    "Location": {
        "before_validate": "otkrytie.school_foundation.rooms.check_room",
        "on_trash": "otkrytie.school_foundation.rooms.protect_link",
        "before_rename": "otkrytie.school_foundation.rooms.protect_link",
    },
    "Student Group": {"before_validate": "otkrytie.school_foundation.relationships.check_class_teacher"},
    "Student": {"before_validate": "otkrytie.school_foundation.education.check_student"},
    "Education Settings": {"before_validate": "otkrytie.school_foundation.education.check_settings"},
}
before_uninstall = [
    "otkrytie.school_foundation.education.before_uninstall",
    "otkrytie.school_foundation.relationships.before_uninstall",
    "otkrytie.school_foundation.rooms.before_uninstall",
]

# Native Apps screen entry for our own workspace; no permission callback.
add_to_apps_screen = [
    {"name": "otkrytie", "title": "Otkrytie Registry", "route": "/desk/otkrytie-registry", "logo": None},
]

app_name = "otkrytie"
app_title = "Otkrytie"
app_publisher = "FrappeOtkrytie contributors"
app_description = "School-specific extensions for Frappe Education"
app_email = ""
app_license = "GPL-3.0-only"
required_apps = ["erpnext", "education", "hrms"]

# Integrate into otkrytie/hooks.py (merge existing dict/list values, don't replace).
doc_events = {
    "Student Group": {"before_validate": "otkrytie.school_foundation.relationships.check_class_teacher"},
    "Student": {"before_validate": "otkrytie.school_foundation.education.check_student"},
    "Education Settings": {"before_validate": "otkrytie.school_foundation.education.check_settings"},
}
before_uninstall = ["otkrytie.school_foundation.education.before_uninstall", "otkrytie.school_foundation.relationships.before_uninstall"]

# Keep the native Education controller, form, save behaviour and source links.
extend_doctype_class = {"Guardian": ["otkrytie.school_foundation.guardian_view.ReadableGuardianStudents"]}

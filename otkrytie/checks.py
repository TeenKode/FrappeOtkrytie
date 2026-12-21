"""Read-only Bench diagnostics. Not exposed through the HTTP API."""
from importlib import import_module

import frappe


def verify_site():
    """Check installed apps, standard field metadata and native locale lookup."""
    keys = {
        "Guardian": {"Guardian Name": "ФИО законного представителя"},
        "Student": {
            "Student Email Address": "Электронная почта обучающегося",
            "Student Mobile Number": "Мобильный телефон обучающегося",
            "Leaving Certificate Number": "Номер справки о выбытии",
            "Joining Date": "Дата зачисления",
            "Date of Leaving": "Дата выбытия",
        },
    }
    apps = ("frappe", "erpnext", "education", "hrms", "otkrytie")
    installed = set(frappe.get_installed_apps())
    missing = sorted(set(apps) - installed)
    if missing:
        raise RuntimeError(f"Not installed on this site: {', '.join(missing)}")
    for doctype, messages in keys.items():
        labels = {field.label for field in frappe.get_meta(doctype).fields}
        for msgid, expected in messages.items():
            if msgid not in labels:
                raise RuntimeError(f"Missing native field: {doctype}: {msgid}")
            if frappe._(msgid, lang="ru", context=doctype) != expected:
                raise RuntimeError(f"Unexpected Russian translation: {doctype}: {msgid}")
            if frappe._(msgid, lang="en", context=doctype) != msgid:
                raise RuntimeError(f"Unexpected English translation: {doctype}: {msgid}")
    for msgid, school_label in (("Joining Date", "Дата зачисления"), ("Date of Leaving", "Дата выбытия")):
        if frappe._(msgid, lang="ru", context="Employee") == school_label:
            raise RuntimeError(f"Student terminology leaked into Employee: {msgid}")
    return {"versions": {app: import_module(app).__version__ for app in apps},
            "native_labels_checked": sum(map(len, keys.values()))}

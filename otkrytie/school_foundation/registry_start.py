"""Configuration-only checklist for initial internal registry intake."""

import frappe
from frappe.utils import cint

from .education import email_plan
from .staff import inspect_staff


FORM_FIELDS = {
    "Guardian": {"guardian_name": ("Data", None)},
    "Student": {
        "first_name": ("Data", None),
        "last_name": ("Data", None),
        "joining_date": ("Date", None),
        "guardians": ("Table", "Student Guardian"),
    },
    "Student Guardian": {
        "guardian": ("Link", "Guardian"),
        "relation": ("Select", None),
    },
}


def inspect_registry():
    # email_plan already enforces Administrator, pinned apps, actual optional
    # email field metadata, unique index, nullable column and guard hooks.
    email = email_plan()
    staff = inspect_staff()
    missing = list(staff["native_schema_mismatches"])
    forms = {}
    for dt, expected in FORM_FIELDS.items():
        meta = frappe.get_meta(dt, cached=False)
        for field, (fieldtype, options) in expected.items():
            df = meta.get_field(field)
            if not df or df.fieldtype != fieldtype or (options and df.options != options):
                missing.append(f"{dt}.{field}")
        if dt == "Student Guardian":
            relation = meta.get_field("relation")
            if relation and not {"Mother", "Father", "Others"} <= set((relation.options or "").splitlines()):
                if "Student Guardian.relation" not in missing:
                    missing.append("Student Guardian.relation")
        else:
            forms[dt] = {
                "allow_import": bool(cint(meta.allow_import)),
                "required": [df.fieldname for df in meta.fields if cint(df.reqd)],
                "conditional_required": [df.fieldname for df in meta.fields if df.get("mandatory_depends_on")],
            }
    forms["Employee"] = {
        "allow_import": bool(cint(frappe.get_meta("Employee", cached=False).allow_import)),
        "required": staff["required"],
        "conditional_required": staff["conditional_required"],
    }
    issues = []
    if not email["skip_user_creation"]:
        issues.append("automatic_student_account_creation_enabled")
    if email["mode"] != "active":
        issues.append("internal_email_mode_not_enabled")
    if staff["employee_naming"] == "unset_or_unrecognized":
        issues.append("unknown_employee_naming")
    if missing:
        issues.append("field_schema_mismatch")
    if any(not form["allow_import"] for form in forms.values()):
        issues.append("native_import_not_enabled")
    return {
        "scope": "Только настройки и метаданные; карточки и права не проверяются.",
        "status": "review_required" if issues else "configuration_checked",
        "issues": issues,
        "schema_mismatches": missing,
        "student_email": email,
        "employee": {
            "naming": staff["employee_naming"],
            "employee_number": staff["employee_number"],
            "naming_series": staff["naming_series"],
            "auto_user_default": staff["auto_user_default"],
            "instruction_ru": "Для сотрудника без аккаунта укажите create_user_automatically=0 и оставьте поле User пустым.",
        },
        "forms": forms,
        "instruction_ru": "Сверьте справочники и обязательные поля в актуальном шаблоне. При сохранении Student создаётся или обновляется Customer даже без аккаунта.",
    }

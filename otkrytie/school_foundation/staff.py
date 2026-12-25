"""Read-only Employee entry preflight. No HR record access or schema creation."""

# For HR, v16 already supplies the initial card. Do not duplicate those fields
# when installing the education-side additions.
FIELDS = {}

# Only the fields used by the starter guide. Link targets matter: a text field
# with the same name does not give the same import/identity guarantees.
NATIVE = {
    "Employee": {
        "first_name": ("Data", None), "middle_name": ("Data", None),
        "last_name": ("Data", None), "employee_name": ("Data", None),
        "company": ("Link", "Company"), "department": ("Link", "Department"),
        "designation": ("Link", "Designation"), "employment_type": ("Link", "Employment Type"),
        "gender": ("Link", "Gender"), "status": ("Select", None),
        "date_of_birth": ("Date", None), "date_of_joining": ("Date", None),
        "employee_number": ("Data", None), "naming_series": ("Select", None),
        "education": ("Table", "Employee Education"),
        "internal_work_history": ("Table", "Employee Internal Work History"),
        "user_id": ("Link", "User"), "create_user_automatically": ("Check", None),
    },
    "Employee Education": {
        "school_univ": ("Small Text", None), "qualification": ("Data", None),
        "year_of_passing": ("Int", None),
    },
    "Instructor": {"employee": ("Link", "Employee")},
}

# Safe to call from another diagnostic or from 'bench execute'. Not whitelisted.
def inspect_staff():
    import frappe

    return _inspect(frappe.get_meta, frappe.db.get_single_value("HR Settings", "emp_created_by"))


def _inspect(get_meta, naming):
    mismatch = []
    employee = get_meta("Employee")
    for dt, fields in NATIVE.items():
        meta = employee if dt == "Employee" else get_meta(dt)
        for fieldname, (fieldtype, target) in fields.items():
            field = meta.get_field(fieldname)
            if not field or field.fieldtype != fieldtype or (target and field.options != target):
                mismatch.append(f"{dt}.{fieldname}")

    def bits(fieldname):
        field = employee.get_field(fieldname)
        return None if not field else {
            key: _flag(field.get(key)) for key in ("hidden", "read_only", "reqd")
        }

    account = employee.get_field("create_user_automatically")
    supported_naming = naming in ("Naming Series", "Employee Number", "Full Name")
    return {
        "scope": "metadata only; no personal records, accounts or settings changed",
        "employee_naming": naming if supported_naming else "unset_or_unrecognized",
        "employee_number": bits("employee_number"),
        "naming_series": bits("naming_series"),
        "required": [f.fieldname for f in employee.fields if _flag(f.get("reqd"))],
        "conditional_required": [f.fieldname for f in employee.fields if f.get("mandatory_depends_on")],
        "auto_user_default": _flag(account.get("default")) if account else None,
        "native_schema_mismatches": mismatch,
    }


def _flag(value):
    # Handles both integer DocField flags and string defaults.
    return value not in (None, "", 0, "0", False)

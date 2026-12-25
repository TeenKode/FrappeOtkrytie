"""Read-only projection on the native Education Guardian form."""

import frappe


def _visible(meta, fieldname, parent=None):
    """Field may be transferred to a different document without revealing a mask."""
    if fieldname == "name":
        return True  # A document ID is only used after its own read check.
    field = meta.get_field(fieldname)
    if not field or field.fieldtype == "Password":
        return False
    if frappe.session.user == "Administrator":
        return True
    if field.permlevel and field.permlevel not in meta.get_permlevel_access("read", parent):
        return False
    return not any(df.fieldname == fieldname for df in meta.get_masked_fields(parent))


class ReadableGuardianStudents:
    """Leave Education's raw links in place for Frappe's own permission checks."""

    def as_dict(self, *args, **kwargs):
        result = super().as_dict(*args, **kwargs)
        # REST v2 Copy constructs a fresh Guardian from the original name,
        # then clears its ID. An unsaved copy has no authoritative children.
        if frappe.session.user != "Administrator" and (not self.name or self.is_new()) and "students" in result:
            result["students"] = []
        return result

    def check_permission(self, permtype="read", permlevel=None):
        if permtype != "read":
            return super().check_permission(permtype, permlevel)
        # Core denial diagnostics can quote a restricted child's ID. Preserve
        # the decision/exception and pre-existing messages, not that diagnostic.
        start = len(frappe.local.message_log)
        try:
            return super().check_permission(permtype, permlevel)
        except frappe.PermissionError:
            del frappe.local.message_log[start:]
            frappe.flags.disable_traceback = True
            raise

    def apply_fieldlevel_read_permissions(self):
        self._project_students()
        return super().apply_fieldlevel_read_permissions()

    def before_print(self, print_settings=None):
        self._project_students()
        # The print renderer may have prepared titles on the unfiltered document.
        # Rebuild that transient map after projection, not the site's cache.
        if self.get("__link_titles") is not None:
            from frappe.www.printview import set_link_titles

            setattr(self, "__link_titles", {})
            set_link_titles(self)
        if parent_method := getattr(super(), "before_print", None):
            return parent_method(print_settings)

    def _project_students(self):
        if frappe.session.user == "Administrator":
            return  # Preserve the native view, including visible data-quality issues.
        # Most importantly, the caller authorizes the full, original Guardian
        # before projection. Never filter during __setup__, onload or validation.
        can_read = self.name and not self.is_new() and frappe.has_permission("Guardian", "read", doc=self)
        self.students = []
        if not can_read or not frappe.has_permission("Student", "read"):
            return
        student = frappe.get_meta("Student")
        output = frappe.get_meta("Guardian Student")
        if not (
            _visible(self.meta, "students")
            and _visible(output, "student", "Guardian")
            and _visible(student, "guardians")
            and _visible(frappe.get_meta("Student Guardian"), "guardian", "Student")
        ):
            return
        # Desk fetches the configured link title separately. Do not emit even
        # the link if that would reveal a protected or masked title.
        if student.show_title_field_in_link and student.title_field and not _visible(student, student.title_field):
            return
        # Candidate IDs are not results. Narrow to canonical edges and enforce
        # both Student's list conditions and its per-document read permission.
        ids = frappe.get_all(
            "Student Guardian", filters={"guardian": self.name, "parenttype": "Student", "parentfield": "guardians"},
            pluck="parent",
        )
        if not ids:
            return
        want_name = _visible(student, "student_name") and _visible(output, "student_name", "Guardian")
        rows = frappe.get_list("Student", filters={"name": ("in", ids)}, fields=["name"], order_by="name asc", limit=0)
        for row in rows:
            doc = frappe.get_lazy_doc("Student", row.name)
            if frappe.has_permission("Student", "read", doc=doc):
                self.append("students", {"student": doc.name, "student_name": doc.student_name if want_name else None})

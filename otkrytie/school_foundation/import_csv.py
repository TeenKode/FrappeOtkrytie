"""Common attachment checks for local, read-only Data Import commands."""

from pathlib import Path

import frappe


class ImportBlocked(Exception):
    def __init__(self, code, row=None):
        self.issue = {"code": code}
        if row is not None:
            self.issue["row"] = row


def read_private_csv(d, *, limit_bytes):
    """Read the unique private CSV of this Data Import, preserving line endings."""
    url = d.import_file or ""
    prefix = "/private/files/"
    filename = url.removeprefix(prefix)
    if (not url.startswith(prefix) or not filename.endswith(".csv")
            or "/" in filename or "\\" in filename or any(ord(c) < 32 for c in filename)):
        raise ImportBlocked("private_attachment_required")
    files = frappe.get_all("File", filters={"file_url": url}, limit_page_length=2,
                           fields=["attached_to_doctype", "attached_to_name", "attached_to_field",
                                   "is_private", "is_folder", "file_url", "file_name"])
    if len(files) != 1:
        raise ImportBlocked("private_attachment_required")
    f = files[0]
    if (not f.is_private or f.is_folder or f.file_url != url or not f.file_name.endswith(".csv")
            or f.attached_to_doctype != "Data Import" or f.attached_to_name != d.name
            or f.attached_to_field not in (None, "", "import_file")):
        raise ImportBlocked("private_attachment_required")
    root = Path(frappe.get_site_path("private", "files"))
    path = root / filename
    if path.is_symlink() or not path.is_file() or path.resolve().parent != root.resolve():
        raise ImportBlocked("private_attachment_required")
    with path.open("rb") as stream:
        content = stream.read(limit_bytes + 1)
    if len(content) > limit_bytes:
        raise ImportBlocked("file_limit")
    return content.decode("utf-8-sig")

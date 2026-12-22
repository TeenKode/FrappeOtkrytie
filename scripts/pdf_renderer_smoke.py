"""Verify two stock PDF routes on a disposable Frappe site, without changing print defaults."""
from __future__ import annotations

import io
import os
import re
import unicodedata


SITE = "school-smoke.localhost"
FORMAT = "Synthetic PDF Compatibility"
SYNTHETIC_NAME = "Синтетический Представитель PDF-CI-83"
EXPECTED_WORDS = ("Синтетический", "Представитель", "PDF-CI-83")
MARKERS = {
    "stored-legacy-wkhtmltopdf": "PDFQTLEGACY83",
    "explicit-stock-chrome": "PDFCHROMEMODERN83",
}
# Qt WebKit 4.8 does not support CSS Grid; current Chromium does. These tokens
# prove real rendering changed, not merely that the API accepted an engine string.
COMPATIBILITY_TEMPLATE = """
<style>
.pdf-modern-probe { display: none; }
@supports (display: grid) {
  .pdf-legacy-probe { display: none; }
  .pdf-modern-probe { display: block; }
}
</style>
<article>
  <h1>PDF compatibility</h1><p>{{ doc.guardian_name }}</p>
  <p class="pdf-legacy-probe">PDFQTLEGACY83</p>
  <p class="pdf-modern-probe">PDFCHROMEMODERN83</p>
</article>
"""


def render_attempts():
    """Stored legacy format and the normal default stay independent of the explicit preview choice."""
    return (
        ("standard-default", {"format": "Standard"}),
        ("stored-legacy-wkhtmltopdf", {"format": FORMAT}),
        ("explicit-stock-chrome", {"format": FORMAT, "pdf_generator": "chrome"}),
    )


def validate_pdf(label, content_type, content):
    if "application/pdf" not in content_type.lower() or not content.startswith(b"%PDF-"):
        raise AssertionError(f"{label}: renderer did not return a PDF")
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(content))
    if len(reader.pages) != 1:
        raise AssertionError(f"{label}: expected exactly one page, got {len(reader.pages)}")
    page = reader.pages[0]
    width, height = float(page.mediabox.width), float(page.mediabox.height)
    if not (585 <= width <= 606 and 829 <= height <= 855):
        raise AssertionError(f"{label}: expected portrait A4, got {width:.1f}×{height:.1f} pt")
    text = re.sub(r"\s+", " ", unicodedata.normalize("NFC", page.extract_text() or ""))
    if not all(word in text for word in EXPECTED_WORDS):
        raise AssertionError(f"{label}: document text missing, extracted synthetic sample: {text[:250]!r}")
    expected_marker = MARKERS.get(label)
    if expected_marker:
        seen = [marker for marker in MARKERS.values() if marker in text]
        if seen != [expected_marker]:
            raise AssertionError(f"{label}: expected only renderer marker {expected_marker!r}, saw {seen!r}")
    return width, height, (reader.metadata and reader.metadata.producer) or "not recorded"


def main():
    import frappe
    import requests

    # This is the isolated site's IP/port and name from smoke.sh; reject other instances.
    if os.environ["SMOKE_SITE"] != SITE:
        raise SystemExit("This probe is for the disposable Compose site only.")
    endpoint = "http://frontend:8080"
    frappe.init(site=SITE, sites_path="sites")
    frappe.connect()
    try:
        frappe.set_user("Administrator")
        print_default = frappe.db.get_single_value("Print Settings", "pdf_generator")
        if print_default != "chrome":
            raise AssertionError(f"Stock clean-site print default changed: {print_default!r}")
        guardian = frappe.get_doc({"doctype": "Guardian", "guardian_name": SYNTHETIC_NAME}).insert()
        frappe.get_doc({
            "doctype": "Print Format",
            "name": FORMAT,
            "doc_type": "Guardian",
            "print_format_for": "DocType",
            "standard": "No",
            "custom_format": 1,
            "print_format_type": "Jinja",
            "pdf_generator": "wkhtmltopdf",
            "html": COMPATIBILITY_TEMPLATE,
        }).insert()
        # Renderer asset URLs refer to the actual nginx service, not a loopback alias.
        # Set only this new CI site's address, leaving all Print Settings untouched.
        from frappe.installer import update_site_config
        update_site_config("host_name", endpoint)
        name = guardian.name
        frappe.db.commit()
    finally:
        frappe.destroy()

    with requests.Session() as admin:
        admin.trust_env = False
        admin.headers["Host"] = SITE
        login = admin.post(endpoint + "/api/method/login", data={
            "usr": "Administrator", "pwd": os.environ["SMOKE_ADMIN_PASSWORD"]
        }, timeout=20)
        login.raise_for_status()
        identity = admin.get(endpoint + "/api/method/frappe.auth.get_logged_user", timeout=15)
        identity.raise_for_status()
        if identity.json()["message"] != "Administrator":
            raise AssertionError("Expected synthetic Administrator session")
        url = endpoint + "/api/method/frappe.utils.print_format.download_pdf"
        core = {"doctype": "Guardian", "name": name, "language": "ru", "no_letterhead": "1"}
        for label, strategy in render_attempts():
            result = admin.get(url, params=core | strategy, timeout=75)
            result.raise_for_status()
            width, height, producer = validate_pdf(label, result.headers.get("Content-Type", ""), result.content)
            print(f"{label}: one A4 page ({width:.1f}×{height:.1f} pt), Cyrillic verified; producer={producer}",
                  flush=True)
    frappe.init(site=SITE, sites_path="sites")
    frappe.connect()
    try:
        if frappe.db.get_single_value("Print Settings", "pdf_generator") != print_default:
            raise AssertionError("Site print default was modified")
        if frappe.db.get_value("Print Format", FORMAT, "pdf_generator") != "wkhtmltopdf":
            raise AssertionError("Saved legacy print format changed")
    finally:
        frappe.destroy()


if __name__ == "__main__":
    main()

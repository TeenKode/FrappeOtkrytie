import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts.pdf_renderer_smoke import FORMAT, render_attempts, validate_pdf


class PrintParityTests(unittest.TestCase):
    def test_legacy_stored_choice_is_not_overridden(self):
        cases = dict(render_attempts())
        self.assertEqual(cases["standard-default"], {"format": "Standard"})
        self.assertEqual(cases["stored-legacy-wkhtmltopdf"], {"format": FORMAT})
        self.assertEqual(cases["explicit-stock-chrome"], {"format": FORMAT, "pdf_generator": "chrome"})


    def test_pdf_contract_rejects_html_and_wrong_page_shape(self):
        with self.assertRaisesRegex(AssertionError, "did not return a PDF"):
            validate_pdf("synthetic", "text/html", b"<h1>not a PDF</h1>")
        page = SimpleNamespace(mediabox=SimpleNamespace(width=612, height=792))
        reader = SimpleNamespace(pages=[page], metadata=None)
        with patch.dict(sys.modules, {"pypdf": SimpleNamespace(PdfReader=lambda _: reader)}):
            with self.assertRaisesRegex(AssertionError, "portrait A4"):
                validate_pdf("synthetic", "application/pdf", b"%PDF-1.4")


    def test_silent_fallback_to_legacy_is_rejected_for_explicit_chrome(self):
        page = SimpleNamespace(mediabox=SimpleNamespace(width=595, height=842))
        page.extract_text = lambda: "Синтетический Представитель PDF-CI-83 PDFQTLEGACY83"
        reader = SimpleNamespace(pages=[page], metadata=None)
        with patch.dict(sys.modules, {"pypdf": SimpleNamespace(PdfReader=lambda _: reader)}):
            validate_pdf("stored-legacy-wkhtmltopdf", "application/pdf", b"%PDF-1.4")
            with self.assertRaisesRegex(AssertionError, "PDFCHROMEMODERN83"):
                validate_pdf("explicit-stock-chrome", "application/pdf", b"%PDF-1.4")

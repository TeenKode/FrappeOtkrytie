"""Render stock Education forms in Chromium; a fresh synthetic site only."""
import os
import shutil
import sys
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from education_locale_browser import verify_native_education
from native_admin_locale_browser import verify_native_admin
from form_smoke_readiness import exact_label, open_document, ready_list

url, language = sys.argv[1:]
if urlsplit(url).hostname != "127.0.0.1" or language not in {"en", "ru"}:
    raise SystemExit("Expected a disposable loopback endpoint and en/ru")
records = [
    ("Student", "student_email_id", "Student Email Address", "Электронная почта обучающегося"),
    ("Student", "joining_date", "Joining Date", "Дата зачисления"),
    ("Guardian", "guardian_name", "Guardian Name", "ФИО законного представителя"),
]
with sync_playwright() as driver:
    # The CI runner supplies stable Chrome. Locally, use Chrome or playwright install chromium.
    browser = driver.chromium.launch(executable_path=shutil.which("google-chrome"))
    try:
        context = browser.new_context(base_url=url)
        login = context.request.post("/api/method/login", form={
            "usr": "Administrator", "pwd": os.environ["SMOKE_ADMIN_PASSWORD"],
        })
        if not login.ok:
            raise RuntimeError(f"Login failed: HTTP {login.status}")
        page = context.new_page()
        page.goto("/desk/student", wait_until="domcontentloaded")
        ready_list(page, language)
        for doctype in dict.fromkeys(row[0] for row in records):
            name = open_document(page, doctype)
            for dt, field, english, russian in records:
                if dt != doctype:
                    continue
                expected = russian if language == "ru" else english
                exact_label(page, dt, name, field, english, russian, language)
                print(f"{language}: {dt}.{field} = {expected}", flush=True)
        verify_native_education(page, language)
        verify_native_admin(page, language)
    finally:
        browser.close()

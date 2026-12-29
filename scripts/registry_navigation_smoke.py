"""On a disposable synthetic five-app site, use the native app and workspace payloads."""

import json
import os
import sys

import frappe
from frappe.boot import get_app_data, get_module_sidebars
from frappe.desk.desktop import get_desktop_page, get_workspaces
from frappe.model.sync import sync_for
from frappe.translate import get_all_translations

SITE = "school-smoke.localhost"
NAME = "Otkrytie Registry"
ROUTE = "/desk/otkrytie-registry"
TARGETS = (
    "Student", "Guardian", "Employee",
    "Student Applicant", "Program Enrollment", "Student Group", "Student Attendance", "Course Schedule",
    "Program Enrollment Tool", "Student Group Creation Tool",
    "Academic Year", "Program", "Student Batch Name", "Department", "Room",
)
RU = (
    "Обучающиеся", "Законные представители", "Сотрудники",
    "Поступающие", "Зачисления на программы", "Учебные группы", "Посещаемость обучающихся", "Расписание занятий",
    "Массовое зачисление", "Создание учебных групп",
    "Учебные годы", "Образовательные программы", "Учебные потоки", "Подразделения", "Кабинеты",
)


def connect(lang):
    frappe.init(site=SITE, sites_path=os.environ["SITES_PATH"], force=True)
    frappe.connect()
    frappe.set_user("Administrator")
    frappe.local.lang = lang
    assert frappe.conf.developer_mode
    assert frappe.get_all("Company", pluck="name") == ["Smoke School"]
    assert set(frappe.get_installed_apps()) == {"frappe", "erpnext", "education", "hrms", "otkrytie"}


def own_sync():
    # Re-run the standard app document sync, without syncing other apps or editing
    # any site settings. The caller installed the candidate and compiled its locale.
    for _ in range(2):
        sync_for("otkrytie")
        frappe.db.commit()
        frappe.clear_cache()
        assert frappe.db.count("Workspace", filters={"module": "Otkrytie", "name": NAME}) == 1
        assert frappe.db.count("Sidebar", filters={"app": "otkrytie", "name": NAME}) == 1
        assert frappe.db.count("Dock", filters={"app": "otkrytie", "standard": 1}) == 1
    print("PASS repeated standard app document sync produced one Registry workspace, sidebar and dock")


def verify(lang):
    app, = [a for a in get_app_data() if a["app_name"] == "otkrytie"]
    assert app["on_apps_screen"] and app["app_route"] == ROUTE
    assert [(r["link_type"], r["link_to"]) for r in app["dock"]] == [("Sidebar", NAME)]
    side = get_module_sidebars()[NAME]
    assert [(r["link_type"], r["link_to"]) for r in side["items"]] == [("Workspace", NAME)]
    page, = [p for p in get_workspaces()["pages"] if p["name"] == NAME]
    assert page["module"] == "Otkrytie" and page["app"] == "otkrytie"
    result = get_desktop_page(json.dumps(page))
    links = [link for card in result["cards"]["items"] for link in card["links"]]
    assert tuple(r["link_to"] for r in links) == TARGETS
    *shortcuts, drafts = result["shortcuts"]["items"]
    assert tuple(r["link_to"] for r in shortcuts) == ("Student", "Guardian", "Program Enrollment")
    assert all(r["type"] == "DocType" and r["doc_view"] == "New" for r in shortcuts)
    assert [r["label"] for r in shortcuts] == (
        ["Добавить ученика", "Добавить представителя", "Оформить зачисление"] if lang == "ru"
        else ["Add a student", "Add a guardian", "Enroll a student"])
    assert drafts["label"] == ("Черновики зачислений" if lang == "ru" else "Draft enrollments")
    assert (drafts["type"], drafts["link_to"], drafts["doc_view"]) == ("DocType", "Program Enrollment", "List")
    assert json.loads(drafts["stats_filter"]) == [["Program Enrollment", "docstatus", "=", "0"]]
    assert not any(v["items"] for k, v in result.items() if k not in ("cards", "shortcuts"))
    if lang == "ru":
        catalog = get_all_translations("ru")
        assert catalog[NAME] == "Реестр школы"
        assert tuple(r["label"] for r in links) == RU
        assert [x["label"] for x in result["cards"]["items"]] == ["Люди", "Приём и обучение", "Справочники"]
    print(f"PASS {lang}: Apps, dock, Home, {len(links)} native links, enrollment drafts and three create actions")


if __name__ == "__main__":
    if sys.argv[1:] != [SITE] or os.environ.get("OTKRYTIE_DISPOSABLE_TEST") != "1":
        raise SystemExit("Run only on the explicit disposable synthetic school site")
    connect("en")
    try:
        own_sync()
        verify("en")
    finally:
        frappe.destroy()
    connect("ru")
    try:
        verify("ru")
    finally:
        frappe.destroy()

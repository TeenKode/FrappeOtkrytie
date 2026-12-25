"""Test the stock Desk / API read on the disposable school fixture, not live data."""

import os
import sys
from urllib.parse import quote

import frappe
from frappe.app import application
from frappe.core.doctype.user.user import generate_keys
from werkzeug.test import Client
from werkzeug.wrappers import Response


SITE = "school-smoke.localhost"


def connect():
    frappe.init(site=SITE, sites_path=os.environ["SITES_PATH"], force=True)
    frappe.connect()
    frappe.set_user("Administrator")


def add(dt, **fields):
    return frappe.get_doc({"doctype": dt, **fields}).insert()


def run():
    import frappe.share
    import otkrytie

    connect()
    assert otkrytie.__version__ == "0.1.0.dev13"
    assert frappe.get_all("Company", pluck="name") == ["Smoke School"]
    assert frappe.db.get_single_value("Education Settings", "user_creation_skip")
    tag = frappe.generate_hash(length=8)
    g = add("Guardian", guardian_name="Test family " + tag)
    kids = [
        add("Student", first_name="Test", last_name=f"Pupil {i} {tag}", joining_date="2022-09-01",
            student_email_id=f"view-{i}-{tag}@example.invalid", guardians=[{"guardian": g.name, "relation": "Others"}])
        for i in (1, 2)
    ]
    keys = {}
    for key in ("full", "one", "global", "just_guardian", "share"):
        user = add("User", first_name="Synthetic " + key, email=f"view-{key}-{tag}@example.test",
                   send_welcome_email=0, language="ru")
        if key in {"full", "one", "global"}:
            user.add_roles("Academics User")
        else:
            user.add_roles("Employee")
            frappe.share.add("Guardian", g.name, user.name, notify=0)
            if key == "share":
                frappe.share.add("Student", kids[1].name, user.name, notify=0)
        if key in {"one", "global"}:
            add("User Permission", user=user.name, allow="Student", for_value=kids[0].name,
                apply_to_all_doctypes=int(key == "global"), applicable_for="Student" if key == "one" else None)
        secret = generate_keys(user.name)["api_secret"]
        keys[key] = "token " + frappe.db.get_value("User", user.name, "api_key") + ":" + secret
    original = [(k.name, k.guardians[0].name, k.guardians[0].relation) for k in kids]
    versions = {app: __import__(app).__version__ for app in frappe.get_installed_apps()}
    print("Pinned:", versions, frappe.db.sql("SELECT VERSION()")[0][0])
    frappe.db.commit()
    frappe.destroy()

    endpoints = [
        ("/api/method/frappe.desk.form.load.getdoc", {"doctype": "Guardian", "name": g.name}, "docs"),
        ("/api/resource/Guardian/" + quote(g.name, safe=""), {}, "data"),
        ("/api/v2/document/Guardian/" + quote(g.name, safe=""), {}, "data"),
        ("/api/method/frappe.client.get", {"doctype": "Guardian", "name": g.name}, "message"),
    ]
    client = Client(application, Response, use_cookies=False)
    expectations = {"full": [0, 1], "one": [0], "global": None, "just_guardian": [], "share": [1]}
    for key, expected in expectations.items():
        for path, args, payload in endpoints:
            r = client.get(path, base_url=f"http://{SITE}", query_string=args,
                           headers={"Authorization": keys[key], "Accept": "application/json"})
            assert r.status_code == (403 if expected is None else 200), (key, path, r.status_code)
            if expected is not None:
                doc = r.json[payload][0] if payload == "docs" else r.json[payload]
                assert {row["student"] for row in doc["students"]} == {kids[i].name for i in expected}
                for row in doc["students"]:
                    assert row["student_name"] == next(k.student_name for k in kids if k.name == row["student"])
            for i in set((0, 1)) - set(expected or []):
                assert kids[i].name.encode() not in r.data and kids[i].student_name.encode() not in r.data
        if expected is not None:
            r = client.get("/api/v2/document/Guardian/" + quote(g.name, safe="") + "/copy",
                           base_url=f"http://{SITE}", headers={"Authorization": keys[key], "Accept": "application/json"})
            assert r.status_code == 200 and not r.json["data"].get("students"), (key, "copy", r.status_code)
        print("PASS", key, "Desk, REST v1/v2, frappe.client.get")
    connect()
    assert [(k.name, (s := frappe.get_doc("Student", k.name)).guardians[0].name, s.guardians[0].relation)
            for k in kids] == original
    assert all(len(frappe.get_doc("Student", k.name).guardians) == 1 for k in kids)
    print("PASS authoritative child row IDs, counts and relations unchanged")
    frappe.destroy()


if __name__ == "__main__":
    if sys.argv[1:] != [SITE] or os.environ.get("OTKRYTIE_DISPOSABLE_TEST") != "1":
        raise SystemExit("Requires the disposable synthetic five-app site")
    run()

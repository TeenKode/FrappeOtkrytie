"""Ordinary same-site test sessions on the one disposable private Compose web endpoint."""
import hashlib
import json
import os
import re
import sys
from urllib.parse import quote

import requests


SITE = "stage3-synthetic.localhost"
ACTORS = {
    "a": "stage3-reader-a@example.invalid",
    "b": "stage3-reader-b@example.invalid",
    "none": "stage3-reader-none@example.invalid",
}
URL = "http://frontend:8080"
DENIED = {403, 404}


def get(session, path, **kwargs):
    if not re.fullmatch(r"/(?:api/resource/[^/?#]+(?:/[^/?#]+)?|private/files/stage3-scope-[a-z]+[.]txt)", path):
        raise AssertionError("Unexpected path in synthetic fixture")
    return session.get(URL + path, allow_redirects=False, timeout=12, **kwargs)


def path(dt, name):
    return "/api/resource/" + quote(dt, safe="") + "/" + quote(name, safe="")


def expect_denied(response, actor, check):
    if response.status_code not in DENIED:
        raise AssertionError(f"{actor} {check}: expected 403/404, got HTTP {response.status_code}")


def login(session, username, password):
    response = session.post(URL + "/api/method/login", data={"usr": username, "pwd": password}, timeout=15, allow_redirects=False)
    response.raise_for_status()
    current = session.get(URL + "/api/method/frappe.auth.get_logged_user", timeout=12, allow_redirects=False)
    current.raise_for_status()
    if current.json()["message"] != username:
        raise AssertionError("Not running with the intended ordinary synthetic session")


def check_reader(key, state, allowed):
    with requests.Session() as session:
        session.trust_env = False
        session.headers["Host"] = SITE
        login(session, ACTORS[key], os.environ[f"OTKRYTIE_STAGE3_PASSWORD_{key.upper()}"])
        result = get(session, "/api/resource/Student", params={"fields": json.dumps(["name", "student_name"])})
        if result.status_code == 200:
            names = {r["name"] for r in result.json()["data"]}
            if names != {state["students"][label]["name"] for label in allowed}:
                raise AssertionError(f"{key}: incorrect visible Students in native list")
        elif allowed or result.status_code not in DENIED:
            raise AssertionError(f"{key}: native list returned HTTP {result.status_code} with an incorrect scope")
        for label, row in state["students"].items():
            doc = get(session, path("Student", row["name"]))
            attachment = get(session, row["file_url"])
            if label not in allowed:
                expect_denied(doc, key, f"Student {label}")
                expect_denied(attachment, key, f"private file {label}")
                continue
            doc.raise_for_status()
            displayed = doc.json()["data"]
            if displayed.get("name") != row["name"] or displayed.get("student_name") != row["label"]:
                raise AssertionError(f"{key}: wrong positive Student result")
            protected = {"guardians", "student_email_id", "student_mobile_number"}
            if any(displayed.get(name) for name in protected):
                raise AssertionError(f"{key}: protected pupil/contact/family field visible")
            attachment.raise_for_status()
            if hashlib.sha256(attachment.content).hexdigest() != row["file_sha256"]:
                raise AssertionError(f"{key}: incorrect allowed private attachment bytes")
        expect_denied(get(session, path("Guardian", state["guardian"])), key, "cross-unit Guardian")
        print(f"Stage3 {key}: native list, read, field ACL, Guardian and private-file scope verified.", flush=True)


def main():
    if (os.environ.get("OTKRYTIE_STAGE3_LAB") != "1" or os.environ.get("OTKRYTIE_STAGE3_SITE") != SITE
            or not re.fullmatch(r"otkrytie-stage3-[0-9a-f]{16}", os.environ.get("OTKRYTIE_STAGE3_PROJECT", ""))):
        raise SystemExit("Only the disposable Stage 3 site is allowed.")
    action, raw_state = sys.argv[1:3]
    if action not in {"initial", "revoked"}:
        raise SystemExit("Unknown synthetic acceptance phase")
    state = json.loads(raw_state)
    check_reader("a", state, {"a"} if action == "initial" else set())
    check_reader("b", state, {"b"})
    check_reader("none", state, set())
    with requests.Session() as guest:
        guest.trust_env = False
        guest.headers["Host"] = SITE
        for row in state["students"].values():
            expect_denied(get(guest, row["file_url"]), "guest", "private file")


if __name__ == "__main__":
    main()

"""Check the effective Russian catalogue, not the encoding of identifiers or records.

Detect recognizable UTF-8 bytes misread through legacy decoders. A whole
catalogue can be valid UTF-8 while containing already damaged strings. Keep
upstream catalogues intact; audit the final application-layer result and the
actual boot dictionary on a disposable native site.
"""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
REPAIRS = ROOT / "docs/localization/ru-repair.tsv"
APP_ORDER = ("frappe", "erpnext", "education", "hrms", "otkrytie")
PO = Path("locale/ru.po")
CSV = Path("translations/ru.csv")
# School registry cards, associated records and the ordinary import screen.
REGISTRY_FORMS = {
    "frappe": ("data_import", "gender"),
    "erpnext": ("employee", "department", "company", "designation", "branch"),
    "education": ("student", "guardian", "student_guardian", "guardian_student",
                  "student_group", "student_group_student", "student_group_instructor",
                  "academic_year", "academic_term", "student_batch_name", "program", "program_course",
                  "program_enrollment", "program_enrollment_course", "program_enrollment_fee",
                  "education_settings", "student_applicant", "student_sibling", "student_category"),
    "hrms": ("employment_type",),
}
# These are source occurrences, not broad exclusions by English string:
# punctuation/file formats and the raw inventory costing abbreviation are
# already human-readable. An uncontextualized "Applied" has two different
# meanings in native apps; the Student Applicant form's context is translated.
REGISTRY_EXCEPTIONS = {
    ("frappe/core/doctype/data_import/data_import.js", "line:44", "-"),
    ("frappe/core/doctype/data_import/data_import.js", "line:959", ".csv, .xlsx"),
    ("erpnext/setup/doctype/company/company.json", "fields/valuation_method/option", "FIFO"),
    ("education/education/doctype/student_applicant/student_applicant_list.js", "line:8", "Applied"),
}

# The alphabet is encoded into the wrong codec on purpose, to obtain its
# unmistakable two-character sequences. Several in a row are strong evidence;
# one alone may be ordinary Russian (e.g. "трём" or "договор»"). Some stock
# bad strings have had their leading Р/С lowercased after the corruption.
RUSSIAN = "".join(chr(c) for c in range(0x400, 0x460))
PUNCTUATION = "—–«»„“”’…№₽\u00a0"
CODECS = ("cp1251", "latin1", "cp1252", "cp866", "koi8-r")


def broken_spelling(encoding, characters, lowercase=False):
    result = set()
    for char in characters:
        try:
            mangled = char.encode("utf-8").decode(encoding)
        except UnicodeDecodeError:
            continue
        result.add(mangled)
        if lowercase:
            result.add(mangled[0].lower() + mangled[1:])
    return "|".join(re.escape(p) for p in sorted(result, key=lambda p: (-len(p), p)))


MULTIPAIR = {
    enc: re.compile(
        "(?:" + broken_spelling(enc, RUSSIAN + PUNCTUATION, enc == "cp1251") + "){2,}"
    )
    for enc in CODECS
}
# A single mangled punctuation sequence is also useful evidence: it contains
# several characters for one sign and does not arise from ordinary endings.
PUNCTUATION_RUNS = {
    enc: re.compile("(?:" + broken_spelling(enc, "—–„“”’…№₽") + ")")
    for enc in ("cp1251", "latin1", "cp1252")
}
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff\ufeff\ufffd]")


def reasons(value):
    if not isinstance(value, str):
        return ("non-string",)
    flags = set()
    if CONTROL.search(value):
        flags.add("replacement-or-unexpected-control")
    for enc, rx in MULTIPAIR.items():
        if rx.search(value) or (enc in PUNCTUATION_RUNS and PUNCTUATION_RUNS[enc].search(value)):
            flags.add(enc)
    return tuple(sorted(flags))


def find_problems(messages):
    """Return bad keys and evidence classes, never transformed values."""
    return {key: flags for key, value in messages.items() if (flags := reasons(value))}


def flat(source, context):
    return f"{source}:{context}" if context else source


def repair_rows():
    with REPAIRS.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    keys = [flat(r["source"], r["context"]) for r in rows]
    if len(keys) != len(set(keys)):
        raise ValueError("Duplicate encoding-repair key")
    return rows


def expected_repairs():
    return {flat(r["source"], r["context"]): r["russian"] for r in repair_rows()}


def assert_effective_catalogue(messages):
    """Validate a compiled, actual merged RU dictionary on a synthetic site."""
    if not isinstance(messages, dict) or not messages:
        raise AssertionError("No effective native RU dictionary")
    mismatches = sorted(k for k, v in expected_repairs().items() if messages.get(k) != v)
    bad = find_problems(messages)
    if mismatches or bad:
        # Callers must run on a clean synthetic site, not a working site's
        # arbitrary user-authored Translation records.
        raise AssertionError(f"Encoding repair mismatch: {mismatches}; corrupted keys: {bad}")


def compile_po(path):
    """Round-trip through the same Babel PO/MO format used by Frappe."""
    from babel.messages.mofile import read_mo, write_mo
    from babel.messages.pofile import read_po

    raw = path.read_bytes()
    raw.decode("utf-8", errors="strict")
    catalog = read_po(io.BytesIO(raw), abort_invalid=True)
    if catalog.charset.lower() != "utf-8":
        raise ValueError(f"Expected UTF-8 locale: {path}")
    out = io.BytesIO()
    write_mo(out, catalog)
    check = read_mo(io.BytesIO(out.getvalue()))
    result = {}
    for message in check:
        if not message.id:
            continue
        if not isinstance(message.id, str) or not isinstance(message.string, str):
            raise ValueError("Pinned native translations unexpectedly contain plurals")
        context = message.context
        if isinstance(context, bytes):
            context = context.decode("utf-8", errors="strict")
        result[flat(message.id, context)] = message.string
    return result


def layer(app_dir, own=False):
    """Match the pinned Frappe app merge: CSV first, compiled PO second."""
    result = {}
    csv_path = app_dir / CSV
    if csv_path.exists():
        with csv_path.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.reader(f):
                if len(row) not in (2, 3):
                    if any(row):
                        raise ValueError(f"Bad CSV translation: {csv_path}")
                    continue
                context = row[2] if len(row) == 3 else ""
                source, value = (part.replace("\\n", "\n") for part in row[:2])
                result[flat(source, context)] = value.strip()
    path = app_dir / PO
    if path.exists():
        result.update(compile_po(path))
    elif own:
        raise ValueError("Own RU catalogue not found")
    return result


def check_pinned_catalogue_source(apps, name, expected):
    checkout = apps / name
    actual = subprocess.check_output(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True
    ).strip()
    if actual != expected:
        raise ValueError(f"{name}: expected pinned revision {expected}, got {actual}")
    # This scanner is only about those immutable locale sources; e.g. generated
    # browser assets do not affect the catalogue proof.
    for relative in (PO, CSV):
        file = checkout / name / relative
        reference = f"{name}/{relative.as_posix()}"
        tracked = subprocess.run(["git", "-C", str(checkout), "cat-file", "-e", f"HEAD:{reference}"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        if tracked != file.is_file():
            raise ValueError(f"{name}: catalogue presence differs from pinned source: {reference}")
        if tracked:
            pinned = subprocess.check_output(["git", "-C", str(checkout), "show", f"HEAD:{reference}"])
            if pinned != file.read_bytes():
                raise ValueError(f"{name}: catalogue changed from pinned source: {reference}")


def registry_profile(apps, effective):
    # Reuse the existing source-level inventory extractors; here they are
    # deliberately scoped to native registry forms and their literal calls.
    from collections import Counter
    import runpy
    if __package__:
        from . import native_locale_audit as audit
    else:
        import native_locale_audit as audit
    structured, read_python, read_javascript = audit.structured, audit.read_python, audit.read_javascript
    json_file, PLACEHOLDER, LATIN, CYRILLIC = audit.json_file, audit.PLACEHOLDER, audit.LATIN, audit.CYRILLIC

    native_js = runpy.run_path(str(apps / "frappe/frappe/gettext/extractors/javascript.py"))["extract_javascript"]
    checked = 0
    gaps = set()
    for app, doctypes in REGISTRY_FORMS.items():
        checkout = apps / app
        for slug in doctypes:
            candidates = list((checkout / app).glob(f"*/doctype/{slug}/{slug}.json"))
            if len(candidates) != 1:
                raise ValueError(f"Expected one pinned {app}/{slug} form")
            metadata = candidates[0]
            files = [metadata] + [metadata.with_name(slug + suffix) for suffix in
                                  (".py", ".js", "_dashboard.py", "_list.js")]
            for path in files:
                if not path.is_file():
                    continue
                relative = path.relative_to(checkout).as_posix()
                # Prove the measured metadata and literals belong to the
                # checked-out pinned commit, not generated or modified code.
                source = subprocess.check_output(["git", "-C", str(checkout), "show", f"HEAD:{relative}"])
                if source != path.read_bytes():
                    raise ValueError(f"Registry source differs from pinned revision: {relative}")

                def add(surface, reference, value, ctx="", disposition="visible_metadata", normalize=False):
                    nonlocal checked
                    if not isinstance(value, str) or not value.strip() or disposition not in (
                            "visible_metadata", "code_candidate"):
                        return
                    checked += 1
                    key = value.strip() if normalize else value
                    text = effective.get(flat(key, ctx)) or effective.get(key)
                    if (not text and (LATIN.search(key) or key in ("-", ".csv, .xlsx"))
                            or text and LATIN.search(key) and not CYRILLIC.search(text)
                            or text and Counter(PLACEHOLDER.findall(key)) != Counter(PLACEHOLDER.findall(text))):
                        gaps.add((relative, reference, value))

                if path.suffix == ".json":
                    structured(json_file(path), "form", add)
                elif path.suffix == ".py":
                    issues = Counter()
                    read_python(path, add, issues)
                    if issues:
                        raise ValueError(f"Registry source extraction failed: {relative}: {issues}")
                else:
                    read_javascript(path, add, native_js)
    if gaps != REGISTRY_EXCEPTIONS:
        raise AssertionError(f"Registry translation gaps changed: new {sorted(gaps - REGISTRY_EXCEPTIONS)}, "
                             f"reviewed gaps resolved {sorted(REGISTRY_EXCEPTIONS - gaps)}")
    return {"forms": sum(map(len, REGISTRY_FORMS.values())), "checked_occurrences": checked,
            "reviewed_nonlocalized": [{"path": path, "reference": reference, "source": source}
                                      for path, reference, source in sorted(gaps)]}


def scan_source_catalogues(apps):
    revisions = json.loads((ROOT / "deploy/stack.lock.json").read_text())["apps"]
    merged, owners, per_app = {}, {}, {}
    for name in APP_ORDER[:-1]:
        check_pinned_catalogue_source(apps, name, revisions[name]["commit"])
        current = layer(apps / name / name)
        per_app[name] = {"keys": len(current), "damaged": len(find_problems(current))}
        merged.update(current)
        owners.update(dict.fromkeys(current, name))
    upstream_problems = find_problems(merged)
    rows = repair_rows()
    for row in rows:
        key = flat(row["source"], row["context"])
        prior = merged.get(key)
        observed_sha = hashlib.sha256(prior.encode("utf-8")).hexdigest() if prior is not None else ""
        if observed_sha != row["previous_sha256"]:
            raise ValueError(f"Changed pinned witness: {key}")
        if key in merged and owners[key] != row["app"]:
            raise ValueError(f"Changed pinned provider: {key}")
        if row["previous_kind"] == "garbled" and key not in upstream_problems:
            raise ValueError(f"Expected recognizable pinned corruption: {key}")
        if row["previous_kind"] not in ("garbled", "untranslated"):
            raise ValueError(f"Unknown repair kind: {row['previous_kind']}")
    own = layer(ROOT / "otkrytie", own=True)
    if bad := find_problems(own):
        raise AssertionError(f"Own translation contains damaged values: {bad}")
    if any(own.get(k) != v for k, v in expected_repairs().items()):
        raise AssertionError("Own compiled repair entries differ from manifest")
    merged.update(own)
    assert_effective_catalogue(merged)
    return {"upstream": per_app, "damaged_before_own": len(upstream_problems),
            "own_keys": len(own), "repaired_keys": len(rows),
            "effective_keys": len(merged), "effective_corruption": 0,
            "registry": registry_profile(apps, merged)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apps", type=Path, help="Pinned four-app checkout directory")
    args = parser.parse_args()
    print(json.dumps(scan_source_catalogues(args.apps), ensure_ascii=False, indent=2))

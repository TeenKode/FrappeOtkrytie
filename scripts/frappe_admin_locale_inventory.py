"""Map reviewed native admin/business PO entries to the pinned all-app audit output."""
import argparse
import csv
import io
from pathlib import Path

from babel.messages import pofile

ROOT = Path(__file__).resolve().parents[1]
PO = ROOT / "otkrytie" / "locale" / "ru.po"
SNAPSHOT = ROOT / "docs" / "localization" / "frappe-admin-locale.tsv"
BUSINESS_SNAPSHOT = ROOT / "docs" / "localization" / "organization-hr-locale.tsv"
OPERATIONS_SNAPSHOT = ROOT / "docs" / "localization" / "school-operations-locale.tsv"
COMMON_WORK_SNAPSHOT = ROOT / "docs" / "localization" / "common-native-work-locale.tsv"
STAFF_NAV_SNAPSHOT = ROOT / "docs" / "localization" / "staff-navigation-locale.tsv"
EDU_FILTERS_SNAPSHOT = ROOT / "docs" / "localization" / "education-desk-filters-locale.tsv"
PROFILE_MARKERS = {
    "dev16-encoding-repair": "Otkrytie dev16 encoding repair",
    "dev8-primary-desk": "Otkrytie dev8 primary Desk and known stock defects",
    "dev8-stock-optional": "Otkrytie dev8 reconstructed optional metadata",
    "dev8-hr-unit": "Otkrytie dev8 reconstructed attendance unit",
    "dev8-basic-frappe": "Otkrytie dev8 reconstructed core metadata",
    "dev8-education-core": "Otkrytie dev8 reconstructed Education and native forms",
    "education-desk-filters": "Otkrytie education messages and Desk filters",
    "school-operations": "Otkrytie school operations",
    "common-native-work": "Otkrytie common native work",
    "staff-navigation": "Otkrytie staff navigation and documents",
}
PROFILES = {
    "education-desk-filters": (("frappe/", "erpnext/", "education/"),
                               {"frappe", "erpnext", "education"}, EDU_FILTERS_SNAPSHOT),
    "frappe-admin": (("frappe/",), {"frappe"}, SNAPSHOT),
    "organization-hr": (("erpnext/", "hrms/"), {"erpnext", "hrms"}, BUSINESS_SNAPSHOT),
    "school-operations": (("frappe/", "erpnext/", "hrms/"),
                          {"frappe", "erpnext", "hrms"}, OPERATIONS_SNAPSHOT),
    "common-native-work": (("frappe/", "erpnext/", "hrms/"),
                           {"frappe", "erpnext", "hrms"}, COMMON_WORK_SNAPSHOT),
    "staff-navigation": (("frappe/", "erpnext/", "education/", "hrms/"),
                         {"frappe", "erpnext", "education", "hrms"}, STAFF_NAV_SNAPSHOT),
}
COLUMNS = ("path", "reference", "disposition", "source", "context", "catalog_context", "russian")
DISPOSITIONS = {"visible_metadata", "code_candidate"}


def catalog_keys(po=PO, profile="frappe-admin"):
    prefixes, _, _ = PROFILES[profile]
    # Education packages use education/ source references. The older eleven
    # contextual admin/HR entries already have their own independent guard.
    with po.open("rb") as f:
        catalog = pofile.read_po(f, abort_invalid=True)
    def selected(message):
        markers = set(message.auto_comments).intersection(PROFILE_MARKERS.values())
        marker = PROFILE_MARKERS.get(profile)
        return markers == ({marker} if marker else set())

    return {(m.context or "", m.id): m.string for m in catalog
            if m.id and isinstance(m.id, str) and m.string and not m.fuzzy
            and selected(m)
            and any(path.startswith(prefixes) for path, _ in m.locations)}


def from_audit(path, po=PO, profile="frappe-admin"):
    keys = catalog_keys(po, profile)
    _, allowed_apps, _ = PROFILES[profile]
    rows, seen = [], set()
    with path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            if row["disposition"] not in DISPOSITIONS or row["origin"] != "otkrytie":
                continue
            text = row["text"].strip() if row["normalize"] == "True" else row["text"]
            ctx = row["context"]
            flags = row["flags"].split(",")
            key = (ctx if "exact_context" in flags else "", text)
            if key not in keys:
                continue
            shared_company = profile == "organization-hr" and key == ("", "Company")
            if (row["app"] not in allowed_apps and not shared_company) or row["status"] != "app_local":
                raise ValueError(f"Unreviewed cross-app effect or non-Russian translation: {row}")
            if row["russian"] != keys[key]:
                raise ValueError(f"Effective translation differs for {key!r}: {row}")
            seen.add(key)
            rows.append((row["path"], row["reference"], row["disposition"], key[1], ctx, key[0], row["russian"]))
    if missing := keys.keys() - seen:
        raise ValueError(f"Missing exact reviewed native occurrences for {sorted(missing)!r}")
    return sorted(set(rows))


def format_tsv(rows):
    f = io.StringIO(newline="")
    writer = csv.writer(f, delimiter="\t", lineterminator="\n")
    writer.writerow(COLUMNS)
    writer.writerows(rows)
    return f.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit_rows", type=Path, help="Rows from native_locale_audit.py on the pinned source")
    parser.add_argument("--profile", choices=PROFILES, default="frappe-admin")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    text = format_tsv(from_audit(args.audit_rows, profile=args.profile))
    if args.check:
        _, _, snapshot = PROFILES[args.profile]
        if text != snapshot.read_text(encoding="utf-8"):
            raise SystemExit(f"Scoped {args.profile} snapshot differs from pinned source audit")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()

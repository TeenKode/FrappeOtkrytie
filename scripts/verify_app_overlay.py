"""Ensure a local app overlay preserved the existing Bench packages and layers."""
import json
from pathlib import Path
import sys

REQUIRED = {"frappe", "erpnext", "education", "hrms"}


def evaluate(before, after, layers, version):
    before = {row["app"]: row for row in before}
    after = {row["app"]: row for row in after}
    if not REQUIRED <= before.keys() or "otkrytie" in before or "otkrytie" not in after:
        raise ValueError("Expected unmodified upstream stack and one added app")
    if after.pop("otkrytie")["version"] != version or after != before:
        raise ValueError("Another app's version, branch or recorded commit changed")
    original, candidate = layers
    if not original or len(candidate) <= len(original) or candidate[:len(original)] != original:
        raise ValueError("Local overlay did not preserve the original OCI filesystem layers")


if __name__ == "__main__":
    before, after, layers, version = sys.argv[1:]
    evaluate(json.loads(Path(before).read_text()), json.loads(Path(after).read_text()),
             [json.loads(line) for line in Path(layers).read_text().splitlines()], version)
    print("Existing application versions and original image layers unchanged; added only otkrytie.")

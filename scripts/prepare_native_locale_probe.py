"""Prepare a temporary checkout for the stock Desk proof; not an installer or release step."""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from babel.messages.pofile import read_po

from native_locale_audit import PLACEHOLDER


def merge_probe(target, candidate):
    with target.open("rb") as f:
        project = read_po(f, abort_invalid=True)
    with candidate.open("rb") as f:
        fragment = read_po(f, abort_invalid=True)
    added = 0
    for msg in fragment:
        if not msg.id:
            continue
        if (msg.fuzzy or not msg.context or msg.pluralizable or not msg.string
                or Counter(PLACEHOLDER.findall(msg.id)) != Counter(PLACEHOLDER.findall(msg.string))):
            raise ValueError("Probe fragments must be complete contextual entries with stable placeholders")
        if project.get(msg.id, msg.context):
            raise ValueError(f"Review the existing project context before overlaying {msg.id!r}")
        added += 1
    if not added:
        raise ValueError("No contextual entries to test")
    original = target.read_bytes()
    blocks = candidate.read_bytes().split(b"\n\n", 1)
    if len(blocks) != 2:
        raise ValueError("Expected a standalone PO header and candidate entries")
    target.write_bytes(original.rstrip() + b"\n\n" + blocks[1])
    print(f"Temporary synthetic catalogue contains {added} new contextual entries.")


def hook_probe(script):
    old = script.read_text(encoding="utf-8")
    stop = "    finally:\n        browser.close()"
    if old.count(stop) != 1:
        raise ValueError("The reused synthetic Chromium entry point changed; review before adapting")
    inject = (
        "        from native_locale_probe import verify_native_admin_candidate\n"
        "        verify_native_admin_candidate(page, language)\n"
    )
    script.write_text(old.replace(stop, inject + stop), encoding="utf-8")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("scratch_checkout", type=Path)
    args = p.parse_args()
    root = args.scratch_checkout.resolve()
    if root == Path(__file__).resolve().parents[1] or not (root / ".git").exists():
        raise SystemExit("Pass the separate temporary checkout, never the source working tree.")
    merge_probe(root / "otkrytie/locale/ru.po", root / "docs/localization/native-admin-ru-candidate.po")
    hook_probe(root / "scripts/form_smoke.py")


if __name__ == "__main__":
    main()

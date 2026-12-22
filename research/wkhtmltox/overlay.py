"""Prepare a fail-closed local overlay of the pinned vendor packaging checkout."""

import json
from pathlib import Path
import re
import shutil
import sys

import yaml

MARKER = "OTKRYTIE_QT_SOURCE_RELINK_PROBE_83"


def replace_once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise ValueError(f"Expected one occurrence of {old!r}")
    return source.replace(old, new, 1)


def overlay(lock, packaging, ca, jobs):
    if not 1 <= jobs <= 4:
        raise ValueError("Expected a bounded parallelism of 1-4")
    for image in ("debian", "fpm"):
        if not re.fullmatch(r"[a-z/]+@sha256:[0-9a-f]{64}", lock[image]):
            raise ValueError(f"Expected immutable digest: {image}")
    if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", lock["snapshot"]):
        raise ValueError("Expected immutable snapshot timestamp")
    expected = lock["inrelease"]
    suites = {"bookworm": "debian", "bookworm-security": "debian-security"}
    if expected.keys() != suites.keys() or any(not re.fullmatch(r"[0-9a-f]{64}", h) for h in expected.values()):
        raise ValueError("Expected suite-specific InRelease digests")
    docker = packaging / "docker"
    recipe = packaging / "build.yml"
    settings = yaml.safe_load(recipe.read_text())
    if settings["docker-targets"]["bookworm"]["args"]["from"] != "debian:bookworm":
        raise ValueError("Vendor Debian base changed")
    # Use the same vendor helper; the overlay only pins inputs and observes linking.
    settings["docker-prefix"] = "otkrytie-wkhtml-compiler:"
    settings["docker-targets"]["bookworm"]["args"]["from"] = lock["debian"]
    settings["fpm-image"] = lock["fpm"]
    recipe.write_text(yaml.safe_dump(settings, sort_keys=False))
    build = packaging / "build"
    body = replace_once(build.read_text(), "dshell('/tgt/qt', 'make -j%d' % multiprocessing.cpu_count())", f"dshell('/tgt/qt', 'make -j{jobs}')")
    body = replace_once(body, "/src/wkhtmltopdf.pro CONFIG+=silent", "/src/wkhtmltopdf.pro CONFIG-=silent")
    build.write_text(body)
    (docker / "otkrytie-snapshot.list").write_text("".join(
        f"deb [check-valid-until=no signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] "
        f"https://snapshot.debian.org/archive/{archive}/{lock['snapshot']}/ {suite} main\n"
        for suite, archive in suites.items()))
    shutil.copyfile(ca, docker / "otkrytie-snapshot-ca.pem")
    (docker / "otkrytie-inrelease.sha256").write_text("".join(f"{h} {k}\n" for k, h in expected.items()))
    (docker / "otkrytie-check-snapshot.sh").write_text("""#!/bin/sh
set -eu
while read -r digest suite; do
    set -- /var/lib/apt/lists/*_dists_"$suite"_InRelease
    test "$#" = 1 && test -f "$1"
    printf '%s  %s\\n' "$digest" "$1" | sha256sum --check -
done < /tmp/otkrytie-inrelease.sha256
""")
    dockerfile = docker / "Dockerfile.debian"
    d = replace_once(dockerfile.read_text(), "FROM ${from}\n", """FROM ${from}
COPY otkrytie-snapshot.list /tmp/otkrytie-snapshot.list
COPY --chmod=0444 otkrytie-snapshot-ca.pem /tmp/otkrytie-snapshot-ca.pem
COPY otkrytie-inrelease.sha256 /tmp/otkrytie-inrelease.sha256
COPY otkrytie-check-snapshot.sh /tmp/otkrytie-check-snapshot.sh
RUN rm -f /etc/apt/sources.list /etc/apt/sources.list.d/* \\
    && install -m 0644 /tmp/otkrytie-snapshot.list /etc/apt/sources.list \\
    && printf 'Acquire::https::CaInfo "/tmp/otkrytie-snapshot-ca.pem";\\nAcquire::Retries "3";\\n' > /etc/apt/apt.conf.d/99otkrytie-snapshot
""")
    d = replace_once(d, "RUN apt-get update && apt-get install",
                     "RUN apt-get update && sh /tmp/otkrytie-check-snapshot.sh && apt-get install")
    d = replace_once(d, "    && rm -rf /var/lib/apt/lists/*",
                     "    && mkdir -p /usr/local/share/otkrytie-research \\\n"
                     "    && dpkg-query -W > /usr/local/share/otkrytie-research/compiler-packages.tsv \\\n"
                     "    && rm -rf /var/lib/apt/lists/*")
    dockerfile.write_text(d)


def mark(qt):
    target = qt / "src/gui/painting/qprintengine_pdf.cpp"
    target.write_text(replace_once(target.read_text(),
        'printString(QString::fromLatin1("Qt " QT_VERSION_STR));',
        f'printString(QString::fromLatin1("Qt " QT_VERSION_STR " {MARKER}"));'))


if __name__ == "__main__":
    _, mode, *args = sys.argv
    if mode == "overlay" and len(args) == 4:
        lock, packaging, ca, jobs = args
        overlay(json.loads(Path(lock).read_text()), Path(packaging), Path(ca), int(jobs))
    elif mode == "mark" and len(args) == 1:
        mark(Path(args[0]))
    else:
        raise SystemExit("Invalid overlay invocation")

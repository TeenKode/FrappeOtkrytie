"""Produce exact Debian source package lookup references; not a compliance assessment."""
import csv
from pathlib import Path
import sys
from urllib.parse import quote


def source_rows(path):
    sources = set()
    with Path(path).open(newline="") as src:
        for binary, version, source, source_version in csv.reader(src, delimiter="\t"):
            if not all((binary, version, source, source_version)):
                raise ValueError(f"Undetermined source package: {binary!r}")
            sources.add((source, source_version))
    if not sources:
        raise ValueError("Empty Debian package inventory")
    for name, version in sorted(sources):
        yield name, version, f"https://snapshot.debian.org/package/{quote(name, safe='')}/{quote(version, safe='')}/"


if __name__ == "__main__":
    output = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    output.writerow(["source_package", "source_version", "debian_snapshot"])
    output.writerows(source_rows(sys.argv[1]))

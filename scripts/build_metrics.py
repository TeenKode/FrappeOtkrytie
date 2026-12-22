"""Summarize plain BuildKit events without copying command output into CI artifacts."""
import argparse
import os
from pathlib import Path
import re

INSTRUCTION = re.compile(r"^#(\d+) \[(?:stage-\d+|builder|backend)\s+\d+/\d+\] (RUN|COPY|WORKDIR) (.*)")
FINISH = re.compile(r"^#(\d+) (CACHED|DONE)(?: ([\d.]+)s)?$")
EXPORT = re.compile(r"^#(\d+) exporting to image$")
LAYER = re.compile(r"^#\d+ exporting layers ([\d.]+)s done$")


def parse(lines):
    instructions, results, phases = set(), {}, {}
    layers = None
    for raw in lines:
        line = raw.rstrip()
        if m := INSTRUCTION.match(line):
            vertex, op, args = m.groups()
            instructions.add(vertex)
            if op == "RUN" and ("id=apps_json" in args or "bench init" in args):
                phases["bench-init"] = vertex
            elif op == "RUN" and ("from=school" in args or "file:///tmp/otkrytie" in args):
                phases["school-install"] = vertex
            elif op == "COPY" and "--from=builder" in args and "/home/frappe/frappe-bench" in args:
                phases["runtime-copy"] = vertex
        elif m := FINISH.match(line):
            results[m[1]] = ("hit" if m[2] == "CACHED" else "executed", m[3])
        elif m := EXPORT.match(line):
            phases["image-export"] = m[1]
        elif m := LAYER.match(line):
            layers = m[1]
    counts = {state: sum(results.get(v, ("unknown",))[0] == state for v in instructions)
              for state in ("hit", "executed", "unknown")}
    return counts, {name: results.get(v, ("unknown", None)) for name, v in phases.items()}, layers


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for field in ("log", "image", "key", "elapsed"):
        p.add_argument(field)
    args = p.parse_args()
    with Path(args.log).open(errors="replace") as src:
        counts, phases, layers = parse(src)
    details = [f"Build {args.image}: {args.elapsed}s; bench-key={args.key}",
               f"RUN/COPY/WORKDIR: {counts['hit']} cached / {counts['executed']} executed / {counts['unknown']} unknown"]
    for name in ("bench-init", "school-install", "runtime-copy", "image-export"):
        if name == "school-install" and name not in phases:
            continue
        state, duration = phases.get(name, ("not reported", None))
        details.append(f"{name}: {state}" + (f" {duration}s" if duration is not None else ""))
    details.append(f"exporting layers: {layers + 's' if layers else 'not reported'}")
    print("\n".join(details))
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a") as out:
            print("\n```text\n" + "\n".join(details) + "\n```", file=out)


if __name__ == "__main__":
    main()

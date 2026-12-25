"""Release engineering: immutable channel history and cumulative migration contract."""
import hashlib
import json
import re
from pathlib import Path
import subprocess
import sys

from app_release_guard import approval, compatibility, require, sequence, valid_hex, COMMIT, SHA
from app_update_locale import fingerprints

MANIFEST = "deploy/app-only/release-approved.json"
POLICY = "deploy/app-only/migration-policy.json"
EMPTY = {"schema": 1, "boundaries": []}


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def number(version):
    return sequence(version)


def releases(candidate, rev="HEAD"):
    end = number(candidate)
    found = {}
    for commit in git("log", "--first-parent", "--format=%H", rev, "--", MANIFEST).splitlines():
        require(valid_hex(COMMIT, commit), "Invalid activation commit")
        record = approval(json.loads(git("show", commit + ":" + MANIFEST)))
        version = record["version"]
        if number(version) >= end:
            continue
        require(version not in found, "Duplicate historical approval: " + version)
        wheel = f"otkrytie-{version}-py3-none-any.whl"
        found[version] = dict(previous_version=version, tag=record["tag"], activation=commit,
                              source_revision=record["source_revision"], wheel=wheel, wheel_sha256=record["files"][wheel],
                              source_archive=f"otkrytie-{version}.tar.gz",
                              source_archive_sha256=record["files"][f"otkrytie-{version}.tar.gz"],
                              checksum_manifest_sha256=record["files"]["SHA256SUMS"])
    require(len(found) == end - 1, "Missing published predecessor in first-parent history")
    return {f"0.1.0.dev{n}": found[f"0.1.0.dev{n}"] for n in range(1, end)}


def history(target, rev="HEAD"):
    return {v: dict(tag=p["tag"], activation=p["activation"], source=p["source_revision"],
                    wheel=p["wheel_sha256"], sums=p["checksum_manifest_sha256"])
            for v,p in releases(target, rev).items()}


def policy(rev):
    return json.loads(git("show", rev + ":" + POLICY))


def patch_sections(raw):
    # Native Frappe patch files accept sectionless patches and pre/post-model
    # sync. Check exact ordered patch identifiers, not version-specific guesses.
    sections = {"pre_model_sync": [], "post_model_sync": []}
    current = sections["pre_model_sync"]
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line in ("[pre_model_sync]", "[post_model_sync]"):
            current = sections[line[1:-1]]
            continue
        require(re.fullmatch(r"otkrytie\.patches\.[A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*)*",line),
                "Use a new, unique otkrytie.patches module, not aliases, inline execute or unknown sections")
        current.append(line)
    require(len(set(sections["pre_model_sync"]+sections["post_model_sync"])) ==
            len(sections["pre_model_sync"]+sections["post_model_sync"]), "Duplicate migration patch identifier")
    return sections


def check_contract(target, rev="HEAD"):
    inputs = releases(target, rev)
    prior = inputs[next(reversed(inputs))]
    previous = approval(json.loads(git("show", prior["activation"] + ":" + MANIFEST)))
    old = previous.get("compatibility", EMPTY)
    new = policy(rev)
    floor = compatibility(new, target)
    require(new["boundaries"][:len(old["boundaries"])] == old["boundaries"],
            "Cannot remove, rewrite or weaken a published critical release boundary")
    added = new["boundaries"][len(old["boundaries"]):]
    require(not added or (len(added) == 1 and added[0]["release"] == target),
            "A newly declared critical boundary must belong to the candidate release")
    # Keep the existing stack pin; changed upstream versions require separate
    # migration review, not a silently wider app-only compatibility claim.
    source = prior["source_revision"]
    require(git("show",source+":deploy/stack.lock.json") == git("show",rev+":deploy/stack.lock.json"),
            "Upstream stack change requires a separate release line and reviewed migration")
    # Existing patch IDs must remain in their old section/order; do not edit
    # previously released patch modules. Native Patch Log executes new IDs
    # once and will not rerun existing successful ones.
    old_sections = patch_sections(git("show", source+":otkrytie/patches.txt"))
    new_sections = patch_sections(git("show", rev+":otkrytie/patches.txt"))
    for name, entries in old_sections.items():
        require(new_sections[name][:len(entries)] == entries,
                "Previously released patches were removed, reordered or renamed")
    for identifier in (item for rows in new_sections.values() for item in rows):
        patch_file = identifier.replace(".", "/") + ".py"
        require(git("ls-tree", rev, "--", patch_file).startswith("100644 blob "),
                "Migration ID must name an ordinary tracked Python patch file")
    changed = git("diff", "--name-only", "--diff-filter=MDTR", source, rev, "--", "otkrytie/patches").splitlines()
    require(not changed, "Previously released patch code was changed or removed; add a new patch ID")
    require(floor in inputs, "Minimum compatible source is not an actual published release")
    return floor


def check_manifest(record):
    a = approval(record)
    if a["schema"] == 2:
        s, h = a["source_revision"], a["audited_head"]
        require(a["history"] == history(a["version"], s) == history(a["version"], h),
                "Activation history differs from published identities on tested source tree")
        require(a["compatibility"] == policy(s) == policy(h),
                "Activation compatibility differs from tested critical boundaries")
        require(check_contract(a["version"], s) == check_contract(a["version"], h),
                "Tested compatibility contract differs")


def representative_sources(version, candidate_wheel, prior_wheel, rev="HEAD"):
    floor = check_contract(version, rev)
    inputs = releases(version, rev)
    latest = next(reversed(inputs))
    expected = inputs[latest]["wheel_sha256"]
    prev = prior_wheel.read_bytes()
    require(hashlib.sha256(prev).hexdigest() == expected, "Predecessor profile input differs from published wheel")
    require(candidate_wheel.name == f"otkrytie-{version}-py3-none-any.whl", "Wrong tested target wheel")
    # Exact normalized contents, not path-only or version comparisons. A
    # change in policy even with otherwise identical bytes needs oldest test.
    unchanged = False
    try:
        unchanged = fingerprints(prev, latest)[0] == fingerprints(candidate_wheel.read_bytes(), version)[0]
    except Exception:
        pass  # unknown profile means full representative checks
    new = policy(rev)
    old = approval(json.loads(git("show", inputs[latest]["activation"]+":"+MANIFEST))).get("compatibility", EMPTY)
    if floor == latest or (unchanged and new == old and number(version) > 10):
        return [latest]
    return [floor, latest]


def verify_results(version, proof, candidate_wheel, prior_wheel, head=None):
    inputs = releases(version)
    expected = {v:[inputs[v]["source_revision"], inputs[v]["wheel_sha256"]]
                for v in representative_sources(version, candidate_wheel, prior_wheel)}
    wheel = hashlib.sha256(candidate_wheel.read_bytes()).hexdigest()
    target = head or git("rev-parse", "HEAD")
    require(valid_hex(COMMIT, target) and valid_hex(SHA, wheel), "Invalid acceptance target")
    received = {}
    for line in proof.read_text().splitlines():
        row = line.split()
        require(len(row) == 6, "Invalid completed migration receipt")
        old, src, digest, new, dst, target_digest = row
        require(old not in received and new == version and (dst, target_digest) == (target, wheel),
                "Duplicate receipt or target differs from tested artifact")
        received[old] = [src, digest]
    require(received == expected, "Missing representative direct upgrade and isolated restore")


def main(args):
    mode, *params = args
    if mode == "verify" and len(params) == 4:
        verify_results(params[0], *map(Path,params[1:]))
    elif mode == "check" and len(params) == 1:
        check_manifest(json.loads(Path(params[0]).read_bytes()))
    elif mode == "metadata" and len(params) == 1:
        check_contract(params[0])
        print(json.dumps(dict(history=history(params[0]),compatibility=policy("HEAD")), separators=(",", ":")))
    elif mode == "representatives" and len(params) == 3:
        print("\n".join(representative_sources(params[0], Path(params[1]), Path(params[2]))))
    elif mode == "previous" and len(params) == 1:
        inputs = releases(params[0])
        print(json.dumps(inputs[next(reversed(inputs))]))
    elif mode == "source" and len(params) == 2:
        print(json.dumps(releases(params[0])[params[1]]))
    else:
        raise ValueError("Unknown compatibility command")


if __name__ == "__main__":
    main(sys.argv[1:])

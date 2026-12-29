"""Classify a PR by actual git objects; only an exact release activation can reuse evidence."""
import ast
import json
from pathlib import Path
import re
import subprocess
import sys
from app_release_guard import REPO, REQUIRED_STEPS, UPGRADE_STEP, approval, check_actions, require

MANIFEST = "deploy/app-only/release-approved.json"
# A source predating this CI-only change may still be activated, but no intervening
# app, build recipe, updater, source lock, publication code or manifest drift is allowed.
ONLY_TEST = frozenset({
    ".github/workflows/foundation.yml", "scripts/activation_ci.py", "scripts/activation_ci.sh",
    "scripts/form_smoke.py", "scripts/form_smoke_readiness.py",
    "tests/test_activation_ci.py", "tests/test_form_smoke_readiness.py", "docs/CI_PERFORMANCE.md",
})


def git(*args):
    return subprocess.check_output(["git", *args])


def oid(s):
    require(isinstance(s, str) and re.fullmatch(r"[0-9a-f]{40}", s), "Expected a full git ID")
    return s


def commit(s):
    require(git("rev-parse", oid(s)+"^{commit}").decode().strip() == s, "Expected commit object")
    return s


def diff(a, b):
    return {p.decode() for p in git("diff", "--no-renames", "--name-only", "-z", a, b, "--").split(b"\0") if p}


def strict(raw):
    def unique(pairs):
        require(len(dict(pairs)) == len(pairs), "Duplicate JSON field")
        return dict(pairs)
    return json.loads(raw, object_pairs_hook=unique)


def route(event, event_name):
    if event_name != "pull_request":
        return "full"
    pr = event["pull_request"]
    base, head = commit(pr["base"]["sha"]), commit(pr["head"]["sha"])
    require(git("rev-parse", "HEAD").decode().strip() == head, "Checkout is not the event head")
    common = git("merge-base", base, head).decode().strip()
    changed = diff(common, head)
    # Only Markdown under docs/ is outside the distributed package. README
    # is package metadata. Never infer scope from GitHub's truncated file list.
    if MANIFEST not in changed and changed and (
        pr["draft"] is True or all(p.startswith("docs/") and p.endswith(".md") for p in changed)
    ):
        return "quick"
    if changed != {MANIFEST}:
        return "full"
    require(common == base and pr["base"]["ref"] == "main" and pr["draft"] is False and
            all(pr[k]["repo"]["full_name"] == REPO for k in ("base","head")), "Unverified activation PR base/head or draft")
    return "activation"


def verify_git(base, head):
    commit(base); commit(head)
    require(git("merge-base",base,head).decode().strip() == base and diff(base,head)=={MANIFEST},
            "Activation must be based on main and change exactly one file")
    require(git("ls-tree",head,"--",MANIFEST).startswith(b"100644 blob "), "Expected a regular manifest")
    a, old = (approval(strict(git("show", c+":"+MANIFEST))) for c in (head,base))
    previous, seq = old["version"].split(".dev")
    require(a["version"] == f"{previous}.dev{int(seq)+1}", "Not the adjacent app-only release")
    source, audited = commit(a["source_revision"]), commit(a["audited_head"])
    require(git("merge-base",source,base).decode().strip() == source and diff(source,base)<=ONLY_TEST,
            "Source is not an unchanged runtime ancestor of the activation base")
    require(git("rev-parse",source+"^{tree}") == git("rev-parse",audited+"^{tree}"),
            "Merged source tree differs from the tested tree")
    require(audited in git("show","-s","--format=%P",source).decode().split(), "Source did not merge the tested head")
    module = ast.parse(git("show",source+":otkrytie/__init__.py"))
    versions = [ast.literal_eval(n.value) for n in module.body if isinstance(n,ast.Assign) and
                any(isinstance(t,ast.Name) and t.id=="__version__" for t in n.targets)]
    require(versions==[a["version"]], "Source package version differs")
    if a["schema"] == 2:
        from release_route_matrix import check_manifest
        check_manifest(a)
    return a


def verified_pr(a, pages):
    matches=[p for group in pages for p in group if p.get("merge_commit_sha")==a["source_revision"] and
             p.get("state")=="closed" and p.get("merged_at") and p.get("draft") is False and
             p["base"]["ref"]=="main" and p["head"]["sha"]==a["audited_head"] and
             all(p[k]["repo"]["full_name"]==REPO for k in ("base","head"))]
    require(len(matches)==1,"No unique non-draft merged main PR for exact tested head and source")

# This gate substitutes for a complete ordinary Foundation run, so require all
# product-validation steps, not merely the publication gate's minimal subset.
FULL_STEPS = REQUIRED_STEPS | {UPGRADE_STEP,
    "Resolve official recipe lock", "Install test-only dependencies in a temporary environment",
    "Validate package, catalogue and build recipe", "Build the locked four-app base once on this runner",
    "Verify and install pinned inventory scanner", "Verify clean site and inventory of the same wheel-backed candidate",
}


def full_actions(a, run, jobs, artifact):
    check_actions(a, run, jobs, artifact)
    job = next(j for j in jobs["jobs"] if j["name"] == "clean-site")
    require((job.get("run_id"), job.get("run_attempt"), job.get("head_sha"), job.get("status")) ==
            (a["workflow_run_id"], a["workflow_attempt"], a["audited_head"], "completed"),
            "Foundation job does not belong to the specified run attempt and head")
    for name in FULL_STEPS:
        matched = [(s.get("status"), s.get("conclusion")) for s in job["steps"] if s["name"] == name]
        require(matched == [("completed", "success")], "Missing complete successful Foundation step: "+name)


if __name__ == "__main__":
    mode,*args=sys.argv[1:]
    if mode=="route" and len(args)==2:
        print(route(strict(Path(args[0]).read_bytes()),args[1]))
    elif mode=="git" and len(args)==2:
        verify_git(*args)
    elif mode=="actions" and len(args)==4:
        a, run, jobs, artifact = (strict(Path(p).read_bytes()) for p in args)
        full_actions(approval(a), run, jobs, artifact)
    elif mode=="pr" and len(args)==2:
        verified_pr(approval(strict(Path(args[0]).read_bytes())),strict(Path(args[1]).read_bytes()))
    else:
        raise SystemExit("Unknown command")

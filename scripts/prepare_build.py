"""Render a digest-pinned variant of the official layered recipe. No network or pushes."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[1]
LOCK = json.loads((ROOT / "deploy/stack.lock.json").read_text())


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def export(repo, rev, dest, *paths):
    with tarfile.open(fileobj=io.BytesIO(git(repo, "archive", rev, "--", *paths))) as tar:
        tar.extractall(dest, filter="data")


def once(source, before, after):
    if source.count(before) != 1:
        raise ValueError(f"Unexpected upstream recipe: {before!r}")
    return source.replace(before, after, 1)


def bench_inputs(lock):
    """Only pinned inputs to the upstream build, never site or school application state."""
    return [{"url": f"https://github.com/frappe/{name}", "branch": lock["apps"][name]["tag"]}
            for name in ("erpnext", "education", "hrms")]


def bench_key(lock, manifest, platform):
    # BuildKit excludes the contents of secret mounts. Include the actual generated
    # public manifest, not a parallel list of assumed URLs/branches.
    data = {"schema": 1, "recipe": lock["frappe_docker"], "platform": platform,
            "frappe_url": "https://github.com/frappe/frappe", "apps_json": manifest,
            "apps": lock["apps"], "build": lock["images"]["build"], "base": lock["images"]["base"]}
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def render(source, lock, *, baseline=False):
    for name in ("build", "base"):
        image = lock["images"][name]
        if not re.fullmatch(rf"frappe/{name}@sha256:[0-9a-f]{{64}}", image):
            raise ValueError(f"Invalid {name} image")
        source = once(source, "\u0024{FRAPPE_IMAGE_PREFIX}/" + name + ":\u0024{FRAPPE_BRANCH}", image)
    checks = []
    for app in ("frappe", "erpnext", "education", "hrms"):
        rev = lock["apps"][app]["commit"]
        if not re.fullmatch("[0-9a-f]{40}", rev):
            raise ValueError(f"Invalid {app} commit")
        checks.append(f'test "$(git -C apps/{app} rev-parse HEAD)" = "{rev}"')
    # Reject a moved release tag before deleting upstream Git metadata.
    marker = "find apps -mindepth 1"
    source = once(source, marker, " && \\\n    ".join(checks) + " && \\\n    " + marker)
    source = once(source, 'USER root\n# Keep the frontend in sync', 'USER root\nCOPY notices/ /usr/share/doc/frappe-otkrytie/\n# Keep the frontend in sync')
    if baseline:
        return source
    # Bench normally clones apps. Make a local, credential-free repository from
    # the exact candidate's source instead of looking up a moving PR branch.
    marker = "FROM " + lock["images"]["base"] + " AS backend"
    install = r"""
RUN --mount=type=bind,from=school,source=/,target=/opt/snapshot \
    cp -R /opt/snapshot /tmp/otkrytie && cd /tmp/otkrytie && \
    git init -b candidate && git add . && \
    git -c user.name=builder -c user.email=builder@example.invalid commit -qm snapshot && \
    cd /home/frappe/frappe-bench && \
    bench get-app --skip-assets file:///tmp/otkrytie && \
    bench build --app otkrytie && \
    test -s sites/assets/locale/ru/LC_MESSAGES/otkrytie.mo && \
    rm -rf apps/otkrytie/.git && \
    chmod -R g=u apps/otkrytie sites/assets

"""
    return once(source, marker, install + marker)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("upstream", type=Path, help="official frappe_docker Git checkout")
    p.add_argument("out", type=Path, help="new temporary output directory")
    p.add_argument("--platform", default="linux/amd64", choices=["linux/amd64"])
    p.add_argument("--baseline", action="store_true", help="build only the locked four upstream apps")
    args = p.parse_args()
    upstream_rev = git(args.upstream, "rev-parse", "HEAD").decode().strip()
    if upstream_rev != LOCK["frappe_docker"]:
        raise SystemExit("frappe_docker does not match deploy/stack.lock.json")
    dst = args.out
    dst.mkdir(parents=True, exist_ok=False)
    export(args.upstream, upstream_rev, dst / "docker", "images/layered/Containerfile", "resources/core")
    rev = git(ROOT, "rev-parse", "HEAD").decode().strip()
    notices = dst / "docker/notices"
    notices.mkdir()
    (notices / "frappe_docker.LICENSE").write_bytes(git(args.upstream, "show", f"{upstream_rev}:LICENSE"))
    (notices / "THIRD_PARTY_NOTICES.md").write_bytes(git(ROOT, "show", f"{rev}:THIRD_PARTY_NOTICES.md"))
    paths = ["README.md", "pyproject.toml", "otkrytie"]
    if git(ROOT, "ls-tree", "--name-only", rev, "--", "LICENSE").strip():
        paths.append("LICENSE")
        if not args.baseline:
            (notices / "LICENSE").write_bytes(git(ROOT, "show", f"{rev}:LICENSE"))
    export(ROOT, rev, dst / "school", *paths)
    path = dst / "docker/images/layered/Containerfile"
    path.write_text(render(path.read_text(), LOCK, baseline=args.baseline))
    manifest = bench_inputs(LOCK)
    (dst / "apps.json").write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n")
    (dst / "bench-key").write_text(bench_key(LOCK, manifest, args.platform) + "\n")
    print(f"School source: {rev}; official recipe: {upstream_rev}")


if __name__ == "__main__":
    main()

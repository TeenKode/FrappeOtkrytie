import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from scripts.app_release_guard import ARTIFACT, REPO, REQUIRED_STEPS, UPGRADE_STEP, WORKFLOW, approval, check_actions, check_asset_listing, compare_artifact

ROOT = Path(__file__).resolve().parents[1]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def synthetic(root):
    payload = {"otkrytie-0.1.0.dev1-py3-none-any.whl": b"app-only wheel",
               "otkrytie-0.1.0.dev1.tar.gz": b"app-only source"}
    payload["SHA256SUMS"] = "".join(f"{sha(data)}  {name}\n" for name, data in sorted(payload.items())).encode()
    dist = root / "dist"
    dist.mkdir()
    archive = root / "tested.zip"
    with ZipFile(archive, "w") as z:
        for name, data in payload.items():
            (dist / name).write_bytes(data)
            z.writestr(name, data)
    record = {"schema": 1, "approved": True, "version": "0.1.0.dev1", "tag": "app-v0.1.0-dev.1",
              "source_revision": "a"*40, "audited_head": "b"*40,
              "workflow_run_id": 41, "workflow_attempt": 2, "artifact_id": 61,
              "artifact_sha256": sha(archive.read_bytes()), "files": {name: sha(data) for name, data in payload.items()}}
    return record, dist, archive


class AppReleaseGuardTests(unittest.TestCase):
    def test_accepts_only_exact_app_payload(self):
        with TemporaryDirectory() as d:
            record, dist, archive = synthetic(Path(d))
            compare_artifact(approval(record), dist, archive)
            with self.assertRaisesRegex(ValueError, "tag"):
                approval(dict(record, tag="v0.1.0-dev.1"))
            (dist / "image.tar").write_bytes(b"not an app payload")
            with self.assertRaisesRegex(ValueError, "filenames"):
                compare_artifact(record, dist, archive)

    def test_rejects_modified_ci_payload_even_if_container_sha_is_reapproved(self):
        with TemporaryDirectory() as d:
            record, dist, archive = synthetic(Path(d))
            with ZipFile(archive, "w") as z:
                for f in dist.iterdir():
                    z.writestr(f.name, b"changed source" if f.name.endswith(".tar.gz") else f.read_bytes())
            record["artifact_sha256"] = sha(archive.read_bytes())
            with self.assertRaisesRegex(ValueError, "differs from tested payload"):
                compare_artifact(record, dist, archive)

    def test_exact_run_verified_and_skipped_adoption_is_not_green(self):
        with TemporaryDirectory() as d:
            a, _, archive = synthetic(Path(d))
            run = {"id": 41, "run_attempt": 2, "head_sha": a["audited_head"], "event": "pull_request",
                   "path": WORKFLOW, "status": "completed", "conclusion": "success",
                   "repository": {"full_name": REPO}, "head_repository": {"full_name": REPO}}
            steps = [{"name": name, "conclusion": "success"} for name in sorted(REQUIRED_STEPS)]
            jobs = {"jobs": [{"name": "clean-site", "conclusion": "success", "steps": steps}]}
            artifact = {"id": 61, "name": ARTIFACT, "expired": False, "size_in_bytes": archive.stat().st_size,
                        "digest": "sha256:" + a["artifact_sha256"],
                        "workflow_run": {"id": 41, "head_sha": a["audited_head"]}}
            check_actions(a, run, jobs, artifact)
            with self.assertRaisesRegex(ValueError, "Action artifact doesn't match"):
                check_actions(a, run, jobs, dict(artifact, id=62))
            with self.assertRaisesRegex(ValueError, "same-repo PR"):
                check_actions(a, dict(run, run_attempt=3), jobs, artifact)
            # A new package must prove the already-installed app path too,
            # not only four-app -> first install adoption.
            a["version"] = "0.1.0.dev2"
            with self.assertRaisesRegex(ValueError, "Installed-version upgrade/rollback"):
                check_actions(a, run, jobs, artifact)
            upgrade = {"name": UPGRADE_STEP, "conclusion": "skipped"}
            steps.append(upgrade)
            with self.assertRaisesRegex(ValueError, "Installed-version upgrade/rollback"):
                check_actions(a, run, jobs, artifact)
            upgrade["conclusion"] = "success"
            check_actions(a, run, jobs, artifact)
            steps[0]["conclusion"] = "skipped"
            with self.assertRaisesRegex(ValueError, "did not run"):
                check_actions(a, run, jobs, artifact)

    def test_checks_actual_paginated_asset_ids_names_sizes_and_sha(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            a, dist, _ = synthetic(root)
            assets = [{"id": index, "name": name, "size": (dist / name).stat().st_size,
                       "state": "uploaded", "digest": "sha256:" + sha256}
                      for index, (name, sha256) in enumerate(a["files"].items(), 1)]
            ids = root / "asset-ids.tsv"
            ids.write_text("".join(f"{item['name']}\t{item['id']}\n" for item in assets))
            check_asset_listing(a, dist, ids, [assets[:2], assets[2:]])
            with self.assertRaisesRegex(ValueError, "extra or missing"):
                check_asset_listing(a, dist, ids, [assets, [{"name": "image.tar"}]])
            for invalid in ({"id": 9}, {"size": 0}, {"digest": "sha256:" + "f"*64}):
                with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "identity, size or digest"):
                    check_asset_listing(a, dist, ids, [[dict(assets[0], **invalid), *assets[1:]]])

    def test_existing_release_or_tag_stops_shell_before_any_write(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            record, dist, _ = synthetic(root)
            cfg = root / "approval.json"
            cfg.write_text(json.dumps(record))
            bin_dir = root / "bin"
            bin_dir.mkdir()

            def fake(name, body):
                path = bin_dir / name
                path.write_text("#!/bin/sh\nset -eu\n" + body)
                path.chmod(0o700)

            fake("git", """case " $* " in
                *" rev-parse HEAD "*) printf '%s\\n' "$GITHUB_SHA";;
                *" merge-base --is-ancestor "*) exit 0;;
                *) exit 39;;
                esac
                """)
            fake("gh", """printf '%s\\n' "$*" >> "$TRACE"
                case " $* " in
                    *"--paginate"*) if [ "$CASE" = release ]; then echo app-v0.1.0-dev.1; fi;;
                    *) exit 42;;
                esac
                """)
            fake("curl", """printf '%s\\n' "$*" >> "$TRACE"
                case "$*" in *"/git/ref/tags/"*) printf 200;; *) exit 43;; esac
                """)
            for case in ("release", "tag"):
                with self.subTest(case=case):
                    trace = root / case
                    env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", CASE=case, TRACE=str(trace),
                               GH_TOKEN="synthetic", GITHUB_ACTIONS="true", GITHUB_REPOSITORY=REPO,
                               GITHUB_REF="refs/heads/main", GITHUB_EVENT_NAME="push", GITHUB_SHA="c"*40)
                    result = subprocess.run(
                        ["bash", str(ROOT / "scripts/publish_app_preview.sh"), str(cfg), str(dist)],
                        env=env, capture_output=True, text=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn("--method POST", trace.read_text())
                    self.assertNotIn("/releases/download/", trace.read_text())
                    self.assertEqual(len(trace.read_text().splitlines()), 1 if case == "release" else 2)

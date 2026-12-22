import copy
import os
from pathlib import Path
import shutil
import signal
import time
import subprocess
import tempfile
import unittest
from scripts.build_metrics import parse
from scripts.prepare_build import LOCK, ROOT, bench_inputs, bench_key


class BuildKeyTests(unittest.TestCase):
    def key(self, lock=LOCK, manifest=None, platform="linux/amd64"):
        return bench_key(lock, bench_inputs(lock) if manifest is None else manifest, platform)

    def test_only_build_inputs_invalidate(self):
        key = self.key()
        for part in ("mariadb", "redis"):
            lock = copy.deepcopy(LOCK)
            lock["images"][part] += "different"
            self.assertEqual(key, self.key(lock))
        for part in ("build", "base"):
            lock = copy.deepcopy(LOCK)
            lock["images"][part] += "different"
            self.assertNotEqual(key, self.key(lock))
        for app in LOCK["apps"]:
            for part in ("commit", "tag"):
                lock = copy.deepcopy(LOCK)
                lock["apps"][app][part] += "different"
                self.assertNotEqual(key, self.key(lock))
        lock = dict(LOCK, frappe_docker="changed")
        self.assertNotEqual(key, self.key(lock))
        self.assertNotEqual(key, self.key(platform="other"))
        manifest = bench_inputs(LOCK)
        manifest[0]["url"] += "-different"
        self.assertNotEqual(key, self.key(manifest=manifest))
        self.assertEqual(key, self.key(manifest=[dict(reversed(list(m.items()))) for m in bench_inputs(LOCK)]))

    def test_interleaved_and_repeated_vertices_not_double_counted(self):
        lines = ["#3 [builder 2/3] RUN --mount=type=secret,id=apps_json,target=/opt/apps.json echo ...",
                 "#3 CACHED", "#4 [backend 2/13] COPY --from=builder /home/frappe/frappe-bench /home/frappe/",
                 "#6 [builder 3/3] RUN --mount=type=bind,from=school ...", "#3 CACHED", "#4 DONE 16.4s",
                 "#6 DONE 3.5s", "#9 exporting to image", "#9 exporting layers 2.1s done", "#9 DONE 2.2s"]
        counts, phases, layers = parse(lines)
        self.assertEqual(counts, {"hit": 1, "executed": 2, "unknown": 0})
        self.assertEqual(phases, {"bench-init": ("hit", None), "runtime-copy": ("executed", "16.4"),
                                  "school-install": ("executed", "3.5"), "image-export": ("executed", "2.2")})
        self.assertEqual(layers, "2.1")


class MandatoryGateTests(unittest.TestCase):
    def test_all_failures_propagate_in_both_schedules(self):
        # Run the very same orchestrator; substitute only the heavyweight test programs.
        with tempfile.TemporaryDirectory() as d:
            scripts = Path(d) / "scripts"
            scripts.mkdir()
            launcher = scripts / "foundation_checks.sh"
            shutil.copy(ROOT / "scripts/foundation_checks.sh", launcher)
            for name in ("inventory", "smoke", "build_image"):
                (scripts / f"{name}.sh").write_text(
                    f'echo {name} >> "$RUNNER_TEMP/visited"\n[[ $FAIL != {name} ]]\n')
            for mode in ("false", "true"):
                for fail in ("", "inventory", "smoke", "build_image"):
                    with self.subTest(mode=mode, fail=fail):
                        visited = Path(d) / "visited"
                        visited.unlink(missing_ok=True)
                        output = Path(d) / "output"
                        output.unlink(missing_ok=True)
                        env = dict(os.environ, RUNNER_TEMP=d, SERIAL_REFERENCE=mode, FAIL=fail,
                                   GITHUB_STEP_SUMMARY="", GITHUB_OUTPUT=str(output))
                        r = subprocess.run(["bash", launcher, ".upstream"], env=env, capture_output=True)
                        self.assertEqual(r.returncode == 0, not fail, r.stderr)
                        called = visited.read_text().splitlines()
                        self.assertEqual(output.exists(), "inventory" in called and fail != "inventory")
                        if output.exists():
                            self.assertEqual(output.read_text().strip(), "inventory_ok=true")
                        if not fail:
                            self.assertCountEqual(called, ["inventory", "smoke", "build_image"])
                            if mode == "true":
                                self.assertEqual(called, ["inventory", "smoke", "build_image"])
                        if fail == "inventory":
                            self.assertNotIn("build_image", called)

    def test_single_base_reused_for_both_gates_and_mismatch_fails_before_testing(self):
        with tempfile.TemporaryDirectory() as d:
            scripts = Path(d) / "scripts"
            scripts.mkdir()
            launcher = scripts / "foundation_checks.sh"
            shutil.copy(ROOT / "scripts/foundation_checks.sh", launcher)
            for name in ("inventory", "smoke"):
                position = 1 if name == "inventory" else 2
                (scripts / f"{name}.sh").write_text(
                    f'[[ ${position} == otkrytie:app-only ]] || exit 2\n'
                    f'echo {name} >> "$RUNNER_TEMP/visited"\n')
            (scripts / "build_image.sh").write_text('exit 2\n')
            docker = scripts / "docker"
            base = "sha256:" + "b" * 64
            docker.write_text("#!/usr/bin/env bash\n"
                              "case \"$4\" in\n"
                              f"  *Id*) echo {base} ;;\n"
                              f"  *base-image-id*) echo \"${{TEST_BASE_LABEL:-{base}}}\" ;;\n"
                              f"  *wheel-sha256*) echo {'c' * 64} ;;\n"
                              "  *) exit 2 ;;\nesac\n")
            docker.chmod(0o755)
            env = dict(os.environ, RUNNER_TEMP=d, GITHUB_STEP_SUMMARY="", GITHUB_OUTPUT="",
                       PATH=f"{scripts}:{os.environ['PATH']}")
            args = ["bash", launcher, ".upstream", "otkrytie:app-only", "--reuse-baseline"]
            passed = subprocess.run(args, env=env, capture_output=True)
            self.assertEqual(passed.returncode, 0, passed.stderr)
            visited = Path(d) / "visited"
            self.assertCountEqual(visited.read_text().splitlines(), ["inventory", "smoke"])
            visited.unlink()
            denied = subprocess.run(args, env=dict(env, TEST_BASE_LABEL="wrong"), capture_output=True)
            self.assertNotEqual(denied.returncode, 0)
            self.assertFalse(visited.exists())

    def test_term_reaches_both_lanes_and_waits_for_cleanup(self):
        with tempfile.TemporaryDirectory() as d:
            scripts = Path(d) / "scripts"
            scripts.mkdir()
            launcher = scripts / "foundation_checks.sh"
            shutil.copy(ROOT / "scripts/foundation_checks.sh", launcher)
            for name in ("inventory", "smoke"):
                (scripts / f"{name}.sh").write_text(
                    f"trap 'sleep 1; echo {name} >> \"$RUNNER_TEMP/cleaned\"' EXIT\n"
                    f"echo {name} >> \"$RUNNER_TEMP/started\"\nsleep 30\n")
            env = dict(os.environ, RUNNER_TEMP=d, SERIAL_REFERENCE="false", GITHUB_STEP_SUMMARY="")
            with subprocess.Popen(["bash", launcher, ".upstream"], env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as p:
                try:
                    deadline = time.monotonic() + 8
                    started = Path(d) / "started"
                    while not started.is_file() or len(started.read_text().splitlines()) != 2:
                        self.assertLess(time.monotonic(), deadline, "both lanes must start")
                        time.sleep(0.025)
                    sent = time.monotonic()
                    p.send_signal(signal.SIGTERM)
                    self.assertEqual(p.wait(timeout=8), 143)
                    self.assertGreaterEqual(time.monotonic() - sent, 0.9, "supervisor exited before cleanup")
                    self.assertCountEqual((Path(d) / "cleaned").read_text().splitlines(), ["inventory", "smoke"])
                finally:
                    if p.poll() is None:
                        p.terminate()

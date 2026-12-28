"""Installed bare command with real Git history, native state lock and transaction/no-op gates; no Docker daemon."""
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"scripts"))
import managed_update as mgr


def git(cwd, *args):
    return subprocess.check_output(["git", "-C", cwd, *args], text=True).strip()


def approval(repo):
    return {"schema": 1, "files": {name: mgr.sha((repo/name).read_bytes()) for name in sorted(mgr.FILES)}}


class ManagedUpdate(unittest.TestCase):
    def test_recovery_and_help_remain_offline_only_release_actions_follow_channel(self):
        for args in ([], ["plan"], ["--tag","tag"], ["--health-ca","/trusted/cert","plan"], ["release"], ["apply","--tag=tag"]):
            self.assertTrue(mgr.follows_channel(args),args)
        for args in (["recover"], ["status"], ["resume","--ack-run","id"], ["--help"], ["set-backup","--backup-dir","release"]):
            self.assertFalse(mgr.follows_channel(args),args)

    def test_reviewed_updater_manifest(self):
        self.assertEqual(json.loads((ROOT/mgr.APPROVAL).read_bytes()), approval(ROOT))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root/"source"
        self.repo.mkdir()
        for name in mgr.FILES:
            p = self.repo/name; p.parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(ROOT/name, p)
        # Replace only external dependencies in the *synthetic* approved runtime. cli.main, validation,
        # actual native same-version no-op and provenance check, ACTIVE and locking stay unmodified.
        self.app = self.repo/"scripts/app_update.py"
        with self.app.open("a") as f:
            f.write('''
def context(): pass

def fixture_state(self):
    rev = os.environ["TEST_REV"]; wheel = "a"*64
    return ({"db":{"Id":"fixture-db"}}, "old", "old", {"org.opencontainers.image.revision":rev,PREFIX+"wheel-sha256":wheel}, "base","old",
            {"frappe":"16","otkrytie":"0.1.0.dev10"}, "sites")
Stack.preflight = fixture_state

def select(tmp, pin=None, *, channel=None):
    marker = json.loads((STATE/"managed.json").read_bytes())
    assert channel == marker["head"] and re.fullmatch(r"[0-9a-f]{40}", channel)
    assert (STATE/"config.json").exists()
    return ({"source_revision":"c"*40, "version":"0.1.0.dev10","tag":"app-v0.1.0-dev.10",
             "files":{"otkrytie-0.1.0.dev10-py3-none-any.whl":"a"*64}}, {"frappe":"16"}, None, None)
def restore_storage(d, cid, **kwargs):
    assert cid=="fixture-db"
    return RestoreStorage(0,False,"synthetic host memory unavailable")
def docker(*args, **kwargs): raise AssertionError("unexpected Docker operation")
''')
        shutil.copyfile(ROOT/"scripts/managed_update.py", self.repo/"scripts/managed_update.py")
        self.approval = self.repo/mgr.APPROVAL; self.approval.write_text(json.dumps(approval(self.repo)))
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "Fixture"); git(self.repo, "config", "user.email", "fixture@example.invalid")
        git(self.repo, "add", "."); git(self.repo, "commit", "-qm", "approved synthetic CLI")
        self.tree = self.root/"operator-checkout"
        git(self.root, "clone", "-q", str(self.repo), str(self.tree))
        git(self.tree, "remote", "set-url", "origin", mgr.URL)
        git(self.tree, "switch", "--detach", "-q", "HEAD")
        # Bootstrap exactly the standalone immutable Git blob in a private, non-executable temporary file.
        self.installer = self.root/"bootstrap.tmp"
        self.installer.write_bytes(subprocess.check_output(["git","-C",self.tree,"show",
            git(self.repo,"rev-parse","HEAD")+":scripts/managed_update.py"]))
        self.state = self.root/"state"; self.state.mkdir(mode=0o700)
        self.cfg = self.state/"config.json"
        self.cfg.write_text(json.dumps(dict(site="fixture.test", files=["/unused"], project="lab", backup_dir="/stored")))
        self.bin = self.root/"bin"; self.bin.mkdir()
        self.command = self.root/"otkrytie-update"
        self.net = self.root/"network"
        self.net.write_text("up")
        wrapper = self.bin/"git"
        wrapper.write_text("""#!/usr/bin/python3
import os,sys
a=sys.argv[1:]
if "fetch" in a:
    assert os.environ.get("GIT_ALLOW_PROTOCOL")=="https"
    i=a.index("https://github.com/TeenKode/FrappeOtkrytie.git")
    if open(os.environ["TEST_NET"]).read()!="up": sys.exit(81)
    assert a[i+1]=="refs/heads/main"
    a[i]=os.environ["TEST_ORIGIN"]
    os.environ["GIT_ALLOW_PROTOCOL"]="file"
os.execv("/usr/bin/git",["git",*a])
""")
        wrapper.chmod(0o755)
        self.env = dict(os.environ, PATH=str(self.bin)+":"+os.environ["PATH"],TEST_ORIGIN=str(self.repo),
                        TEST_NET=str(self.net), TEST_REV="c"*40)
        self.ca = self.root/"issuer.pem"
        subprocess.run(["openssl","req","-new","-x509","-nodes","-subj","/CN=synthetic.test","-days","1",
                        "-newkey","ec","-pkeyopt","ec_paramgen_curve:P-256","-keyout",self.root/"fixture.key",
                        "-out",self.ca], capture_output=True,check=True)

    def runcli(self, *args, ok=True, command=None):
        entry = command or [str(self.command)]
        result = subprocess.run([*entry, "--state-dir", str(self.state), *args],
                                capture_output=True,text=True,env=self.env)
        self.assertEqual(result.returncode == 0, ok, (result.stdout, result.stderr))
        return result.stdout+result.stderr

    def enable(self, ok=True, explicit_ca=True):
        ca = ["--health-ca", str(self.ca)] if explicit_ca else []
        return self.runcli("enable-auto","--checkout",str(self.tree),*ca,"--launcher",str(self.command),
                           command=["/usr/bin/python3","-I",str(self.installer)],ok=ok)

    def test_installed_refresh_pinned_channel_and_native_noop(self):
        self.enable()
        cfg = json.loads(self.cfg.read_bytes()); self.assertEqual(cfg["backup_dir"],"/stored")
        saved = Path(cfg["health_ca"]); self.assertEqual(saved.read_bytes(),self.ca.read_bytes())
        self.ca.unlink(); self.assertEqual(saved.stat().st_mode & 0o777,0o600)
        current=self.runcli()
        self.assertIn("Already current",current)
        self.assertNotIn("Isolated restore storage:",current)
        self.assertIn("Isolated restore storage: disk (synthetic host memory unavailable)",self.runcli("plan"))
        # A subsequent unrelated (app) change needs no new updater manifest.
        (self.repo/"app-release-fixture").write_text("new publication")
        git(self.repo,"add","."); git(self.repo,"commit","-qm","app-only release; same CLI")
        self.assertIn("Already current",self.runcli("plan","--health-ca",str(saved)))
        cfg2 = json.loads((self.state/"managed.json").read_bytes())
        self.assertEqual(cfg2["head"],git(self.repo,"rev-parse","HEAD"))
        self.assertNotEqual(cfg2["head"],git(self.tree,"rev-parse","HEAD"))
        self.env["TEST_REV"]="d"*40
        self.assertIn("different installed",self.runcli(ok=False))


    def test_existing_launcher_refreshes_approved_helper_without_new_app_release(self):
        self.enable()
        launcher = self.command.read_bytes()
        original = json.loads((self.state/"managed.json").read_bytes())
        old_helper = self.repo/"scripts/app_update_backup.py"
        # Simulate an approved helper-only publication while the installed
        # persistent launcher and selected application version stay identical.
        # The sentinel proves the *new* helper runs, not the old local checkout.
        with old_helper.open("a") as f:
            f.write("\nprint('fixture: refreshed restore helper')\n")
        self.approval.write_text(json.dumps(approval(self.repo)))
        git(self.repo,"commit","-qam","approved restore helper only")
        updated = self.runcli("plan")
        self.assertIn("fixture: refreshed restore helper",updated)
        self.assertIn("Already current",updated)
        self.assertIn("Already current",self.runcli())
        pointer = json.loads((self.state/"managed.json").read_bytes())
        self.assertNotEqual(pointer["head"],original["head"])
        self.assertEqual(pointer["head"],git(self.repo,"rev-parse","HEAD"))
        self.assertEqual(self.command.read_bytes(),launcher)
        self.assertEqual(git(self.tree,"rev-parse","HEAD"),original["head"])
        self.assertFalse((self.state/"transaction.json").exists())

    def test_dirty_withdrawal_rewritten_and_unapproved_code_fail_closed(self):
        self.enable()
        pointer = self.state/"managed.json"; original = pointer.read_bytes()
        (self.tree/"unexpected").touch()
        self.assertIn("Dirty",self.runcli(ok=False)); (self.tree/"unexpected").unlink()
        with self.app.open("a") as f: f.write('\nraise AssertionError("must never execute")\n')
        git(self.repo,"commit","-qam","unapproved change")
        self.assertIn("Unapproved updater file",self.runcli(ok=False))
        git(self.repo,"switch","-q","--orphan","other"); (self.repo/"arbitrary").touch()
        git(self.repo,"add","."); git(self.repo,"commit","-qm","unrelated")
        git(self.repo,"branch","-f","main","HEAD")
        self.runcli(ok=False); self.assertEqual(pointer.read_bytes(),original)
        self.net.write_text("down"); self.runcli(ok=False)
        self.assertIn("fixture.test",self.runcli("status")); self.assertFalse((self.state/"transaction.json").exists())

    def test_bootstrap_copies_existing_configured_ca_without_reinit(self):
        cfg = dict(json.loads(self.cfg.read_bytes()), health_ca=str(self.ca))
        self.cfg.write_text(json.dumps(cfg)); self.enable(explicit_ca=False)
        updated = json.loads(self.cfg.read_bytes())
        stable = Path(updated.pop("health_ca")); cfg.pop("health_ca")
        self.assertEqual(updated,cfg); self.assertEqual(stable.read_bytes(),self.ca.read_bytes())
        self.assertEqual(stable.parent,self.state)

    def test_bootstrap_refuses_foreign_origin_or_bad_ca_without_install(self):
        before = self.cfg.read_bytes()
        git(self.tree,"remote","set-url","origin","https://example.invalid/elsewhere.git")
        self.assertIn("Unexpected CLI origin",self.enable(ok=False))
        git(self.tree,"remote","set-url","origin",mgr.URL)
        self.ca.write_text("not a certificate")
        self.assertIn("public CA",self.enable(ok=False))
        self.assertFalse(self.command.exists())
        self.assertFalse((self.state/"managed.json").exists())
        self.assertEqual(self.cfg.read_bytes(),before)

    def test_journal_and_lock_do_not_fetch_or_change_cli(self):
        self.enable()
        pointer = (self.state/"managed.json").read_bytes(); cfg = self.cfg.read_bytes()
        tx = self.state/"transaction.json"; tx.write_text(json.dumps(dict(run="fixture",phase="migrating",dest="/backup")))
        self.net.write_text("down")
        self.assertIn("Existing transaction",self.runcli(ok=False)); self.assertIn("migrating",self.runcli("status"))
        self.assertIn("Migration may have started",self.runcli("recover",ok=False))
        self.assertIn("Existing transaction",self.enable(ok=False))
        tx.unlink()
        with (self.state/"lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            self.assertIn("temporarily unavailable",self.runcli(ok=False))
        self.assertEqual((self.state/"managed.json").read_bytes(),pointer); self.assertEqual(self.cfg.read_bytes(),cfg)

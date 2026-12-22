import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import app_update as cli
from app_update_release import relation
from app_update_backup import backup_destination


class UpdateTests(unittest.TestCase):
    def test_upgrade_path(self):
        self.assertEqual(relation("0.1.0.dev1","0.1.0.dev2"),1)
        self.assertEqual(relation("0.1.0.dev2","0.1.0.dev2"),0)
        for bad in ("0.1.0.dev0","0.1.0.dev4","0.1.1.dev1","0.1.0","0.1.0.dev01"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                relation("0.1.0.dev2",bad)

    def test_no_local_fallback(self):
        with tempfile.TemporaryDirectory() as t, self.assertRaisesRegex(ValueError,"independent"):
            backup_destination(t)

    def test_journal_after_power_loss_blocks_new_command(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)
            (p/"config.json").write_text(json.dumps({"files":["/not/real"],"project":"lab","site":"test.localhost"}))
            (p/cli.ACTIVE).write_text(json.dumps({"phase":"migrating","run":"test123","dest":"/offhost"}))
            cmd=[str(ROOT/"scripts/otkrytie-update"),"--state-dir",t]
            status=subprocess.run(cmd+["status"],capture_output=True,text=True)
            self.assertEqual(status.returncode,0)
            self.assertIn("migrating",status.stdout)
            apply=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(apply.returncode,1)
            self.assertIn("Existing transaction",apply.stderr)
            self.assertTrue((p/cli.ACTIVE).exists())

    def test_pre_migration_recovery_restores_only_prior_containers(self):
        with tempfile.TemporaryDirectory() as t, patch.object(cli,"docker") as docker, patch.object(cli,"live") as live, patch.object(cli,"image") as image, patch.object(cli,"STATE",Path(t)):
            p=Path(t)
            s=MagicMock()
            s.ov=p/"app.yml"; s.ov.write_bytes(b"new\n")
            orig=p/"original.yml"; orig.write_bytes(b"old\n")
            ident="sha256:"+"a"*64
            live.side_effect=lambda x: {"Id":x,"Image":ident}
            image.return_value={"Id":ident}
            tx=dict(phase="switching",run="test",mode=0o600,other_inputs={},
                    before=cli.sha(orig),after=cli.sha(s.ov),old=ident,old_ref="local:old",before_file=str(orig),
                    previous={"backend":"old-be","cron":"old-cron"},policies={"backend":"unless-stopped","cron":"always"})
            cli.restore_pre(s,tx)
            self.assertEqual(s.ov.read_bytes(),b"old\n")
            self.assertEqual([c.args for c in docker.call_args_list if c.args[0]=="start"],[("start","old-be"),("start","old-cron")])
            s.bench.assert_called_once_with("set-maintenance-mode","off")
            self.assertEqual(json.loads((p/"receipt-test.json").read_text())["phase"],"restored-before-migration")

    def test_after_migration_never_auto_restores_or_enables_writes(self):
        s=MagicMock()
        with self.assertRaisesRegex(ValueError,"Migration may have started"):
            cli.restore_pre(s,{"phase":"migrating"})
        self.assertEqual(s.mock_calls,[])

    def test_override_preserves_semantics_and_refuses_collateral_changes(self):
        with tempfile.TemporaryDirectory() as t:
            f=Path(t)/"app.yml"
            before=b'# keep\nx-app: &a\n  image: "local:old"  # owned by admin\n  pull_policy: never\n'
            f.write_bytes(before)
            s=cli.Stack({"files":[str(f)],"site":"test.localhost","project":"lab"})
            def cfg(override=None):
                ref="local:new" if override else "local:old"
                return {"x-app":{"image":ref,"pull_policy":"never"},
                        "services":{**{k:{"image":ref} for k in cli.TARGET},"db":{"image":"db:1"}}}
            with patch.object(s,"config",side_effect=cfg):
                old,new=s.retag_override("local:old","local:new")
            self.assertEqual(old,before)
            self.assertEqual(new,before.replace(b"local:old",b"local:new"))
            self.assertEqual(f.read_bytes(),before)
            def changed(override=None):
                result=cfg(override)
                if override: result["services"]["db"]["image"]="db:2"
                return result
            with patch.object(s,"config",side_effect=changed),self.assertRaisesRegex(ValueError,"beyond"):
                s.retag_override("local:old","local:new")

            def changed_extension(override=None):
                result=cfg(override)
                if override: result["x-app"]["pull_policy"]="always"
                return result
            with patch.object(s,"config",side_effect=changed_extension),self.assertRaisesRegex(ValueError,"beyond"):
                s.retag_override("local:old","local:new")

    def test_stopped_always_would_revive_old_image_after_power_loss(self):
        stack=cli.Stack({"files":["/unused"],"site":"fixture.localhost","project":"guard"})
        row={"Name":"old-queue","State":{"Status":"exited"},"HostConfig":{"RestartPolicy":{"Name":"always"}}}
        with patch.object(cli,"docker",return_value="working stopped"),patch.object(cli,"live",return_value=row):
            with self.assertRaisesRegex(ValueError,"restart during migration"):
                stack.inactive({"backend":{"Id":"working"}},"sites")
            row["HostConfig"]["RestartPolicy"]["Name"]="unless-stopped"
            stack.inactive({"backend":{"Id":"working"}},"sites")

    def test_verified_original_prefix_and_exact_image_provenance(self):
        base={"Id":"sha256:"+"b"*64,"RootFS":{"Layers":["a","b"]}}
        rev="c"*40; wheel="d"*64
        labels={cli.PREFIX+"base-image-id":base["Id"],cli.PREFIX+"wheel-sha256":wheel,
                "org.opencontainers.image.revision":rev}
        output={"RootFS":{"Layers":["a","b","workdir","installed-wheel"]},"Config":{"Labels":labels}}
        release={"source_revision":rev}
        cli.verify_candidate(output,base,release,wheel)
        for layers in (["a","b"],["a","wrong","workdir","installed-wheel"]):
            with self.assertRaisesRegex(ValueError,"layer chain"):
                cli.verify_candidate(dict(output,RootFS={"Layers":layers}),base,release,wheel)
        for k in labels:
            with self.subTest(k=k),self.assertRaisesRegex(ValueError,"label differs"):
                cli.verify_candidate(dict(output,Config={"Labels":dict(labels,**{k:"wrong"})}),base,release,wheel)

    def test_forced_dispatcher_stop_only_after_drain_and_with_exact_command(self):
        def row(cmd, code=137, oom=False):
            return {"Config":{"Cmd":cmd},"State":{"Status":"exited","ExitCode":code,"OOMKilled":oom,"Error":""}}
        cli.verify_stopped("scheduler",row(["bench","schedule"]),True)
        cli.verify_stopped("websocket",row(["node",cli.BENCH+"/apps/frappe/socketio.js"]),True)
        cli.verify_stopped("cron",row(["daemon"],143))
        for n, r, drained in (
            ("scheduler",row(["bench","schedule"]),False),("worker",row(["bench","worker"]),True),
            ("backend",row(["gunicorn"]),True),("frontend",row(["nginx"]),True),("cron",row(["daemon"]),True),
            ("scheduler",row(["bench","worker"]),True),("scheduler",row(["bench","schedule"],137,True),True),
            ("scheduler",row(["bench","schedule"],1),True)):
            with self.subTest(n=n,r=r,drained=drained),self.assertRaises(ValueError):
                cli.verify_stopped(n,r,drained)

"""No school data or real Docker daemon; focused guard/failure/HTTP coverage."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from contextlib import ExitStack

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import app_update as cli
import app_update_health as probe


def row(n, iid, cid=None, started=True):
    return {"Id":cid or n, "Image":iid, "State":{"Status":"running" if started else "exited"},
            "Config":{"Labels":{"com.docker.compose.service":n,"com.docker.compose.oneoff":"false",
                                "com.docker.compose.project.config_files":"/input","com.docker.compose.config-hash":"hh"}},
            "Mounts":[{"Type":"volume","Name":"sites","Destination":cli.BENCH+"/sites"}],
            "HostConfig":{"RestartPolicy":{"Name":"unless-stopped","MaximumRetryCount":0}}}


class FinalizeTests(unittest.TestCase):
    def test_error_does_not_disclose_argv_stderr_or_http_body(self):
        for args,src,msg in (
            (["docker","compose","-f","/private","up","-d","frontend"],"super-secret: port is already allocated",
             "compose up frontend: exit 1 (port is already allocated)"),
            (["docker","compose","exec","-T","backend","python","-c",cli.FRONTEND_CHECK,"private.site","live"],
             "secret raw data OTK_HTTP=HTTP_404","frontend HTTP check (live): exit 1 (HTTP_404)"),
            (["docker","compose","foo","secret-data"],"SUPER-SECRET","docker compose: exit 1"),
            (["docker","compose","exec","backend","bench","--site","private.site","set-maintenance-mode","off"],
             "secret", "bench maintenance off: exit 1"),
        ):
            self.assertEqual(cli.failure_message(args,src,1),msg)

    def test_http_contract_does_not_follow_redirects_or_dump_html(self):
        import http.client
        def probe(mode,status,body,success):
            conn=Mock(); resp=conn.getresponse.return_value; resp.status=status; resp.read.return_value=body
            with patch.object(sys,"argv",["-c","test.localhost",mode]), patch("time.sleep"), \
                 patch.object(http.client,"HTTPConnection",return_value=conn) as ctor:
                if success: exec(cli.FRONTEND_CHECK,{})
                else:
                    with self.assertRaisesRegex(RuntimeError,f"OTK_HTTP=HTTP_{status}") as err: exec(cli.FRONTEND_CHECK,{})
                    self.assertNotIn("SENSITIVE",str(err.exception))
                self.assertTrue(all(c.args==("frontend",8080) for c in ctor.call_args_list))
        for mode in ("maintenance","live"):
            probe(mode,200,b'{"message":"pong"}',True)
            probe(mode,200,b'SENSITIVE HTML',False)
            probe(mode,302,b'SENSITIVE LOCATION',False)
            probe(mode,503,b'SENSITIVE',mode=="maintenance")

    def test_guard_checks_recovery_site_scope_before_acting(self):
        with tempfile.TemporaryDirectory() as td,ExitStack() as mocks:
            p=Path(td); ov=p/"ov"; ov.write_text("yaml")
            vals={"frappe":"16","otkrytie":"0.1.0.dev5"}; tgt={"image":"local:5","pull_policy":"never"}
            comp={"services":{n:tgt for n in cli.TARGET}}
            s=Mock(site="test.localhost",project="proj",c={"env_file":None},ov=ov,files=[Path("/input")])
            s.config.return_value=comp; s.dc.return_value="backend hh"
            v=dict(project=s.project,site=s.site,config=cli.json_digest(s.c),rendered=cli.json_digest(comp),
                   infra={n:n for n in cli.INFRA},volume="sites",volume_identity="stamp",db_volume={"name":"mysql","identity":"stamp"},site_identity="route",versions=vals)
            t=dict(phase="validated",validation=v,after=cli.sha(ov),other_inputs={},candidate="new",old="old",wheel="w",revision="r",
                   previous=dict(backend="old-be",frontend="old-fe"),tag="app-v0.1.0-dev.5")
            rec=dict(site=s.site,project=s.project,volume="sites",before_services=t["previous"],original_id="base",
                     versions=dict(frappe="16",otkrytie="0.1.0.dev1"))
            rows={n:row(n,"infra") for n in cli.INFRA}
            rows["db"]["Mounts"]=[{"Type":"volume","Name":"mysql","Destination":"/var/lib/mysql","RW":True}]
            rows.update(backend=row("backend","new"),frontend=row("frontend","old",cid="old-fe",started=False))
            def d(*a):
                self.assertIn(a[0],("ps",))
                return " ".join(r["Id"] for r in rows.values()) if a[1]=="-aq" else "db" if a[-1]=="volume=mysql" else "backend"
            mocks.enter_context(patch.object(cli,"image",side_effect=lambda ref:{"Id":"new" if ref=="local:5" else ref}))
            mocks.enter_context(patch.object(cli,"docker",side_effect=d)); mocks.enter_context(patch.object(cli,"live",
                side_effect=lambda cid:next(row for row in rows.values() if row["Id"]==cid)))
            mocks.enter_context(patch.object(cli,"verify_candidate"))
            mocks.enter_context(patch.object(cli,"volume_identity",return_value="stamp"))
            mocks.enter_context(patch.object(cli,"site_identity",return_value="route"))
            mocks.enter_context(patch.object(cli,"checked_backup_record",return_value=rec))
            self.assertEqual(set(cli.assert_resume_identity(s,t)),set(rows))
            for k,value in (("phase","migrating"),("after","different"),("candidate","wrong")):
                with self.subTest(k=k), self.assertRaises(ValueError):cli.assert_resume_identity(s,dict(t,**{k:value}))
            for k,value in (("site","other"),("volume_identity","other"),("site_identity","other"),("infra",{}),("db_volume",None),("versions",{})):
                with self.subTest(k=k),self.assertRaises(ValueError):
                    cli.assert_resume_identity(s,dict(t,validation=dict(v,**{k:value})))
            with self.assertRaisesRegex(ValueError,"legacy"):cli.assert_resume_identity(s,{k:value for k,value in t.items() if k!="validation"})
            rows["queue-short"]=row("queue-short","new")
            with self.assertRaisesRegex(ValueError,"Unrecorded"):cli.assert_resume_identity(s,t)
            rows.pop("queue-short");rows["frontend"]["State"]["Status"]="running"
            with self.assertRaisesRegex(ValueError,"previous-image"):cli.assert_resume_identity(s,t)
            rows["frontend"]["State"]["Status"]="exited"; rows["db"]["Id"]="different-db"
            with self.assertRaisesRegex(ValueError,"infrastructure"):cli.assert_resume_identity(s,t)

    def test_normal_start_batches_only_previous_internal_services(self):
        for failed in (False, True):
            with self.subTest(failed=failed), tempfile.TemporaryDirectory() as td, patch.object(cli,"STATE",Path(td)):
                previous = ("backend", "websocket", "frontend", "queue-short", "scheduler")
                rows = {n:row(n,"new") for n in (*cli.INFRA,*previous)}
                checked = {"otkrytie":"0.1.0.dev16"}
                t = dict(run="test",phase="validated",dest=td,previous={n:n for n in previous},
                         policies={n:"unless-stopped" for n in previous},candidate="new",
                         validation=dict(versions=checked,infra={n:n for n in cli.INFRA},volume="sites",probe={}))
                s = Mock(site="school.test")
                s.running.return_value = rows
                s.bench.return_value = json.dumps({"versions":checked})
                calls = []
                def dc(*args):
                    self.assertEqual(args[:7],("up","-d","--no-deps","--no-build","--pull","never","--force-recreate"))
                    calls.append(args[7:])
                    if failed and "scheduler" in args:
                        raise RuntimeError("partial group")
                s.dc.side_effect = dc
                with patch.object(cli,"health") as health:
                    if failed:
                        with self.assertRaisesRegex(RuntimeError,"partial group"):
                            cli.finish_validated(s,t)
                        self.assertEqual(t["phase"],"validated")
                        health.assert_not_called()
                        self.assertFalse(any(c.args[-1]=="off" for c in s.bench.call_args_list))
                    else:
                        cli.finish_validated(s,t)
                        self.assertEqual(t["phase"],"complete")
                self.assertEqual(calls,[("backend",),("websocket","queue-short","scheduler")] +
                                 ([] if failed else [("frontend",)]))

    def test_validate_then_resume_only_exact_previous_set_order_policies(self):
        with tempfile.TemporaryDirectory() as td,ExitStack() as mocks:
            previous=("backend","frontend","websocket","cron")
            rows={n:row(n,"base" if n in (*cli.INFRA,"cron") else "new",started=n in (*cli.INFRA,"backend")) for n in (*cli.INFRA,*previous)}
            for n in previous: rows[n]["HostConfig"]["RestartPolicy"]["Name"]="no"
            original={n:r["Id"] for n,r in rows.items()}; calls=[]
            checked={"otkrytie":"0.1.0.dev5"}; t=dict(run="test",phase="validated",dest="/tmp/test",previous={n:n for n in previous},
                policies={n:"unless-stopped" for n in previous},candidate="new",validation=dict(versions=checked,infra={n:n for n in cli.INFRA},volume="sites",probe={"mode":"http-internal"}))
            s=Mock(site="school.test")
            s.running.side_effect=lambda:{n:r for n,r in rows.items() if r["State"]["Status"]=="running"}
            def dc(*args):
                self.assertEqual(args[0],"exec")
                self.assertIn(cli.FRONTEND_CHECK,args); calls.append(("http",args[-1])); return "OK"
            s.dc.side_effect=dc
            s.bench.side_effect=lambda *a: (calls.append(("bench",a[0],a[-1])) or json.dumps({"versions":checked}))
            def docker(*a):
                calls.append(a)
                if a[0]=="start": rows[a[-1]]["State"]["Status"]="running"
                elif a[0]=="update": rows[a[-1]]["HostConfig"]["RestartPolicy"]["Name"]=a[-2]
                else:self.fail(a)
            mocks.enter_context(patch.object(cli,"STATE",Path(td)))
            mocks.enter_context(patch.object(cli,"assert_resume_identity",return_value=rows))
            mocks.enter_context(patch.object(cli,"fence_validated"))
            mocks.enter_context(patch.object(cli,"docker",side_effect=docker))
            cli.finish_validated(s,t,rows)
            self.assertEqual(t["phase"],"complete")
            starts=[a[-1] for a in calls if a[0]=="start"];self.assertEqual(starts,["websocket","frontend","cron"])
            self.assertLess(calls.index(("http","live")),calls.index(("start","cron")))
            self.assertEqual(original,{n:r["Id"] for n,r in rows.items()})
            self.assertTrue(all(cli.restart_policy(rows[n])==t["policies"][n] for n in previous))
            self.assertNotIn("migrate",str(calls));self.assertNotIn("restore",str(calls))
            self.assertFalse((Path(td)/cli.ACTIVE).exists())

    def test_failure_fences_each_writer_even_when_maintenance_command_fails(self):
        s=Mock(project="proj",site="test");t={"candidate":"new","previous":{"backend":"old-be","frontend":"old-fe","cron":"cron"}}
        rows=[row("backend","new"),row("frontend","new"),row("cron","unused")]
        calls=[]
        def docker(*a):
            calls.append(a)
            if a[0]=="ps": return "backend frontend cron"
            if a[0]=="exec": raise RuntimeError("synthetic")
        with patch.object(cli,"docker",side_effect=docker),patch.object(cli,"live",side_effect=rows):
            with self.assertRaisesRegex(ValueError,"could not be fenced"):cli.fence_validated(s,t)
        self.assertEqual([a[-1] for a in calls if a[0]=="stop"],["frontend","cron","backend"])
        self.assertNotIn(("start","cron"),calls)

    def test_disk_error_does_not_prevent_fencing_or_mark_complete(self):
        s=Mock();t={"phase":"validated","run":"test","dest":"/tmp/synthetic"}
        with patch.object(cli,"save",side_effect=OSError("no space")), patch.object(cli,"fence_validated") as fenced:
            cli.interrupted(s,t,cli.SafeCommandError("frontend HTTP check (live): exit 1"))
            fenced.assert_called_once_with(s,t)
            with self.assertRaises(OSError):cli.finish(t,"complete")
            self.assertEqual(t["phase"],"validated")

    def test_stopped_cron_or_frontend_cannot_revive_after_failed_start(self):
        t={"candidate":"new","previous":{"frontend":"old-fe","cron":"cron"}}
        rows=[row("frontend","new",started=False),row("cron","infra",started=False)]
        for r in rows:r["HostConfig"]["RestartPolicy"]["Name"]="always"
        calls=[]
        def docker(*a):
            calls.append(a)
            if a[0]=="ps":
                self.assertIn("-aq",a);return "frontend cron"
            if a[0]=="update":
                next(r for r in rows if r["Id"]==a[-1])["HostConfig"]["RestartPolicy"]["Name"]=a[-2]
        with patch.object(cli,"docker",side_effect=docker),patch.object(cli,"live",side_effect=rows):
            cli.fence_validated(Mock(project="proj"),t)
        self.assertFalse(any(a[0]=="stop" for a in calls))
        self.assertEqual([cli.restart_policy(r) for r in rows],["no","no"])

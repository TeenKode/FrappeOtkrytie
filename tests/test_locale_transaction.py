"""CLI plan/apply and failure boundaries with a modeled Docker adapter, not a Docker acceptance test."""
from contextlib import ExitStack, contextmanager, redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
import app_update as cli
from app_update_locale import SOURCE_TREES, fingerprints
from test_locale_updater import sample
import hashlib
from app_update_release import DIRECT, HISTORICAL, identity


class LocaleTransaction(unittest.TestCase):
    def exercise(self, root, action, failure=None, *, foundation=False, prior=None, mode="local", storage_route="disk"):
        # If supplied by the offline evidence runner, use the actual downloaded target;
        # otherwise unit-test the orchestration independently of the profile tests.
        dist=os.environ.get("OTK_TEST_PUBLISHED_WHEELS")
        old=os.environ.get("OTK_TEST_PRIOR_VERSION","0.1.0.dev7")
        new="0.1.0.dev8"; expected=identity(old); target=identity(new)
        old_tree,new_tree=SOURCE_TREES[old],SOURCE_TREES[new]
        old_id="old"; compact=not foundation and mode=="local"
        if foundation or prior:
            old="0.1.0.dev9" if prior else "0.1.0.dev8"
            new="0.1.0.dev10" if prior else "0.1.0.dev9"
            if prior:
                expected=(prior["revision"],prior["wheel"])
                old_tree=prior["locale_proof"]["tree"]; old_id=prior["candidate"]
            else:
                expected=identity(old); old_tree=SOURCE_TREES[old]
            pkg=sample(new,role="new school hook",added={"otkrytie/new.json":b"{}"},po="translated "+new)
            dist=root/"dist"; dist.mkdir()
            (dist/f"otkrytie-{new}-py3-none-any.whl").write_bytes(pkg)
            target=("a"*40,hashlib.sha256(pkg).hexdigest()); new_tree=fingerprints(pkg,new)[1]
        tag="app-v"+new.replace(".dev","-dev.")
        candidate="candidate-"+new
        versions=dict(frappe="16.67.1",education="16.0.1",erpnext="16.64.0",hrms="16.61.0")
        state=root/"state"; state.mkdir(mode=0o700); dest=root/"backups"; dest.mkdir(mode=0o700)
        ov=root/"override.yaml"; ov.write_bytes(b"before"); calls=[]
        cfg=dict(project="synthetic",site="synthetic.test",files=[str(ov)],backup_mode=mode,backup_dir=str(dest))
        (state/"config.json").write_text(json.dumps(cfg))
        if prior: (state/"receipt-prior.json").write_text(json.dumps(prior))
        labels={"org.opencontainers.image.revision":expected[0],cli.PREFIX+"wheel-sha256":expected[1]}
        rows={n:dict(Id=n,Image=old_id,State=dict(Status="exited",OOMKilled=False,ExitCode=0),
                     HostConfig=dict(RestartPolicy={"Name":"no","MaximumRetryCount":0}), Config={"Cmd":[],"Entrypoint":[]})
              for n in ("backend","scheduler","websocket",*cli.INFRA)}
        for n,cmd in (("scheduler",["bench","schedule"]),("websocket",["node",cli.BENCH+"/apps/frappe/socketio.js"])):
            rows[n]["Config"]={"Cmd":cmd,"Entrypoint":["/usr/local/bin/entrypoint.sh"]}
        live=(rows,"old:tag",old_id,labels,"sha256:"+"1"*64,"original",dict(versions,otkrytie=old),"sites")
        choices=[]; attempts=[]
        def storage(*a,**k):
            choices.append(k)
            if storage_route=="disk" or (storage_route=="fallback-recheck" and len(choices)>1):
                return cli.RestoreStorage(0,False,"synthetic disk")
            return cli.RestoreStorage(512*1024**2,True,"synthetic RAM")
        @contextmanager
        def warm(*a,**k):
            self.assertIsInstance(k["timings"],dict); calls.append("warm"); self.assertFalse((state/cli.ACTIVE).exists())
            attempts.append(k["storage"].ram_bytes)
            try:
                if failure=="setup": raise RuntimeError("synthetic setup failure")
                if storage_route=="fallback-start" and k["storage"].ram_bytes:
                    raise cli.ScratchUnavailable("synthetic RAM unavailable")
                yield "scratch"
            finally:
                calls.append("cleaned")
                if failure=="cleanup": raise RuntimeError("synthetic cleanup failure")
        def docker(*a,**k):
            if a[:2]==("image","ls"): return "candidate"
            if a[0]=="run" and "--network" in a: return "d"*64
            if a[0]=="stop":
                if set(a[3:])=={"scheduler","websocket"}: self.assertEqual(a[2],"5")
                else: self.assertEqual(a[2],"120")
            return ""
        def dc(self,*a):
            if cli.SOURCE_CHECK in a:
                if a[0]=="run" and failure=="source": return "0"*64
                return new_tree if a[0]=="run" else old_tree
            if cli.LOCALE_SITE_CHECK in a:
                calls.append("db-check-"+a[-2])
                if failure in ("version","catalog") and a[-2]==new: raise RuntimeError("synthetic stale database version or catalog")
                return "OK"
            if cli.FINGERPRINT in a:
                return '["changed"]' if failure=="data" else '["unchanged"]'
            if "migrate" in a:
                calls.append("migrate"); assert (state/cli.ACTIVE).is_file()
                if failure=="migrate": raise RuntimeError("synthetic migrate")
            if "otkrytie.checks.verify_site" in a: return json.dumps({"versions":dict(versions,otkrytie=new)})
            return ""
        def bench(self,*a):
            if a[0]=="set-maintenance-mode": calls.append(a[1])
            return ""
        def archive(d,be,site,dest,*a):
            calls.append("backup")
            if failure=="backup": raise RuntimeError("synthetic native backup failure")
            (dest/"checksums.json").write_text("{}"); return dest,{}
        def restore(*a,**k):
            self.assertEqual(k["prepared"],"scratch")
            self.assertIsInstance(k["timings"],dict)
            calls.append("restore")
            if failure=="restore": raise RuntimeError("synthetic bad data")
            return ["unchanged"]
        def image_archive(d,folder,images):
            calls.append("archive-images")
            image_file=folder/"retained-images.tar"
            image_file.write_bytes(b"synthetic portable images")
            return cli.sha(image_file)
        def local_pins(record,create=False):
            calls.append("create-pins" if create else "verify-pins")
        def pins(t,*,verify_files):
            self.assertEqual(verify_files,compact); calls.append("checksums")
        def finish(s,t):
            calls.append("finish")
            self.assertEqual(t["phase"],"validated"); self.assertEqual(t["compact_locale"],compact)
            self.assertEqual(t["locale_proof"]["tree"],new_tree)
            cli.finish(t,"complete")
        with ExitStack() as patches:
            if foundation or prior:
                # Rehearse the hypothetical unpublished schema-to-locale sequence
                # independently of the real dev9 pin and the live release resolver.
                patches.enter_context(patch.object(cli, "relation", return_value=1))
                patches.enter_context(patch.dict(DIRECT, {pair: pins for pair, pins in DIRECT.items() if pair[1] != "0.1.0.dev10"}, clear=True))
                patches.enter_context(patch.dict(HISTORICAL,
                    {v: pin for v, pin in HISTORICAL.items() if v not in ("0.1.0.dev9", "0.1.0.dev10")}, clear=True))
            for name,fn in {"context":lambda:None,"select":lambda *a:(
                    dict(version=new,tag=tag,source_revision=target[0],files={f"otkrytie-{new}-py3-none-any.whl":target[1]}),
                    versions,root,Path(dist) if dist else root),
                "backup_destination":lambda *a:dest,"verify_candidate":lambda *a:None,"local_space":lambda *a:None,
                "image":lambda ref: {"Id":old_id if ref=="old:tag" else candidate},"retain":lambda *a:None,
                "local_pins":local_pins,"isolated_restore":warm,"restore_storage":storage,"live":lambda cid: rows[cid],
                "site_identity":lambda *a:"site","volume_identity":lambda *a:"volume","db_volume":lambda *a:"db",
                "docker":docker,"archive":archive,"archive_images":image_archive,"rehearse":restore,"check_saved_pins":pins,
                "finish_validated":finish,"fence_validated":lambda *a:calls.append("fenced-after-failure")}.items():
                patches.enter_context(patch.object(cli,name,fn))
            if dist is None:
                patches.enter_context(patch.object(cli,"published_profile",return_value={"tree":new_tree}))
                patches.enter_context(patch.object(cli,"matching_prior_tree",return_value=old_tree))
            inspections=[]
            def inspect(s):
                inspections.append(True)
                if failure=="replaced-archive" and len(inspections)>1:
                    folder,=dest.iterdir()
                    (folder/"retained-images.tar").write_bytes(b"unrelated content")
                    raise RuntimeError("synthetic replaced archive")
                if failure=="recheck" and len(inspections)>1 or failure=="fallback-recheck" and len(inspections)>2:
                    raise RuntimeError("synthetic changed installation")
                return live
            patches.enter_context(patch.object(cli.Stack,"preflight",inspect))
            def override(s,*a): s.proposed_config_digest="render"; return b"before",b"after"
            patches.enter_context(patch.object(cli.Stack,"retag_override",override))
            patches.enter_context(patch.object(cli.Stack,"dc",dc));patches.enter_context(patch.object(cli.Stack,"bench",bench))
            # main() changes module-level STATE and default umask as the real shell command does.
            patches.enter_context(patch.object(cli,"STATE",state))
            mask=os.umask(0o077); patches.callback(os.umask,mask)
            with redirect_stdout(io.StringIO()):
                if failure:
                    with self.assertRaisesRegex((RuntimeError,ValueError),"synthetic|assigned roles|Candidate app files"):
                        cli.main([action,"--state-dir",str(state),"--tag",tag])
                else: cli.main([action,"--state-dir",str(state),"--tag",tag])
        if action=="plan":
            self.assertEqual(calls,["db-check-"+old] if compact else []); self.assertFalse(list(dest.iterdir()))
            self.assertEqual(ov.read_bytes(),b"before"); return
        if mode=="independent": self.assertLess(calls.index("archive-images"),calls.index("warm"))
        if failure in ("setup","recheck","fallback-recheck","replaced-archive"):
            self.assertIn("warm",calls); self.assertIn("cleaned",calls)
            self.assertNotIn("create-pins",calls)
            self.assertFalse(list(state.glob("override-*")))
            if failure=="replaced-archive":
                folder,=dest.iterdir()
                self.assertEqual((folder/"retained-images.tar").read_bytes(),b"unrelated content")
            else:
                self.assertFalse(list(dest.iterdir()))
            if failure=="fallback-recheck":
                self.assertEqual(attempts,[512*1024**2,0])
            for forbidden in ("on","off","backup","restore","migrate"):
                self.assertNotIn(forbidden,calls)
            self.assertFalse((state/cli.ACTIVE).exists())
            self.assertEqual(ov.read_bytes(),b"before")
            return
        folder,=dest.iterdir()
        self.assertTrue((folder/"recovery.json").is_file())
        if mode=="independent":
            self.assertEqual((folder/"retained-images.tar").read_bytes(),b"synthetic portable images")
        else:
            self.assertLess(calls.index("create-pins"),calls.index("verify-pins"))
            self.assertLess(calls.index("verify-pins"),calls.index("on"))
        self.assertLess(calls.index("warm"),calls.index("on"))
        if storage_route in ("fallback-start","fallback-recheck"):
            self.assertEqual(attempts,[512*1024**2,0])
            self.assertEqual(calls[:calls.index("on")].count("warm"),2)
            self.assertEqual(calls[:calls.index("on")].count("cleaned"),1)
        elif storage_route=="ram":
            self.assertEqual(attempts,[512*1024**2])
            self.assertEqual(choices[-1],{"minimum":512*1024**2})
        self.assertLess(calls.index("on"),calls.index("backup"))
        if failure!="backup": self.assertLess(calls.index("backup"),calls.index("restore"))
        if failure in ("restore","cleanup","backup"):
            self.assertNotIn("migrate",calls); self.assertIn("off",calls)
            self.assertIn("cleaned",calls)
            self.assertFalse((state/cli.ACTIVE).exists())
            self.assertEqual(ov.read_bytes(),b"before")
        else:
            self.assertLess(calls.index("cleaned"),calls.index("migrate"))
            if mode=="local":
                self.assertLess(calls.index("cleaned"),calls.index("checksums"))
                self.assertLess(calls.index("checksums"),calls.index("migrate"))
            else:
                self.assertNotIn("checksums",calls)
            self.assertEqual(ov.read_bytes(),b"after")
            if failure in ("migrate","version","data","source","catalog"):
                journal=json.loads((state/cli.ACTIVE).read_text())
                self.assertEqual(journal["phase"],"migrating"); self.assertIsNone(journal.get("locale_proof"))
                self.assertNotIn("off",calls); self.assertIn("fenced-after-failure",calls)
            else:
                self.assertIn("finish",calls); self.assertFalse((state/cli.ACTIVE).exists())
                receipt=next(r for r in (json.loads(f.read_text()) for f in state.glob("receipt-*.json")) if r["candidate"]==candidate)
                self.assertEqual(receipt["phase"],"complete"); self.assertIn("native bench migrate",receipt["timings"])
                return receipt

    def test_user_cli_through_plan_apply_and_both_failure_boundaries(self):
        for action, fail in (("plan",None),("apply",None),("apply","restore"),("apply","migrate"),("apply","version"),("apply","data")):
            with self.subTest(action=action,fail=fail), tempfile.TemporaryDirectory() as w:
                self.exercise(Path(w),action,fail)

    def test_full_schema_update_then_next_locale_update_and_failure_provenance(self):
        with tempfile.TemporaryDirectory() as work:
            root=Path(work); f=root/"full"; f.mkdir(); n=root/"next"; n.mkdir()
            receipt=self.exercise(f,"apply",foundation=True)
            self.assertFalse(receipt["compact_locale"]); self.assertEqual(receipt["locale_proof"]["schema"],2)
            self.assertEqual(receipt["locale_proof"]["version"],"0.1.0.dev9")
            next_receipt=self.exercise(n,"apply",prior=receipt)
            self.assertTrue(next_receipt["compact_locale"])
            self.assertEqual(next_receipt["locale_proof"]["normalized"],receipt["locale_proof"]["normalized"])
            for name in ("source","version","catalog"):
                w=root/name;w.mkdir()
                with self.subTest(gate=name):
                    self.exercise(w,"apply",failure=name,foundation=True)
                    self.assertFalse(list((w/"state").glob("receipt-*.json")))

    def test_optional_ram_fallback_only_before_fence(self):
        for mode in ("local","independent"):
            for route, failure in (("ram",None),("fallback-start",None),("fallback-recheck",None),
                                   ("ram","restore"),("ram","cleanup")):
                with self.subTest(mode=mode,route=route,failure=failure), tempfile.TemporaryDirectory() as w:
                    self.exercise(Path(w),"apply",failure= failure,foundation=True,mode=mode,storage_route=route)

    def test_preflight_failure_keeps_replaced_archive_and_cleans_after_disk_fallback(self):
        with tempfile.TemporaryDirectory() as w:
            self.exercise(Path(w),"apply","replaced-archive",foundation=True,mode="independent")
        for mode in ("local","independent"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as w:
                self.exercise(Path(w),"apply","fallback-recheck",foundation=True,mode=mode,storage_route="fallback-recheck")

    def test_warm_target_for_all_backup_routes_and_failure_boundaries(self):
        for mode in ("local","independent"):
            for failure in (None,"setup","recheck","backup","restore","cleanup","migrate"):
                with self.subTest(mode=mode,failure=failure), tempfile.TemporaryDirectory() as w:
                    result=self.exercise(Path(w),"apply",failure= failure,foundation=True,mode=mode)
                    if failure is None:
                        self.assertFalse(result["compact_locale"])
                        self.assertIn("isolated database setup (site online)",result["timings"])

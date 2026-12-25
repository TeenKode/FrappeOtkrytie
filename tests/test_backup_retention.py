"""Real private filesystem, synthetic Docker only: never touch a running daemon."""
from contextlib import ExitStack, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
import app_update as cli
from app_update_backup import backup_tree, mount_paths, sha


def iid(n):
    return "sha256:"+f"{n:064x}"


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.dir=Path(self.tmp.name); self.state=self.dir/"state"; self.state.mkdir(mode=0o700)
        self.backups=self.dir/"backups"; self.backups.mkdir(mode=0o700)
        self.engine=self.dir/"docker"; self.engine.mkdir()
        self.s=Mock(project="fixture",site="fixture.test",c=dict(backup_dir=str(self.backups),backup_mode="local"))
        self.s.preflight.return_value=({"backend":{"Id":"backend"},"db":{}}, "local:new",iid(99),{},iid(900),"base",{},"sites")
        self.s.config.return_value={"services":{"backend":{"image":"local:new"}}}
        self.identity=dict(volume="sites",volume_identity="volume",db_volume={"name":"db","identity":"database"},site_identity="site")
        self.inventory={}
        self.tags={"local:new":iid(99)}
        self.calls=[]
        def docker(*args):
            self.calls.append(args)
            if args[:2]==("info","--format"): return str(self.engine)
            if args[:3]==("container","rm",args[-1]):
                self.inventory.pop(args[-1]);return ""
            if args[:3]==("image","rm","--no-prune"):
                self.tags.pop(args[-1]);return ""
            if args[:2]==("system","df"): return json.dumps(dict(Type="Build Cache",Size="8 MB",Reclaimable="5 MB"))
            raise AssertionError(args)
        stack=ExitStack();self.addCleanup(stack.close)
        for name,kwargs in {
                "STATE":{"new":self.state},"backup_destination":{"return_value":self.backups},
                "volume_identity":{"return_value":"volume"},"db_volume":{"return_value":self.identity["db_volume"]},
                "site_identity":{"return_value":"site"},"docker_inventory":{"side_effect":lambda:dict(self.inventory)},
                "docker":{"side_effect":docker},"local_pins":{"return_value":None},
                "image":{"side_effect":lambda tag:{"Id":self.tags[tag]}},
                "tag_ids":{"side_effect":lambda tag:[self.tags[tag]] if tag in self.tags else []},
                "live":{"side_effect":lambda cid:self.inventory[cid]},
        }.items(): stack.enter_context(patch.object(cli,name,**kwargs))
        cli.save(self.state/"config.json",dict(self.s.c,site=self.s.site,project=self.s.project,files=["/unused"]))
        self.scope=cli.retention_scope(self.s)

    def create(self,n,*,legacy=False,phase="complete",critical=False,own=True,old=None):
        run=f"20260101T0000{n:02}Z-{n:08x}"; dest=self.backups/run
        dest.mkdir(mode=0o700); (dest/"backup").mkdir();(dest/"config").mkdir()
        before=iid(n if old is None else old); new=iid(n+1)
        alias="otkrytie-rollback:sha-"+before[7:]
        local=f"otkrytie-local:app-{'a'*12}-{n:012x}"
        pinid=f"{n:064x}"
        pin={"id":pinid,"image":before,"name":cli.pin_name(before)+"-"+self.scope,"ref":alias,"scope":self.scope}
        pinrow=dict(Id=pinid,Name="/"+pin["name"],Image=before,State={"Status":"created"},Mounts=[],
            Config=dict(Image=alias,Labels={cli.PIN_LABEL:before,cli.PIN_SCOPE_LABEL:self.scope},Entrypoint=["/bin/true"]),
            HostConfig=dict(NetworkMode="none",ReadonlyRootfs=True,RestartPolicy={"Name":"no"}))
        self.inventory[pinid]=pinrow; self.tags.update({alias:before,local:before})
        version="0.1.0.dev10"; h=cli.HISTORICAL[version]
        record=dict(project=self.s.project,site=self.s.site,volume="sites",backup_mode="local",image_storage=cli.PIN_MODE,
            original_id=iid(900),retained_id=before,db_image=iid(901),redis_image=iid(902),redis_cache_image=iid(903),
            old_local_tag=local,retained=alias,original="otkrytie-four-apps-original:sha-"+iid(900)[7:],
            versions={"otkrytie":"0.1.0.dev9"},compose_inputs=["a"],old_revision="a"*40,old_wheel="a"*64)
        if not legacy:record["pin_scope"]=self.scope
        cli.save(dest/"recovery.json",record)
        for name in ("backup/x-database.sql.gz","backup/x-files.tar","backup/x-private-files.tar",
                     "config/site_config.json","config/common_site_config.json","config/compose-input-0"):
            (dest/name).write_bytes(("data "+name).encode())
        cli.save(dest/"checksums.json",{str(f.relative_to(dest)):sha(f) for f in dest.rglob("*") if f.is_file()})
        t=dict(run=run,phase=phase,dest=str(dest),old=before,old_ref=local,candidate=new,
            revision=h["source"],wheel=h["wheel"],tag=h["tag"],backup_checksum=sha(dest/"checksums.json"),
            validation=dict(self.identity,project=self.s.project,site=self.s.site,versions={"otkrytie":version}))
        if not legacy:
            t.update(completed_at_ns=1767225600000000000+n*1000000000+1,
                retention=dict(schema=1,scope=self.scope,critical=["0.1.0.dev10"] if critical else [],
                    owned_tags={alias:before,local:before} if own else {},owned_pin=pin if own else None,
                    tree=backup_tree(dest,self.backups,mount_paths())))
        path=self.state/("receipt-"+run+".json"); cli.save(path,t)
        if legacy:
            stamp=1767225600000000000+n*1000000000+1
            os.utime(path,ns=(stamp,stamp))
        return run,dest,t

    def run_retention(self,apply):
        with redirect_stdout(io.StringIO()) as capture:
            cli.retention(self.s,apply=apply)
        return capture.getvalue()

    def test_keep_three_and_receipts_owned_images_only(self):
        copies=[self.create(n) for n in range(1,6)]
        before={p.name:p.read_bytes() for p in self.state.glob("receipt-*")}
        dry=self.run_retention(False)
        self.assertIn("Would retire",dry); self.assertIn("Would remove owned stopped recovery pin",dry)
        self.assertTrue(all(d.exists() for _,d,_ in copies)); self.assertFalse(any(a[:2] in (("image","rm"),("container","rm")) for a in self.calls))
        result=self.run_retention(True)
        self.assertIn("Observed free-space change",result)
        self.assertEqual([d.exists() for _,d,_ in copies],[False,False,True,True,True])
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.state.glob("receipt-*")})
        self.assertEqual(len(list(self.state.glob("retention-*.json"))),2)
        self.assertTrue(all(json.loads(p.read_text())["stage"]=="files-removed" for p in self.state.glob("retention-*.json")))
        # .dev1 old image has no other references. .dev2 is still a candidate
        # only in the expired receipt, so both owned aliases and pins expire.
        self.assertNotIn(f"{1:064x}",self.inventory)
        self.assertNotIn(f"{2:064x}",self.inventory)
        self.assertIn(f"{3:064x}",self.inventory)
        self.assertTrue(all("--force" not in a and "prune" not in a for a in self.calls))
        self.run_retention(True)  # absent old pins/aliases tolerate retry
        self.assertEqual([d.exists() for _,d,_ in copies],[False,False,True,True,True])

    def test_manual_partial_foreign_explicit_critical_and_legacy_ownership(self):
        copies=[self.create(n,legacy=(n==1),critical=(n==2)) for n in range(1,9)]
        (self.state/("keep-"+copies[2][0])).touch()
        (copies[3][1]/".keep").touch()
        (self.backups/"unexpected-partial").mkdir()
        foreign=self.create(9,phase="manually-recovered")
        result=self.run_retention(True)
        self.assertFalse(copies[0][1].exists())
        self.assertTrue(all(d.exists() for _,d,_ in copies[1:4]))
        self.assertFalse(copies[4][1].exists())
        self.assertTrue(all(d.exists() for _,d,_ in copies[5:]))
        self.assertTrue(foreign[1].exists() and (self.backups/"unexpected-partial").exists())
        self.assertIn("references are incomplete",result)
        self.assertFalse(any(a[:2] in (("image","rm"),("container","rm")) for a in self.calls))

    def test_legacy_owned_unknown_and_shared_image_preserved(self):
        copies=[self.create(n,legacy=(n==1),old=2 if n==5 else None) for n in range(1,6)]
        result=self.run_retention(True)
        self.assertFalse(copies[0][1].exists() or copies[1][1].exists())
        self.assertIn("protected recovery",result)
        self.assertIn(f"{1:064x}",self.inventory)
        self.assertIn(f"{2:064x}",self.inventory)
        self.assertIn("otkrytie-rollback:sha-"+iid(2)[7:],self.tags)

    def test_three_survivors_are_verified_even_if_stamp_is_trusted(self):
        copies=[self.create(n) for n in range(1,5)]
        data=copies[-1][1]/"backup/x-database.sql.gz"
        data.write_bytes(b"corrupt")
        self.assertIn("could not confirm three healthy",self.run_retention(True))
        self.assertTrue(all(d.exists() for _,d,_ in copies))

    def test_foreign_stopped_container_and_stale_alias(self):
        copies=[self.create(n) for n in range(1,6)]
        self.inventory["f"*64]={"Image":iid(1),"Mounts":[]}
        alias="otkrytie-rollback:sha-"+iid(2)[7:]
        self.tags[alias]=iid(88)
        result=self.run_retention(True)
        self.assertIn("another container/pin",result)
        self.assertIn("Keep moved image alias",result)
        self.assertIn(f"{1:064x}",self.inventory)
        self.assertEqual(self.tags[alias],iid(88))

    def test_symlink_unmanifested_or_mount_prevents_retirement(self):
        copies=[self.create(n) for n in range(1,5)]
        rogue=copies[0][1]/"rogue"; rogue.symlink_to(self.dir/"elsewhere")
        self.assertIn("unverified/legacy",self.run_retention(True))
        self.assertTrue(copies[0][1].exists()); rogue.unlink()
        rogue.write_text("not recorded")
        self.assertIn("Unexpected backup members",self.run_retention(True))
        rogue.unlink()
        with patch.object(cli,"mount_paths",return_value={copies[0][1]/"backup"}):
            self.assertIn("Backup contains a mount",self.run_retention(True))
        self.assertTrue(copies[0][1].exists())

    def test_keep_after_file_retirement_preserves_remaining_owned_image(self):
        copies=[self.create(n) for n in range(1,5)]
        run,dest,t=copies[0]; normal=cli.docker.side_effect
        def fail(*args):
            if args[:2]==("container","rm"): raise RuntimeError("synthetic Docker failure")
            return normal(*args)
        with patch.object(cli,"docker",side_effect=fail), self.assertRaisesRegex(RuntimeError,"synthetic Docker"):
            self.run_retention(True)
        self.assertFalse(dest.exists())
        (self.state/("keep-"+run)).touch()
        report=self.run_retention(True)
        self.assertIn("backup files already retired",report)
        self.assertIn(f"{1:064x}",self.inventory)
        self.assertIn("otkrytie-rollback:sha-"+iid(1)[7:],self.tags)
        check=subprocess.run([str(ROOT/"scripts/otkrytie-update"),"check-local-backup","--run",run,
                              "--state-dir",str(self.state)],capture_output=True,text=True)
        self.assertEqual(check.returncode,1)
        self.assertIn("receipt preserved",check.stderr)

    def test_quarantine_crash_retry_and_active_entrypoint(self):
        copies=[self.create(n) for n in range(1,5)]
        run,dest,t=copies[0]
        real=cli.shutil.rmtree
        with patch.object(cli.shutil,"rmtree",side_effect=OSError("synthetic deletion failure")) as rm:
            rm.avoids_symlink_attacks=True
            with self.assertRaisesRegex(OSError,"synthetic deletion failure"):
                self.run_retention(True)
        q=self.backups/(".retention-"+run); self.assertTrue(q.exists());self.assertFalse(dest.exists())
        marker=self.state/("retention-"+run+".json")
        self.assertEqual(json.loads(marker.read_bytes())["stage"],"quarantined")
        self.run_retention(True)
        self.assertFalse(q.exists() or dest.exists())
        self.assertEqual(json.loads(marker.read_bytes())["stage"],"files-removed")
        cli.save(self.state/cli.ACTIVE,dict(run="fixture",phase="migrating",dest="/keep"))
        # Enter through real shell CLI. Active block is read-only without Docker.
        result=subprocess.run([str(ROOT/"scripts/otkrytie-update"),"retention-plan","--state-dir",str(self.state)],
                              capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr); self.assertIn("blocked by active transaction",result.stdout)
        self.assertTrue((self.state/cli.ACTIVE).exists())

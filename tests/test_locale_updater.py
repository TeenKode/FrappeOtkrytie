import base64
import csv
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
import app_update as cli
import app_update_backup as backup
import app_update_locale as locale
from app_update_release import DIRECT, identity


def sample(version, *, added=None, init=None, metadata=None, role="school", po="one", corrupt_record=False):
    prefix = "otkrytie-" + version + ".dist-info/"
    files = {
        "otkrytie/locale/ru.po": po.encode(),
        "otkrytie/__init__.py": (init or f'"""School-specific extensions for Frappe Education."""\n\n__version__ = "{version}"\n').encode(),
        "otkrytie/hooks.py": role.encode(),
        "otkrytie/patches.txt": b"",
        prefix + "METADATA": (metadata or f"Name: otkrytie\nVersion: {version}\n\nbody").encode(),
    }
    if added: files.update(added)
    out = io.BytesIO(); record = io.StringIO(); writer = csv.writer(record)
    with ZipFile(out, "w") as z:
        def add(name, data):
            zi = ZipInfo(name); zi.external_attr = 0o100644 << 16; z.writestr(zi, data)
        for name, data in files.items():
            add(name,data)
            h = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            writer.writerow([name,"sha256="+h,str(len(data) + int(corrupt_record))])
        writer.writerow([prefix+"RECORD","",""]); add(prefix+"RECORD",record.getvalue())
    return out.getvalue()


class LocaleUpdater(unittest.TestCase):
    def test_proof_allows_only_translation_and_literal_version(self):
        old, ver = "0.1.0.dev7", "0.1.0.dev8"
        base = locale.normalized(sample(old), old)
        norm = lambda **opts: locale.normalized(sample(ver, **opts), ver)
        self.assertEqual(base, norm(po="new words"))
        for opts in (dict(role="new permissions"), dict(added={"otkrytie/public/ui.js":b""}),
                     dict(added={"otkrytie/new_doctype.json":b"{}"}), dict(added={"otkrytie/patches.txt":b"migration"}),
                     dict(metadata=f"Name: otkrytie\nVersion: {ver}\nRequires-Dist: new\n\nbody"),
                     dict(metadata=f"Name: otkrytie\nVersion: {ver}\n\nchanged description")):
            with self.subTest(opts=opts): self.assertNotEqual(base, norm(**opts))
        for opts in (dict(init="__version__ = do_something()"), dict(corrupt_record=True),
                     dict(added={"otkrytie/../x":b""}), dict(metadata="Version: x\n\nbody")):
            with self.subTest(opts=opts), self.assertRaises(ValueError): norm(**opts)

    def test_no_new_flag_or_version_based_shortcut(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work); v5,v8="0.1.0.dev5","0.1.0.dev8"
            self.assertFalse(locale.locale_route(v8,"0.1.0.dev9",None,None,root))
            with self.assertRaisesRegex(ValueError, "exact published"):
                locale.locale_route(v5,v8,("a"*40,"b"*64),identity(v8),root,upstream=locale.AUDITED_CORE)
            (root/f"otkrytie-{v8}-py3-none-any.whl").write_bytes(sample(v8))
            with self.assertRaisesRegex(ValueError, "proof differs"):
                locale.locale_route(v5,v8,identity(v5),identity(v8),root,upstream=locale.AUDITED_CORE)

    def test_future_approved_next_wheel_is_classified_by_content_not_tag(self):
        # Model the time when dev9 was still an unpublished candidate; never
        # substitute these synthetic bytes for the now-known public dev9 release.
        unpublished = {v: pin for v, pin in locale.HISTORICAL.items() if v not in ("0.1.0.dev9", "0.1.0.dev10")}
        before_dev10 = {pair: pins for pair, pins in DIRECT.items() if pair[1] != "0.1.0.dev10"}
        historical_relation=locale.relation
        def prepublication_relation(old,new,**kwargs):
            if new=="0.1.0.dev10":
                if old=="0.1.0.dev9": return 1
                raise ValueError("skipped historical test candidate")
            return historical_relation(old,new,**kwargs)
        with patch.object(locale,"relation",side_effect=prepublication_relation), patch.dict(DIRECT, before_dev10, clear=True), patch.dict(locale.HISTORICAL, unpublished, clear=True), tempfile.TemporaryDirectory() as work:
            root = Path(work); old, ver = "0.1.0.dev8", "0.1.0.dev9"
            baseline=locale.normalized(sample(old),old)
            def choose(v, n, blob, source, previous=None, core=locale.AUDITED_CORE):
                wheel=root/f"otkrytie-{n}-py3-none-any.whl"; wheel.write_bytes(blob)
                bits=("1"*40,hashlib.sha256(blob).hexdigest())
                with patch.dict(locale.PROOFS,{identity(old)[1]:baseline}):
                    return locale.locale_route(v,n,source,bits,root,previous,core),bits
            allowed, bits = choose(old,ver,sample(ver,po="new"),identity(old))
            self.assertEqual(allowed[1]["wheel"],bits[1])
            for blob in (sample(ver,role="changed hook"),sample(ver,added={"otkrytie/doctype.json":b"schema"})):
                self.assertIsNone(choose(old,ver,blob,identity(old))[0])
            n="0.1.0.dev10"
            self.assertIsNotNone(choose(ver,n,sample(n),bits,allowed[1])[0])
            self.assertIsNone(choose(ver,n,sample(n),bits)[0])
            self.assertIsNone(choose(ver,n,sample(n),bits,dict(allowed[1],wheel="2"*64))[0])
            changed=sample(ver,role="new school hook",added={"otkrytie/new.json":b"{}"})
            rejected, changed_bits=choose(old,ver,changed,identity(old))
            self.assertIsNone(rejected)
            # This is the profile that the FULL route may later retain, after actual validation.
            new_profile=locale.published_profile(ver,changed_bits,root,locale.AUDITED_CORE)
            self.assertNotEqual(new_profile["normalized"],baseline)
            future=sample(n,role="new school hook",added={"otkrytie/new.json":b"{}"},po="more")
            self.assertIsNotNone(choose(ver,n,future,changed_bits,new_profile)[0])
            self.assertIsNone(choose(ver,n,future,changed_bits,dict(new_profile,schema=1))[0])
            self.assertIsNone(choose(ver,n,future,changed_bits,dict(new_profile,revision="2"*40))[0])
            self.assertIsNone(choose(ver,n,future,changed_bits,dict(new_profile,upstream={"frappe":"other"}))[0])
            self.assertIsNone(choose(ver,n,sample(n),changed_bits,new_profile)[0])
            self.assertIsNone(choose(old,ver,sample(ver),identity(old),core={"frappe":"17"})[0])
            with self.assertRaisesRegex(ValueError,"skipped"):
                choose(old,n,sample(n),identity(old))

    def test_published_dev9_rejects_synthetic_release_identity(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work); old, ver = "0.1.0.dev8", "0.1.0.dev9"
            blob = sample(ver); (root/f"otkrytie-{ver}-py3-none-any.whl").write_bytes(blob)
            fake = ("a"*40, hashlib.sha256(blob).hexdigest())
            with self.assertRaisesRegex(ValueError, "exact published target"):
                locale.locale_route(old, ver, identity(old), fake, root, upstream=locale.AUDITED_CORE)
            with self.assertRaisesRegex(ValueError, "wheel proof differs"):
                locale.locale_route(old, ver, identity(old), identity(ver), root, upstream=locale.AUDITED_CORE)

    def test_only_known_idle_dispatchers_have_short_grace(self):
        ep=["/usr/local/bin/entrypoint.sh"]
        rows={n: {"Config":{"Entrypoint":ep,"Cmd":cmd}} for n,cmd in (
            ("scheduler",["bench","schedule"]),("websocket",["node",cli.BENCH+"/apps/frappe/socketio.js"]),
            ("backend",["bench","schedule"]))}
        self.assertEqual(cli.stop_grace(["scheduler","websocket"],rows,True,True),"5")
        self.assertEqual(cli.stop_grace(["scheduler"],rows,True,False),"30")
        self.assertEqual(cli.stop_grace(["backend"],rows,False,True),"120")
        rows["websocket"]["ExecIDs"]=["in-flight"]
        self.assertEqual(cli.stop_grace(["scheduler","websocket"],rows,True,True),"30")
        rows["scheduler"]["Config"]["Cmd"]=["other"]
        self.assertEqual(cli.stop_grace(["scheduler"],rows,True,True),"30")

    def test_isolated_seed_and_cleanup_after_error(self):
        calls=[]; timings={}
        def d(*a):
            calls.append(a)
            if a[0]=="run":
                self.assertNotIn("-v",a); self.assertNotIn("-p",a)
                return a[a.index("--network-alias")+1]
            return "synthetic"
        with patch.object(backup.subprocess,"run",return_value=Mock(returncode=0)) as proc:
            with self.assertRaisesRegex(OSError,"disk full"):
                with backup.isolated_restore(d,"previous","db-img","redis-img",timings=timings) as ready:
                    self.assertEqual(ready[0], "bench")
                    raise OSError("disk full")
        self.assertEqual([c.args[0][-1] for c in proc.call_args_list if c.args[0][1]=="rm"],["bench","redis","db"])
        self.assertTrue(any(backup.SEED_RESTORE_SITE in c for c in calls))
        self.assertFalse(any("new-site" in c for c in calls))
        self.assertIn(("network","rm","synthetic"),calls)
        self.assertEqual(set(timings), {
            "isolated restore: start DB/Redis and old app",
            "isolated restore: configure disposable bench",
            "isolated restore: seed disposable site directories",
            "isolated restore: clean temporary containers/network",
        })

    def test_partial_isolated_setup_cleans_only_started_resources(self):
        calls=[]
        def d(*args):
            calls.append(args)
            if args[:2]==("network","create"): return "private-net"
            if args[0]=="run":
                alias=args[args.index("--network-alias")+1]
                if alias=="bench": raise RuntimeError("synthetic startup failure")
                return alias
            return ""
        with patch.object(backup.subprocess,"run",return_value=Mock(returncode=0)) as proc:
            with self.assertRaisesRegex(RuntimeError,"startup failure"):
                with backup.isolated_restore(d,"old","db-img","redis-img"):
                    self.fail("Failed setup must not yield a restore target")
        self.assertEqual([c.args[0][-1] for c in proc.call_args_list if c.args[0][1]=="rm"],["redis","db"])
        self.assertIn(("network","rm","private-net"),calls)

    def test_seed_uses_only_new_private_local_config(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            cwd = Path(work); (cwd/"sites").mkdir()
            proc=[sys.executable,"-c",backup.SEED_RESTORE_SITE,"restore-check.localhost"]
            subprocess.run(proc, check=True, cwd=cwd)
            cfg=cwd/"sites/restore-check.localhost"
            obj=json.loads((cfg/"site_config.json").read_text())
            self.assertEqual(set(obj),{"db_name","db_password","db_type"})
            self.assertEqual(obj["db_type"],"mariadb")
            self.assertEqual(cfg.stat().st_mode & 0o777,0o700)
            self.assertTrue((cfg/"locks").is_dir())
            self.assertNotEqual(subprocess.run(proc,cwd=cwd,capture_output=True).returncode,0)

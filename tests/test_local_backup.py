"""Local policy must never bypass space checks, recovery fencing, or the old default."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
import app_update as cli
import app_update_backup as backup


class LocalBackupTests(unittest.TestCase):
    def test_no_automatic_fallback_or_volatile_local_storage(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name)
            for mode, fs in (("independent","ext4"), ("local","nfs4"), ("local","tmpfs"), ("bad","ext4")):
                with self.subTest(mode=mode,fs=fs), patch.object(backup.subprocess,"check_output",return_value=json.dumps(
                        {"filesystems":[{"fstype":fs}]})), self.assertRaises(ValueError):
                    backup.backup_destination(path,mode)

    def test_local_directory_owner_permissions_and_symlinks(self):
        location = Path("/safe/private")
        with patch.object(backup.os,"geteuid",return_value=0), patch.object(Path,"resolve",return_value=location), \
             patch.object(Path,"is_dir",return_value=True), patch.object(backup.subprocess,"check_output",
                    return_value='{"filesystems":[{"fstype":"ext4"}]}'), patch.object(Path,"stat") as stat:
            def permitted(path):
                return Mock(st_uid=0,st_mode=0o40700 if path == location else 0o40755)
            stat.side_effect = None
            stat.return_value = permitted(location)
            self.assertEqual(backup.backup_destination(location,"local"),location)
            for name, uid, perms in ((location,1,0o40700),(location,0,0o40750),(Path("/alias"),0,0o40700)):
                with self.subTest(name=name,uid=uid,perms=perms), self.assertRaises(ValueError):
                    stat.return_value = Mock(st_uid=uid,st_mode=perms)
                    backup.backup_destination(name,"local")

    def test_shared_disk_sums_requirements_split_disks_check_each(self):
        dest, engine = Mock(), Mock()
        dest.stat.return_value.st_dev=1
        for device, available, ok in ((1,111,False),(1,160,True),(2,119,False),(2,140,True)):
            with self.subTest(device=device,available=available):
                engine.stat.return_value.st_dev=device
                with patch.object(backup,"GIB",100), patch.object(backup.shutil,"disk_usage",return_value=Mock(free=available)):
                    if ok: backup.space_budget(dest,engine,10)
                    else:
                        with self.assertRaisesRegex(ValueError,"Insufficient free space"):
                            backup.space_budget(dest,engine,10)

    def test_forbid_docker_data_and_measure_only_synthetic_paths(self):
        with tempfile.TemporaryDirectory() as name:
            p=Path(name); eng=p/"docker"; data=p/"mounted"; site="test.localhost"
            eng.mkdir()
            def command(*args):
                if args[0]=="info": return str(eng)
                return "100"+chr(9)+args[-1]
            rows={x:{"Id":x,"Mounts":[{"Source":str(data)}]} for x in ("db","backend")}
            with patch.object(backup,"space_budget") as checked:
                backup.local_space(command,p/"safe",rows,site,p/"state")
                checked.assert_called_once_with(p/"safe",eng,200)
                for bad in (p,eng/"backups",data,p/"state"/"backup"):
                    with self.assertRaisesRegex(ValueError,"outside Docker"):
                        backup.local_space(command,bad,rows,site,p/"state")

    def test_change_only_backup_fields_preserve_receipt_block_during_recovery(self):
        with tempfile.TemporaryDirectory() as name, patch.object(cli,"STATE",Path(name)), \
                patch.object(cli,"context"), patch.object(cli.Stack,"preflight"), \
                patch.object(cli,"backup_destination",return_value=Path("/root/copies")) as destination:
            p=Path(name); cfg=p/"config.json"
            old={"project":"smoke","site":"fixture.localhost","files":["/root/fixture"],"backup_dir":"/mnt/nfs"}
            cfg.write_text(json.dumps(old))
            receipt=p/"receipt-prior.json"; receipt.write_text("unchanged")
            args=["set-backup","--state-dir",name,"--backup-mode","local","--backup-dir","/root/copies"]
            cli.main(args)
            self.assertEqual(json.loads(cfg.read_text()),dict(old,backup_mode="local",backup_dir="/root/copies"))
            destination.assert_called_once_with("/root/copies","local")
            self.assertEqual(receipt.read_text(),"unchanged")
            raw=cfg.read_bytes()
            (p/cli.ACTIVE).write_text(json.dumps(dict(run="1",phase="migrating",dest="/mnt/previous")))
            with self.assertRaisesRegex(ValueError,"Existing transaction"):
                cli.main(args)
            self.assertEqual(cfg.read_bytes(),raw)
            with self.assertRaisesRegex(ValueError,"Backup options require"):
                cli.main(["apply","--backup-mode","local","--state-dir",name])

    def test_local_pins_exact_identity_non_destructive_and_prune_loss(self):
        ids = ["sha256:" + x*64 for x in "abcd"]
        base, old, db, redis = ids
        record = dict(image_storage=cli.PIN_MODE, backup_mode="local", original_id=base, retained_id=old,
                      original="otkrytie-four-apps-original:sha-"+base[7:], retained="otkrytie-rollback:sha-"+old[7:],
                      db_image=db, redis_image=redis, redis_cache_image=redis, old_revision="e"*40, old_wheel="f"*64)
        labels = {cli.PREFIX+"base-image-id":base, cli.PREFIX+"wheel-sha256":"f"*64,
                  "org.opencontainers.image.revision":"e"*40}
        images = {i:dict(Id=i, Config={"Volumes":{"/declared":{}}, "Labels":labels},
                         RootFS={"Layers":["base","extra"] if i == old else ["base"]}) for i in ids}
        images.update({record["original"]:images[base],record["retained"]:images[old]})
        containers = {}
        def daemon(*args):
            if args[:2] == ("image","ls"):
                tag = args[-1].removeprefix("reference=")
                return images[tag]["Id"] if tag in images else ""
            if args[:2] == ("container","ls"):
                name=args[-1].removeprefix("name=^/").removesuffix("$")
                return name if name in containers else ""
            self.assertEqual(args[:2],("container","create"))
            self.assertIn("--tmpfs",args); self.assertIn("/declared",args)
            name=args[args.index("--name")+1]; ref=args[-1]; iid=images[ref]["Id"]; self.assertNotIn(name,containers)
            containers[name]={"Name":"/"+name,"Image":iid,"State":{"Status":"created"},
                "Config":{"Image":ref, "Labels":{cli.PIN_LABEL:iid}},"Mounts":[],
                "HostConfig":{"ReadonlyRootfs":True,"NetworkMode":"none","RestartPolicy":{"Name":"no"}}}
            return name
        with patch.object(cli,"docker",side_effect=daemon) as d, patch.object(cli,"image",side_effect=images.__getitem__), \
             patch.object(cli,"live",side_effect=containers.__getitem__):
            with self.assertRaisesRegex(ValueError,"Missing/ambiguous"): cli.local_pins(record)
            cli.local_pins(record,create=True)
            for create in (True,False): cli.local_pins(record, create=create)
            self.assertEqual(sum(c.args[:2] == ("container","create") for c in d.call_args_list),4)
            self.assertEqual(containers[cli.pin_name(base)]["Config"]["Image"], record["original"])
            self.assertEqual(containers[cli.pin_name(old)]["Config"]["Image"], record["retained"])
            self.assertEqual(containers[cli.pin_name(db)]["Config"]["Image"], db)
            containers[cli.pin_name(base)]["Config"]["Image"] = base
            with self.assertRaisesRegex(ValueError,"Invalid local recovery pin"): cli.local_pins(record)
            containers[cli.pin_name(base)]["Config"]["Image"] = record["original"]
            containers[cli.pin_name(db)]["Image"] = old
            with self.assertRaisesRegex(ValueError,"Invalid local recovery pin"): cli.local_pins(record,True)
            containers[cli.pin_name(db)]["Image"] = db
            images[old]["RootFS"]["Layers"]=["different","extra"]
            with self.assertRaisesRegex(ValueError,"layer chain"): cli.local_pins(record)
            images[old]["RootFS"]["Layers"]=["base","extra"]
            with self.assertRaisesRegex(ValueError,"wheel checksum"): cli.local_pins(dict(record,old_wheel="0"*64))
            images[record["original"]]=images[db]
            with self.assertRaisesRegex(ValueError,"tag moved"): cli.local_pins(record)
            del images[record["original"]]
            cli.local_pins(record)  # classic store lost only alias, the immutable ID/pin still exists
            with self.assertRaisesRegex(ValueError,"Missing recovery tag"): cli.local_pins(record,True)
            images[record["original"]]=images[base]
            containers.pop(cli.pin_name(old))
            with self.assertRaisesRegex(ValueError,"Missing/ambiguous"): cli.local_pins(record)

    def test_recovery_receipt_rejects_damaged_metadata_without_docker(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            (path/"recovery.json").write_text("{}")
            (path/"checksums.json").write_text(json.dumps({"recovery.json":"0"*64}))
            with patch.object(cli,"docker") as daemon, self.assertRaisesRegex(ValueError,"checksum mismatch"):
                cli.check_saved_pins({"dest":name, "old":"invalid","backup_checksum":backup.sha(path/"checksums.json")})
            daemon.assert_not_called()

    def test_native_scratch_is_removed_on_backup_and_copy_failure_only_exact_path(self):
        loc = "/tmp/otkrytie-backup.ABCDef12"
        for fail in ("bench", "cp", "badpath"):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as name:
                calls=[]
                def d(*cmd):
                    calls.append(cmd)
                    if "mktemp" in cmd: return "/tmp" if fail=="badpath" else loc
                    if fail in cmd: raise RuntimeError("synthetic failure")
                with self.assertRaises((RuntimeError,ValueError)):
                    backup.archive(d,"backend","demo.localhost",Path(name),None,[])
                cleanup=[c for c in calls if "rm" in c]
                self.assertEqual(cleanup,[] if fail=="badpath" else [("exec","backend","rm","-rf","--",loc)])

    def test_verify_files_checks_against_receipt_and_refuses_changed_data(self):
        with tempfile.TemporaryDirectory() as name, patch.object(cli,"local_pins") as pins:
            dest=Path(name); recovery=dest/"recovery.json"; data=dest/"synthetic-file"
            recovery.write_text('{"retained_id": "old"}'); data.write_text("payload")
            manifest=dest/"checksums.json"
            manifest.write_text(json.dumps({p.name:backup.sha(p) for p in (recovery,data)}))
            tx={"dest":name,"old":"old","backup_checksum":backup.sha(manifest)}
            cli.check_saved_pins(tx,verify_files=True); pins.assert_called_once()
            data.write_text("tampered")
            with self.assertRaisesRegex(ValueError,"file missing or checksum"): cli.check_saved_pins(tx,verify_files=True)
            manifest.write_text("{}")
            with self.assertRaisesRegex(ValueError,"manifest mismatch"): cli.check_saved_pins(tx,verify_files=True)

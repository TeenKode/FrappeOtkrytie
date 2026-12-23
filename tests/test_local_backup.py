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
                    if ok: backup.space_budget(dest,engine,0,10)
                    else:
                        with self.assertRaisesRegex(ValueError,"Insufficient free space"):
                            backup.space_budget(dest,engine,0,10)

    def test_forbid_docker_data_and_measure_only_synthetic_paths(self):
        with tempfile.TemporaryDirectory() as name:
            p=Path(name); eng=p/"docker"; data=p/"mounted"; site="test.localhost"
            eng.mkdir()
            def command(*args):
                if args[0]=="info": return str(eng)
                return "100"+chr(9)+args[-1]
            rows={x:{"Id":x,"Mounts":[{"Source":str(data)}]} for x in ("db","backend")}
            with patch.object(backup,"space_budget") as checked:
                backup.local_space(command,p/"safe",rows,site,500,p/"state")
                checked.assert_called_once_with(p/"safe",eng,500,200)
                for bad in (p,eng/"backups",data,p/"state"/"backup"):
                    with self.assertRaisesRegex(ValueError,"outside Docker"):
                        backup.local_space(command,bad,rows,site,500,p/"state")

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

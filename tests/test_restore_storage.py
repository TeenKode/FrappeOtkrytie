"""Optional RAM-backed throwaway rehearsal, never volatile recovery media."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import app_update_backup as backup

M=backup.MIB
G=backup.GIB


class RestoreStorageTests(unittest.TestCase):
    def test_warm_db_uses_only_resident_pages_of_the_exact_capped_container(self):
        cid = "a"*64
        cap = 1395*M
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proc = root/"proc"/"42"
            proc.mkdir(parents=True)
            docker = Mock(return_value="42")
            def sample():
                return backup.warm_db_bytes(docker, cid, cap, proc=root/"proc", cgroups=root/"cg")
            for name in (cid, f"docker-{cid}.scope"):
                directory = root/"cg"/"system.slice"/name
                directory.mkdir(parents=True)
                (proc/"cgroup").write_text(f"0::/system.slice/{name}\n")
                files = {"cgroup.procs":"42\n43\n", "memory.max":str(cap), "memory.current":str(510*M),
                         "memory.stat":f"file {210*M}\nshmem {100*M}\nother 1\nanon {260*M}\n"}
                for key, text in files.items():
                    (directory/key).write_text(text)
                self.assertEqual(sample(), 360*M)
                docker.assert_called_with("inspect", "--format", "{{.State.Pid}}", cid)
                for key, bad in (("cgroup.procs","142"), ("memory.max","max"), ("memory.max",str(cap+1)),
                                 ("memory.current",str(cap+1)), ("memory.current","1"),
                                 ("memory.stat","anon 2"), ("memory.stat","anon 1\nshmem -1"),
                                 ("memory.stat","anon 1\nshmem 1\nshmem 2")):
                    with self.subTest(key=key, bad=bad):
                        (directory/key).write_text(bad)
                        self.assertEqual(sample(), 0)
                        (directory/key).write_text(files[key])
                for unknown in ("0::/system.slice", "1:memory:/docker/"+cid, "0::/../"+cid):
                    (proc/"cgroup").write_text(unknown)
                    self.assertEqual(sample(), 0)
            docker.side_effect = RuntimeError("no container")
            self.assertEqual(sample(), 0)

    def test_recheck_counts_warm_db_once_and_keeps_full_host_reserve(self):
        ram = 883*M
        command = Mock(return_value="395625842\t/var/lib/mysql")
        for used,available,expected in (
            ((320*M,330*M),2099*M,ram), ((330*M,320*M),2099*M-1,0),
            ((320*M,0),2099*M,0), ((0,0),2419*M,ram), ((0,0),2419*M-1,0),
        ):
            with self.subTest(used=used,available=available), \
                    patch.object(backup,"host_memory",return_value=(available,True)), \
                    patch.object(backup,"warm_db_bytes",side_effect=used):
                result = backup.restore_storage(command,"live",minimum=ram,warm_db="d"*64)
                self.assertEqual(result.ram_bytes,expected)
                self.assertIn("1024 MiB reserve",result.explanation)
                self.assertIn(f"already accounted for {min(used)//M} MiB",result.explanation)
        with patch.object(backup,"host_memory",return_value=(2300*M,True)), \
                patch.object(backup,"warm_db_bytes") as usage:
            self.assertFalse(backup.restore_storage(command,"live",minimum=ram,warm_db="live").ram_bytes)
            command.return_value = f"{400*M}\t/var/lib/mysql"
            result = backup.restore_storage(command,"live",minimum=ram,warm_db="d"*64)
            self.assertEqual(result.ram_bytes,0)
            self.assertIn("need 928 MiB tmpfs, prepared 883 MiB",result.explanation)
            usage.assert_not_called()

    def test_size_budget_and_all_unknown_or_insufficient_inputs_use_disk(self):
        # Approximate the real 395.6 MB DB, with room for native DDL and files.
        db=395606066
        ram=backup.scratch_bytes(db)
        need=ram+backup.RAM_DB_OVERHEAD+backup.RAM_HOST_RESERVE
        self.assertEqual(ram,883*M)
        self.assertLess(ram,G)
        command=Mock(return_value=f"{db}\t/var/lib/mysql")
        for available, expected in ((need-1,0),(need,ram),(4*G,ram)):
            with self.subTest(available=available), patch.object(backup,"host_memory",return_value=(available,True)):
                self.assertEqual(backup.restore_storage(command,"live-db").ram_bytes,expected)
        with patch.object(backup,"host_memory",return_value=(4*G,True)):
            command.return_value=f"{G}\t/var/lib/mysql"
            self.assertFalse(backup.restore_storage(command,"live-db").ram_bytes)
            command.return_value="not a size"
            self.assertFalse(backup.restore_storage(command,"live-db").ram_bytes)
            # On second check, enforce the original cap even if source shrank.
            command.return_value="52428800\t/var/lib/mysql"
            with patch.object(backup,"host_memory",return_value=(need-1,True)):
                self.assertFalse(backup.restore_storage(command,"live-db",minimum=ram).ram_bytes)
        with patch.object(backup,"host_memory",side_effect=ValueError("uncertain")):
            self.assertFalse(backup.restore_storage(command,"live-db").ram_bytes)

    def test_host_and_cgroup_accounting_considers_docker_and_updater_ancestors(self):
        for version in ("1","2"):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as t:
                p=Path(t); proc=p/"proc"; gc=p/"cgroup"; mount=gc if version=="2" else gc/"memory"; mount.mkdir(parents=True)
                (proc/"self").mkdir(parents=True); (proc/"42").mkdir(); (p/"docker").mkdir()
                pid=p/"docker.pid"; pid.write_text("42\n"); (proc/"42"/"comm").write_text("dockerd\n")
                (proc/"meminfo").write_text("MemAvailable:    8388608 kB\nSwapTotal: 0 kB\n")
                def path(kind):
                    return ("0::" if version=="2" else "5:memory:")+kind+"\n"
                (proc/"self"/"cgroup").write_text(path("/slice/cli"))
                (proc/"42"/"cgroup").write_text(path("/docker.service"))
                def limits(rel,cap,used):
                    d=mount/rel; d.mkdir(parents=True,exist_ok=True)
                    (d/("memory.max" if version=="2" else "memory.limit_in_bytes")).write_text(str(cap))
                    (d/("memory.current" if version=="2" else "memory.usage_in_bytes")).write_text(str(used))
                limits("",6*G,2*G)
                limits("slice",4*G,1*G); limits("slice/cli",4*G,1*G)
                limits("docker.service",3*G,1*G)
                (mount/"slice/cli/cgroup.procs").write_text(str(os.getpid())+"\n")
                (mount/"docker.service/cgroup.procs").write_text("42\n")
                def d(*a,name=os.uname().nodename,limited=True,swap=True):
                    return "\n".join(json.dumps(x) for x in (name,8*G,limited,swap,version,str(p/"docker")))
                stat=Path.stat
                def owner(self,*a,**k):
                    return SimpleNamespace(st_uid=0) if self==proc/"42" else stat(self,*a,**k)
                with patch.object(Path,"stat",owner):
                    self.assertEqual(backup.host_memory(d,proc=proc,cgroups=gc,pid_file=pid),(2*G,True))
                    for extra in ({"name":"foreign"},{"limited":False}):
                        with self.assertRaisesRegex(ValueError,"Docker host"):
                            backup.host_memory(lambda *a:d(*a,**extra),proc=proc,cgroups=gc,pid_file=pid)
                    (proc/"meminfo").write_text("MemAvailable: 8388608 kB\nSwapTotal: 1048576 kB\n")
                    with self.assertRaisesRegex(ValueError,"swap"):
                        backup.host_memory(lambda *a:d(*a,swap=False),proc=proc,cgroups=gc,pid_file=pid)
                    limits("",6*G,5*G)
                    self.assertEqual(backup.host_memory(d,proc=proc,cgroups=gc,pid_file=pid),(G,True))
                    # Unobservable Docker cgroup or foreign daemon identity cannot qualify.
                    (mount/"docker.service/cgroup.procs").write_text("999\n")
                    with self.assertRaisesRegex(ValueError,"map"): backup.host_memory(d,proc=proc,cgroups=gc,pid_file=pid)
                    (proc/"42"/"cgroup").write_text(path("/unknown"))
                    with self.assertRaises(OSError): backup.host_memory(d,proc=proc,cgroups=gc,pid_file=pid)
                    (proc/"42"/"comm").write_text("proxy")
                    with self.assertRaisesRegex(ValueError,"identity"): backup.host_memory(d,proc=proc,cgroups=gc,pid_file=pid)

    def test_ram_db_only_uses_bounded_tmpfs_and_checks_actual_mount_limits(self):
        for fail in (None,"start","mount","limit","swap","cleanup","create"):
            with self.subTest(fail=fail):
                calls=[]; db="d"*64; ram=512*M; cap=ram+backup.RAM_DB_OVERHEAD
                storage=backup.RestoreStorage(ram,True,"fixture")
                def d(*a):
                    calls.append(a)
                    if a[:2]==("network","create"): return "net"
                    if a[:2]==("container","create"):
                        self.assertIn(f"/var/lib/mysql:rw,nosuid,nodev,size={ram}",a)
                        self.assertEqual(a[a.index("--memory")+1],str(cap))
                        self.assertEqual(a[a.index("--memory-swap")+1],str(cap))
                        self.assertNotIn("--debug-no-sync",a)
                        self.assertNotIn("-v",a);self.assertNotIn("-p",a)
                        if fail=="create": raise RuntimeError("unsupported mount")
                        return db
                    if a[:2]==("container","ls"): return ""
                    if a[0]=="start" and fail=="start": raise RuntimeError("cannot start")
                    if a[0]=="run":
                        self.assertNotIn("--tmpfs",a);self.assertNotIn("--memory",a)
                        return a[a.index("--network-alias")+1]
                    if "stat" in a: return "ext4 12 4096" if fail=="mount" else f"tmpfs {ram//4096} 4096"
                    if a[0]=="exec" and a[1]==db and "memory.swap.max" in str(a):
                        if fail=="swap": raise RuntimeError("effective swap limit differs")
                    elif a[0]=="exec" and a[1]==db and "memory.max" in str(a):
                        return "max" if fail=="limit" else str(cap)
                    return ""
                def proc(*a,**k):
                    return Mock(returncode=1 if fail=="cleanup" and a[0][1]=="rm" else 0)
                with patch.object(backup.subprocess,"run",side_effect=proc) as executed:
                    if fail:
                        err=ValueError if fail=="cleanup" else backup.ScratchUnavailable
                        with self.assertRaises(err):
                            with backup.isolated_restore(d,"old","db-image","redis-image",storage=storage):
                                if fail!="cleanup": self.fail("Invalid RAM target yielded")
                    else:
                        with backup.isolated_restore(d,"old","db-image","redis-image",storage=storage) as ready:
                            self.assertEqual(ready[0],"bench")
                    removed=[c.args[0][-1] for c in executed.call_args_list if c.args[0][1]=="rm"]
                    self.assertEqual(removed, [] if fail=="create" else [db] if fail=="start" else ["bench","redis",db])
                    self.assertIn(("network","rm","net"),calls)

    def test_failed_create_cleans_only_exact_owned_container_and_unknown_blocks(self):
        for exact in (True,False):
            db="d"*64; calls=[]
            def d(*a):
                calls.append(a)
                if a[:2]==("network","create"):return "net"
                if a[:2]==("container","create"):
                    raise RuntimeError("creation failed after create")
                if a[:2]==("container","ls"):return db
                if a[0]=="inspect":
                    created=next(c for c in calls if c[:2]==("container","create"))
                    name=created[created.index("--name")+1]
                    tag=created[created.index("--label")+1].split("=",1)[1]
                    return json.dumps([dict(Id=db,Name="/"+name,Image="db-image",Config={"Labels":{"io.teenkode.otkrytie.restore":tag if exact else "different"}})])
                return ""
            with patch.object(backup.subprocess,"run",return_value=Mock(returncode=0)) as ran:
                with self.assertRaises(backup.ScratchUnavailable if exact else ValueError):
                    with backup.isolated_restore(d,"old","db-image","redis-image",storage=backup.RestoreStorage(512*M,True,"fixture")):
                        self.fail("Failed create must not yield")
                self.assertEqual([c.args[0][-1] for c in ran.call_args_list if c.args[0][1]=="rm"],[db] if exact else [])

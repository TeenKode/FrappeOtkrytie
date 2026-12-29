"""Real Docker proof for the existing disposable updater canary (not a unit mock)."""
import json
from pathlib import Path
import sys
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
import app_update as cli
import app_update_backup as backup


def main(be,live_db,redis,site,checkpoint):
    if site!="rollback-smoke.localhost":
        raise ValueError("Only the native synthetic rollback fixture is supported")
    checkpoint=Path(checkpoint)
    recovery=json.loads((checkpoint/"recovery.json").read_text())
    old=recovery["retained_id"]
    db_image=cli.live(live_db)["Image"]
    redis_image=cli.live(redis)["Image"]
    assert cli.live(be)["Image"]==old and db_image==recovery["db_image"] and redis_image==recovery["redis_image"]
    versions=recovery["versions"]
    manifest=json.loads((checkpoint/"checksums.json").read_text())
    verify_archive=lambda: all(backup.sha(checkpoint/rel)==want for rel,want in manifest.items())
    assert verify_archive()
    source=backup.restore_storage(cli.docker,live_db)
    backup.show_restore_storage(source)
    if not source.ram_bytes:
        # Synthetic CI diagnostics only; normal operator plan uses the concise
        # fail-closed explanation instead of implementation/environment errors.
        available,swap=backup.host_memory(cli.docker)
        db_bytes=backup.source_db_size(cli.docker,live_db)
        raise RuntimeError(f"CI native RAM proof needs headroom: {source.explanation}; "
                           f"available={available}, db_bytes={db_bytes}, swap_cap={swap}")
    # The fallback decision gets real capacity input in production; make
    # insufficient available RAM deterministic on the synthetic runner only.
    with patch.object(backup,"host_memory",return_value=(0,True)):
        disk=backup.restore_storage(cli.docker,live_db)
    assert not disk.ram_bytes
    before=json.loads(cli.docker("exec",be,"env/bin/python","-c",backup.FINGERPRINT,site))
    for label,storage in (("ram",source),("disk",disk)):
        ids=[]; networks=[]; db=None
        def docker(*args,**kwargs):
            nonlocal db
            result=cli.docker(*args,**kwargs)
            if args[:2]==("network","create"): networks.append(result)
            if args[0]=="run" or args[:2]==("container","create"):
                ids.append(result)
                if args[args.index("--network-alias")+1]=="db":
                    db=result
            return result
        with backup.isolated_restore(docker,old,db_image,redis_image,storage=storage) as prepared:
            assert db is not None and db!=live_db and prepared.db==db
            if storage.ram_bytes and Path("/sys/fs/cgroup/cgroup.controllers").exists():
                used=backup.warm_db_bytes(docker,db,storage.ram_bytes+backup.RAM_DB_OVERHEAD)
                assert used>0, "Expected resident pages in the capped temporary DB cgroup"
                print("Verified isolated DB resident MiB:",used//backup.MIB,flush=True)
            # Only the test database created above, never the real source.
            kind=cli.docker("exec",db,"stat","-f","-c","%T","--","/var/lib/mysql")
            assert (kind=="tmpfs")==bool(storage.ram_bytes), (label,kind)
            durability=dict(line.split("\t",1) for line in cli.docker(
                "exec",db,"mariadb","--batch","--skip-column-names","-uroot","-p"+prepared.password,"-e",
                "SHOW GLOBAL VARIABLES WHERE Variable_name IN "
                "('innodb_flush_log_at_trx_commit','innodb_doublewrite','debug_no_sync')").splitlines())
            assert durability["innodb_flush_log_at_trx_commit"]=="1", durability
            assert durability["innodb_doublewrite"].lower() in ("on","1"), durability
            assert durability.get("debug_no_sync","off").lower() in ("off","0"), durability
            assert not any("no-sync" in arg or "innodb-flush" in arg for arg in cli.live(db)["Args"])
            def fsyncs():
                return int(cli.docker("exec",db,"mariadb","--batch","--skip-column-names","-uroot",
                                      "-p"+prepared.password,"-e","SHOW GLOBAL STATUS LIKE 'Innodb_data_fsyncs'").split()[-1])
            initial_fsyncs=fsyncs()
            assert backup.rehearse(docker,be,old,db_image,redis_image,site,checkpoint,checkpoint/"backup",versions,
                                   prepared=prepared)==before
            assert fsyncs()>initial_fsyncs, "Native restore did not perform expected InnoDB fsyncs"
        # Cleanup must complete for both modes, with the archive/source intact.
        assert ids and networks and all(not cli.docker("container","ls","-a","-q","--no-trunc","--filter","id="+cid) for cid in ids)
        assert all(not cli.docker("network","ls","-q","--no-trunc","--filter","id="+nid) for nid in networks)
        assert verify_archive()
        assert json.loads(cli.docker("exec",be,"env/bin/python","-c",backup.FINGERPRINT,site))==before
        print("Native isolated restore storage proof:",label,"passed",flush=True)


if __name__=="__main__":
    main(*sys.argv[1:])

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
import app_update_release as releases
from app_update_release import relation
from app_update_backup import backup_destination, copy_inputs, archive, rehearse, FINGERPRINT, SEED_RESTORE_SITE


class UpdateTests(unittest.TestCase):
    def test_upgrade_path(self):
        previews = [f"0.1.0.dev{n}" for n in range(1, 11)]
        for i, current in enumerate(previews):
            self.assertEqual(relation(current, current), 0)
            for j, requested in enumerate(previews):
                with self.subTest(current=current, requested=requested):
                    if i + 1 == j and requested != "0.1.0.dev10" and (current, requested) not in releases.DIRECT:
                        self.assertEqual(relation(current, requested), 1)
                    elif i != j:
                        with self.assertRaises(ValueError):
                            relation(current, requested)
        for bad in ("0.1.0.dev0","0.1.0.dev4","0.1.1.dev1","0.1.0","0.1.0.dev01"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                relation("0.1.0.dev2",bad)

    def test_direct_pair_binds_both_real_wheels_not_receipts_or_version_range(self):
        older, newer = "0.1.0.dev1", "0.1.0.dev5"
        src = releases.DEV1
        dst = (releases.HISTORICAL[newer]["source"], releases.HISTORICAL[newer]["wheel"])
        self.assertEqual(relation(older,newer,installed=src,target=dst),1)
        for field in ("installed","target"):
            for pos in range(2):
                kwargs=dict(installed=src,target=dst)
                bad=list(kwargs[field]); bad[pos]="0"*len(bad[pos]); kwargs[field]=tuple(bad)
                with self.subTest(field=field,pos=pos), self.assertRaisesRegex(ValueError,"exact published"):
                    relation(older,newer,**kwargs)
        for old,new in (("0.1.0.dev2",newer), (older,"0.1.0.dev6"), (newer,older), (older,"0.2.0.dev5")):
            with self.subTest(old=old,new=new), self.assertRaisesRegex(ValueError,"skipped"):
                relation(old,new,installed=src,target=dst)
        # A past local receipt must not override the stricter direct-source check.
        live={"frappe":"16","otkrytie":older}; a=dict(version=newer,source_revision=dst[0],
            files={f"otkrytie-{newer}-py3-none-any.whl":dst[1]})
        labels={"org.opencontainers.image.revision":"b"*40,cli.PREFIX+"wheel-sha256":src[1]}
        stack=MagicMock(); state=({},"old:tag","id",labels,"base","orig",live,"sites")
        with tempfile.TemporaryDirectory() as d, patch.object(cli,"STATE",Path(d)):
            (Path(d)/"receipt-local.json").write_text(json.dumps(dict(phase="complete",candidate="id",revision="b"*40,wheel=src[1])))
            with self.assertRaisesRegex(ValueError,"exact published"):
                cli.transact(stack,{"frappe":"16"},state,a,None,None,True)
            with self.assertRaisesRegex(ValueError,"Upstream stack differs"):
                cli.transact(stack,{"frappe":"other-stack"},state,a,None,None,True)
        stack.retag_override.assert_not_called()

    def test_direct_dev8_entries_require_the_published_bytes_on_both_ends(self):
        # Independent values from the published manifests; no range shortcut.
        target = ("3cb2490749deefb2d47d517be7568e19b3893a5d",
                  "0f0039322755e917c408c4bdad2b99540770b5a568964fb69bb756f566f59070")
        sources = {
            "0.1.0.dev5": ("c7981179d56f1eb3f5b3730c12c0384cb96ab254", "c6a9d5f7921cb2cfb77a5d0d909d578fc076e4e754da92cb2013a8ab16ae20e3"),
            "0.1.0.dev6": ("ab863d0ce4c2c0e5cbf36ef9173bed1a0a6ca2ac", "eab2f139f4144cb987cfcb2bac980ed3d223fba0166cc3d552479fc494c3e3c6"),
            "0.1.0.dev7": ("9d009bce31208b969a937208d8e5215c71687940", "6aed7bf2b249dff976a6de3ee9c43e904caa9e65709da9d543b4d6c70a21fcbd"),
        }
        for ver, bits in sources.items():
            dst = "0.1.0.dev8"
            with self.subTest(ver=ver):
                self.assertEqual(relation(ver, dst, installed=bits, target=target), 1)
                for i in range(4):
                    forged = list((*bits, *target))
                    forged[i] = "0" * len(forged[i])
                    with self.assertRaisesRegex(ValueError, "exact published"):
                        relation(ver, dst, installed=tuple(forged[:2]), target=tuple(forged[2:]))
                with self.assertRaisesRegex(ValueError, "skipped"):
                    relation(dst, ver, installed=target, target=bits)
                with self.assertRaisesRegex(ValueError, "skipped"):
                    relation(ver, "0.1.0.dev9", installed=bits, target=target)
        for old in ("0.1.0.dev1", "0.1.0.dev2", "0.1.0.dev3", "0.1.0.dev4", "0.1.1.dev5"):
            with self.subTest(old=old), self.assertRaisesRegex(ValueError, "skipped"):
                relation(old, "0.1.0.dev8", installed=sources["0.1.0.dev5"], target=target)

    def test_historical_tag_survives_channel_advance(self):
        # Stop at the public tag lookup: use an immutable historical manifest
        # for --tag, and simulate a newer approved release on mutable main.
        reviewed = (
            ("0.1.0.dev3", "0.1.0.dev4", "08e465b1473556cf829a4211e90fdf51ea3f3965",
             "3a3221caf5ec2ee700d2ec531ac51c7524c98402",
             "b4d7ac6e4e488354a04f85352019873e7fa22de63b46c37e30a5901cbeb74728",
             "0a6390f44762fa82eda545755fdee8d62ad38c9884543f05084b1c316d8d6660"),
            ("0.1.0.dev4", "0.1.0.dev5", "1f3b1d840e6b3346aa655dd8ea78ef74377f0929",
             "2109a99826ea5eb22dd787e3509dc8c4b2a733b5",
             "573751fbd87bd297a58325c01ba05392da19c17ea3e9367a8280ac019b4e139a",
             "73d64b83b6e512eaead9d40d6686b4c341ef1f95189e4ea7d07212a214af2adf"),
            ("0.1.0.dev5", "0.1.0.dev6", "075b9b9a3d6c7b5a54dba64d416ca55413359105",
             "c7981179d56f1eb3f5b3730c12c0384cb96ab254", "c6a9d5f7921cb2cfb77a5d0d909d578fc076e4e754da92cb2013a8ab16ae20e3",
             "4dc726c051f9f4dd4d47615a7dbdcfe65a430a0d8aabb18919d5e4cc2ac99618"),
            ("0.1.0.dev6", "0.1.0.dev7", "2ea408fee24eaa0898cb18ec4586b4628952ab84",
             "ab863d0ce4c2c0e5cbf36ef9173bed1a0a6ca2ac", "eab2f139f4144cb987cfcb2bac980ed3d223fba0166cc3d552479fc494c3e3c6",
             "88b4751f971a54f05df65158870024cea18631da4bed1aa8bfd002fd1f30a243"),
            ("0.1.0.dev7", "0.1.0.dev8", "0cbce52a5b084acb0b57f36895ccc63bfb3925fc",
             "9d009bce31208b969a937208d8e5215c71687940", "6aed7bf2b249dff976a6de3ee9c43e904caa9e65709da9d543b4d6c70a21fcbd",
             "d317e0e69acfa7810e3c37d3d1f966cd2d71364473dc00b92c055d79285ee3a2"),
            ("0.1.0.dev8", "0.1.0.dev9", "bf56c6b15a00d6a9bb0129f2c7e50f2f344d3e81",
             "3cb2490749deefb2d47d517be7568e19b3893a5d", "0f0039322755e917c408c4bdad2b99540770b5a568964fb69bb756f566f59070",
             "3a635dcd523bd897f90a27be3944d369d980661e146dfcc2b87a98ce37106470"),
            ("0.1.0.dev9", "0.1.0.dev10", "aba2ded78a9ba3c376aaed2b86fccfe3deb4095c",
             "c8cf3b1ff28f6910bd11ee7fd55ad8e76bd97c36", "0be5927318fdaee683d95e10897e34b6980816e58c3cadefb0a9e7e4287f3b01", "914cbcb399b285301d78d3077f740d56b79fa7307d6edcafca48751accc7e024"),
            ("0.1.0.dev10", "0.1.0.dev11", "69f63650d998fffb41bd68ab896465efe82b8cba",
             "c6009d65257b85e9f31089e81ee3a8cac1a27ef8", "31182bf4360bd2f05f8ee92e0b23eb0e96ad01706f60931f21bb8247ae117d85",
             "69e7583e652e8e030243f82a11364e90d25f50bd9b0f07b8e5cb3ca1b027711e"),
        )

        class TagFetch(Exception):
            pass

        def simulate(previous, pin, expected_ref, drift=None, channel=None):
            version, next_version, activation, source, wheel, sums = previous
            refs = []

            def fake(*args):
                if "fetch" in args:
                    ref = args[-1]
                    if ref.startswith("refs/tags/"):
                        raise TagFetch(ref)
                    refs.append(ref)
                if "show" in args:
                    past = refs == [activation]
                    ver = version if past else next_version
                    other = next((i for i in reviewed if i[0] == ver), None)
                    if other:
                        _, _, _, rev, digest, checksum = other
                    else:
                        rev, digest, checksum = "c"*40, "d"*64, "e"*64
                    file = f"otkrytie-{ver}-py3-none-any.whl"
                    files = {file: digest, f"otkrytie-{ver}.tar.gz": "a"*64, "SHA256SUMS": checksum}
                    record = dict(schema=1, approved=True, version=ver, tag="app-v" + ver.replace(".dev", "-dev."),
                                  source_revision=rev, audited_head="a"*40, workflow_run_id=1, workflow_attempt=1,
                                  artifact_id=1, artifact_sha256="a"*64, files=files)
                    if ver == "0.1.0.dev11":
                        record.update(schema=2, history=releases.HISTORICAL, compatibility={"schema":1,"boundaries":[]})
                    if drift == "source": record["source_revision"] = "a"*40
                    if drift == "wheel": files[file] = "a"*64
                    if drift == "sums": files["SHA256SUMS"] = "a"*64
                    return json.dumps(record)
                return ""

            error = ValueError if drift else TagFetch
            message = "Historical preview pin differs" if drift else "refs/tags/" + (
                pin or "app-v" + next_version.replace(".dev", "-dev.")
            )
            with tempfile.TemporaryDirectory() as t, patch.object(releases, "command", side_effect=fake):
                with self.assertRaisesRegex(error, message):
                    releases.select(Path(t), pin, channel=channel)
            self.assertEqual(refs, [expected_ref])

        for previous in reviewed:
            version, _, activation, *_ = previous
            tag = "app-v" + version.replace(".dev", "-dev.")
            with self.subTest(version=version):
                simulate(previous, None, "refs/heads/main")
                simulate(previous, tag, activation)
                simulate(previous, None, "a"*40, channel="a"*40)
                simulate(previous, tag, activation, channel="a"*40)
            for drift in ("source", "wheel", "sums"):
                with self.subTest(version=version, drift=drift):
                    simulate(previous, tag, activation, drift)

    def test_manual_install_no_receipt_requires_exact_published_provenance(self):
        cases = (
            ("0.1.0.dev3", "0.1.0.dev4", "0.1.0.dev5", "3a3221caf5ec2ee700d2ec531ac51c7524c98402",
             "b4d7ac6e4e488354a04f85352019873e7fa22de63b46c37e30a5901cbeb74728"),
            ("0.1.0.dev4", "0.1.0.dev5", "0.1.0.dev6", "2109a99826ea5eb22dd787e3509dc8c4b2a733b5",
             "573751fbd87bd297a58325c01ba05392da19c17ea3e9367a8280ac019b4e139a"),
            ("0.1.0.dev5", "0.1.0.dev6", "0.1.0.dev7", "c7981179d56f1eb3f5b3730c12c0384cb96ab254",
             "c6a9d5f7921cb2cfb77a5d0d909d578fc076e4e754da92cb2013a8ab16ae20e3"),
            ("0.1.0.dev6", "0.1.0.dev7", "0.1.0.dev8", "ab863d0ce4c2c0e5cbf36ef9173bed1a0a6ca2ac",
             "eab2f139f4144cb987cfcb2bac980ed3d223fba0166cc3d552479fc494c3e3c6"),
            ("0.1.0.dev7", "0.1.0.dev8", "0.1.0.dev9", "9d009bce31208b969a937208d8e5215c71687940",
             "6aed7bf2b249dff976a6de3ee9c43e904caa9e65709da9d543b4d6c70a21fcbd"),
            ("0.1.0.dev9", "0.1.0.dev10", "0.1.0.dev11", "c8cf3b1ff28f6910bd11ee7fd55ad8e76bd97c36",
             "0be5927318fdaee683d95e10897e34b6980816e58c3cadefb0a9e7e4287f3b01"),
        )
        upstream = {"frappe":"16"}
        with tempfile.TemporaryDirectory() as t, patch.object(cli, "STATE", Path(t)), \
                patch.object(cli, "backup_destination", return_value=Path(t)), patch.object(cli, "docker") as docker:
            for installed, next_release, skipped, source, wheel in cases:
                for revision, digest, target, expect in (
                    (source, wheel, next_release, None), ("a"*40, wheel, next_release, "provenance"),
                    (source, "b"*64, next_release, "provenance"), (source, wheel, skipped, "skipped"),
                ):
                    with self.subTest(installed=installed, revision=revision, digest=digest, target=target):
                        stack = MagicMock()
                        stack.retag_override.return_value = (b"old", b"new")
                        a = dict(version=target, tag="synthetic-next", source_revision="c"*40,
                                 files={f"otkrytie-{target}-py3-none-any.whl": "d"*64})
                        labels = {cli.PREFIX+"wheel-sha256": digest, "org.opencontainers.image.revision": revision}
                        live = dict(upstream, otkrytie=installed)
                        state = ({}, "old:tag", "old", labels, "sha256:"+"c"*64, "orig", live, "sites")
                        if (installed, target) in releases.DIRECT or target == "0.1.0.dev10":
                            # Even for adjacent dev7→8 the target is now immutable.
                            if target == next_release:
                                a["source_revision"], a["files"][f"otkrytie-{target}-py3-none-any.whl"] = releases.identity(target)
                            if expect:
                                expect = "exact published"
                        if expect:
                            with self.assertRaisesRegex(ValueError, expect):
                                cli.transact(stack, upstream, state, a, None, None, True)
                            stack.retag_override.assert_not_called()
                        else:
                            cli.transact(stack, upstream, state, a, None, None, True)
                            stack.retag_override.assert_called_once()
            docker.assert_not_called()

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
            (p/cli.ACTIVE).write_text(json.dumps(tx))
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
            return {"Config":{"Cmd":cmd,"Entrypoint":["/usr/local/bin/entrypoint.sh"]},"State":{"Status":"exited","ExitCode":code,"OOMKilled":oom,"Error":""}}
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

    def test_only_verified_empty_env_input_can_be_empty(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); source=root/"compose.yml"; source.write_text("services: {}")
            env=root/"empty.env"; env.touch()
            dest=root/"saved"; dest.mkdir()
            self.assertEqual(copy_inputs([source,env],env,dest),{dest/"compose-input-1"})
            self.assertEqual((dest/"compose-input-0").read_bytes(),source.read_bytes())
            self.assertEqual((dest/"compose-input-1").read_bytes(),b"")
            with self.assertRaisesRegex(ValueError,"non-environment"):
                copy_inputs([source,env],None,dest)
            source.write_bytes(b"")
            with self.assertRaisesRegex(ValueError,"non-environment"):
                copy_inputs([source,env],env,dest)

    def test_oneoff_versions_handles_only_official_banner_and_one_reply(self):
        obj='{"versions": {"otkrytie": "0.1.0.dev2"}}'
        banner="Linking fresh assets to volume..."
        self.assertEqual(cli.oneoff_versions(banner+"\n"+obj),cli.oneoff_versions(obj))
        for bad in ("",banner,banner+"\npart",obj+"\n"+obj,"Unknown entrypoint\n"+obj,'{"bad": 1}'):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                cli.oneoff_versions(bad)

    def test_noop_refuses_same_version_with_different_bits(self):
        h="a"*64; rev="b"*40; v="0.1.0.dev2"; upstream={"frappe":"16"}
        a={"files":{f"otkrytie-{v}-py3-none-any.whl":h},"source_revision":rev,"version":v}
        labels={cli.PREFIX+"wheel-sha256":h,"org.opencontainers.image.revision":rev}
        state=({}, "old", "id", labels, "base", "tag", dict(upstream,otkrytie=v), "sites")
        s=MagicMock()
        cli.transact(s,upstream,state,a,None,None,False)
        self.assertEqual(s.mock_calls,[])
        # Current app can preview future scratch storage without taking it
        # offline, starting a container, creating a backup or changing data.
        plan_state=({"db":{"Id":"existing-db"}},*state[1:])
        with patch.object(cli,"restore_storage",return_value=cli.RestoreStorage(0,False,"synthetic")) as probe, \
             patch.object(cli,"docker") as daemon:
            cli.transact(s,upstream,plan_state,a,None,None,True)
            probe.assert_called_once_with(daemon,"existing-db")
            daemon.assert_not_called()
        self.assertEqual(s.mock_calls,[])
        labels[cli.PREFIX+"wheel-sha256"]="c"*64
        with self.assertRaisesRegex(ValueError,"different"):
            cli.transact(s,upstream,state,a,None,None,False)

    def test_archive_and_isolated_restore_contract(self):
        # Exercise archive selection, zero-size rejection and isolation with
        # actual files. Docker/Bench are faked here; hosted CI runs the real DB.
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); source=root/"compose.yml"; source.write_text("services: {}")
            env=root/"empty.env"; env.touch()
            def trial(name,empty_sql=False,mismatch=False):
                dest=root/name; dest.mkdir(); (dest/"recovery.json").write_text("{}")
                (dest/"retained-images.tar").write_bytes(b"synthetic archived images")
                wanted={"frappe":"16","otkrytie":"0.1.0.dev1"}
                names=("fixture-database.sql.gz","fixture-files.tar","fixture-private-files.tar")
                seen=[]; calls=[]
                def d(*args, data=None):
                    calls.append(args)
                    if "mktemp" in args: return "/tmp/otkrytie-backup.ABCDef12"
                    if args[0]=="cp":
                        if args[1]=="live:/tmp/otkrytie-backup.ABCDef12/.":
                            for n in names: (args[2]/n).write_bytes(b"" if empty_sql and n==names[0] else b"synthetic")
                        elif str(args[1]).startswith("live:/"):
                            args[2].write_text(json.dumps({"db_host":"should-not-be-used","encryption_key":"synthetic-only"}))
                        return ""
                    if FINGERPRINT in args: return json.dumps(["changed" if mismatch and args[1]!="live" else "same",[1,2,3,4]])
                    if args[:2]==("network","create"): self.assertIn("--internal",args); return "private-net"
                    if args[0]=="run":
                        self.assertNotIn("-v",args); self.assertNotIn("-p",args); self.assertIn("--network",args)
                        return args[args.index("--network-alias")+1]+"-container"
                    if args[:2]==("exec","-i"):
                        self.assertEqual(args[2],"bench-container"); seen.append(json.loads(data)); return ""
                    if "otkrytie.checks.verify_site" in args: return json.dumps({"versions":wanted})
                    if args[-2:]==("id","-u"): return "1000"
                    if args[-2:]==("id","-g"): return "0"
                    return ""
                files, hashes=archive(d,"live","fixture.localhost",dest,"synthetic-image-sha",[source,env],env)
                self.assertIn("config/compose-input-1", hashes)
                with patch("app_update_backup.subprocess.run",return_value=MagicMock(returncode=0)) as process:
                    timings={}
                    rehearse(d,"live","old-image","db-image","redis-image","fixture.localhost",dest,files,wanted, timings=timings)
                    self.assertEqual([c.args[0][-1] for c in process.call_args_list if c.args[0][1]=="rm"],
                                     ["bench-container","redis-container","db-container"])
                self.assertEqual(seen,[{"encryption_key":"synthetic-only"}])
                self.assertIn(("network","rm","private-net"),calls)
                self.assertFalse(any("new-site" in call for call in calls))
                self.assertIn(("exec", "bench-container", "env/bin/python", "-c", SEED_RESTORE_SITE,
                               "restore-check.localhost"), calls)
                self.assertEqual(len(timings),8)
                self.assertTrue(all(elapsed >= 0 for elapsed in timings.values()))
            trial("ok")
            with self.assertRaisesRegex(ValueError,"empty required backup"):
                trial("bad-dump",empty_sql=True)
            with self.assertRaisesRegex(ValueError,"Restored site has different"):
                trial("bad-restore",mismatch=True)

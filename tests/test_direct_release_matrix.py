"""Cumulative migration compatibility, immutable history and representative acceptance."""
import copy
import hashlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import app_release_guard as guard
import app_update_release as policy
import app_update as cli
import release_route_matrix as matrix
from test_locale_updater import sample

def v(i):
    return f"0.1.0.dev{i}"

V10,V11,V12=map(v,(10,11,12))
ACT10 = "69f63650d998fffb41bd68ab896465efe82b8cba"

def future(n=11,boundaries=()):
    h=copy.deepcopy(policy.HISTORICAL)
    if n==12:
        h[V11]=dict(tag="app-v0.1.0-dev.11", activation="7"*40, source="8"*40,wheel="9"*64,sums="a"*64)
    return dict(schema=2, approved=True, version=v(n), tag=f"app-v0.1.0-dev.{n}", source_revision="e"*40,
                audited_head="f"*40, workflow_run_id=101, workflow_attempt=1, artifact_id=202,
                artifact_sha256="2"*64, files={"SHA256SUMS":"3"*64, f"otkrytie-{v(n)}.tar.gz":"4"*64,
                f"otkrytie-{v(n)}-py3-none-any.whl":"5"*64},history=h,
                compatibility=dict(schema=1,boundaries=list(boundaries)))

def boundary(release=V11, floor=v(1), irreversible=True):
    return dict(release=release, minimum_source=floor, irreversible=irreversible, reason="Critical synthetic transformation")

class Cumulative(unittest.TestCase):
    def test_compatible_known_inputs_and_future_follow_same_rule(self):
        a=future()
        for n in (10,11):
            target=v(n)
            dst=policy.identity(V10) if n==10 else ("e"*40,"5"*64)
            for i in range(1,n):
                old=v(i); src=policy.identity(old)
                self.assertEqual(policy.relation(old,target,installed=src,target=dst,approved=a),1)
                for changed in range(4):
                    forged=list((*src,*dst)); forged[changed]="0"*len(forged[changed])
                    with self.subTest(old=old,new=target,changed=changed), self.assertRaisesRegex(ValueError,"exact published"):
                        policy.relation(old,target,installed=tuple(forged[:2]),target=tuple(forged[2:]),approved=a)
                with self.assertRaises(ValueError):
                    policy.relation(target,old,installed=dst,target=src,approved=a)
        for old,new in ((V10,V11),(v(1),V11),(V11,V12),("0.1.1.dev1",V11)):
            with self.assertRaises(ValueError):
                policy.relation(old,new,installed=policy.identity(V10),target=("e"*40,"5"*64))
        a=future(12)
        self.assertEqual(policy.relation(V11,V12,installed=("8"*40,"9"*64),target=("e"*40,"5"*64),approved=a),1)

    def test_irreversibility_is_not_a_forward_bridge(self):
        a=future(12,[boundary()])
        dst=("e"*40,"5"*64)
        self.assertEqual(policy.relation(v(1),V12,installed=policy.identity(v(1)),target=dst,approved=a),1)
        self.assertEqual(policy.irreversible_boundaries(v(1),a),[boundary()])
        self.assertEqual(policy.irreversible_boundaries(V11,a),[])
        a["compatibility"]["boundaries"][0]=boundary(floor=v(7))
        for n in (1,6):
            with self.assertRaisesRegex(ValueError,"minimum supported source 0.1.0.dev7"):
                policy.relation(v(n),V12,installed=policy.identity(v(n)),target=dst,approved=a)
        self.assertEqual(policy.relation(v(7),V12,installed=policy.identity(v(7)),target=dst,approved=a),1)
        with self.assertRaises(ValueError):
            policy.relation(V12,V11,installed=dst,target=("8"*40,"9"*64),approved=a)

    def test_plan_warns_for_critical_crossing_and_refuses_incompatible_before_writes(self):
        upstream={"frappe":"16"}
        a=future(12,[boundary()])
        stack=MagicMock(); stack.retag_override.return_value=(b"old",b"new")
        old=v(1); rev,wheel=policy.identity(old)
        labels={"org.opencontainers.image.revision":rev,cli.PREFIX+"wheel-sha256":wheel}
        live=dict(upstream,otkrytie=old)
        state=({}, "old:tag","old",labels,"sha256:"+"c"*64,"orig",live,"site")
        with tempfile.TemporaryDirectory() as d, patch.object(cli,"STATE",Path(d)), patch.object(cli,"backup_destination",return_value=Path(d)):
            with redirect_stdout(io.StringIO()) as text:
                cli.transact(stack,upstream,state,a,None,None,True)
            self.assertIn("Critical migration 0.1.0.dev11",text.getvalue())
            self.assertIn("restoring the pre-upgrade backup",text.getvalue())
            stack.reset_mock()
            a["compatibility"]["boundaries"][0]=boundary(floor=v(7))
            with self.assertRaisesRegex(ValueError,"minimum supported source"):
                cli.transact(stack,upstream,state,a,None,None,True)
            stack.retag_override.assert_not_called()

    def test_schema_history_and_boundaries_fail_closed(self):
        a=future()
        self.assertEqual(a["history"],matrix.history(V11,ACT10))
        self.assertIs(guard.approval(a),a)
        for bad in (dict(schema=1),dict(history={}),dict(history={**a["history"],v(2):None}),
                    dict(compatibility={"schema":1,"boundaries":[boundary(floor=V11)]})):
            with self.assertRaises(ValueError):
                guard.approval(dict(a,**bad))
        with patch.object(matrix,"history",return_value=a["history"]),patch.object(matrix,"policy",return_value=a["compatibility"]),patch.object(matrix,"check_contract",return_value=v(1)):
            matrix.check_manifest(a)
            fake=copy.deepcopy(a)
            fake["history"][v(1)]["source"]="0"*40
            with self.assertRaisesRegex(ValueError,"history differs"):
                matrix.check_manifest(fake)
            with self.assertRaises(ValueError):
                policy.relation(v(1),V11,installed=("0"*40,policy.identity(v(1))[1]),target=("e"*40,"5"*64),approved=fake)

    def test_gate_tied_to_exact_successful_representative_test(self):
        a=future()
        run=dict(id=101,run_attempt=1,head_sha=a["audited_head"],event="pull_request",path=guard.WORKFLOW,
                 status="completed",conclusion="success",repository={"full_name":guard.REPO},head_repository={"full_name":guard.REPO})
        artifact=dict(id=202,name=guard.ARTIFACT,expired=False,size_in_bytes=150,digest="sha256:"+a["artifact_sha256"],
                      workflow_run=dict(id=101,head_sha=a["audited_head"]))
        steps=[dict(name=s,status="completed",conclusion="success") for s in guard.REQUIRED_STEPS|{guard.UPGRADE_STEP}]
        good=dict(name=guard.COMPATIBILITY_STEP,status="completed",conclusion="success")
        def check(extra):
            guard.check_actions(a,run,{"jobs":[dict(name="clean-site",conclusion="success",steps=steps+extra,
                run_id=101,run_attempt=1,head_sha=a["audited_head"],status="completed")]},artifact)
        check([good])
        for bad in ([],[good,good],[dict(good,conclusion="skipped")],[dict(good,status="queued")]):
            with self.assertRaisesRegex(ValueError,"representative native restore"):
                check(bad)

    def test_no_rewrite_of_boundary_or_native_patches(self):
        prior=future(11,[boundary()])
        inputs={V11:{"activation":"prior", "source_revision":"old"}}
        original="[pre_model_sync]\notkrytie.patches.first\n[post_model_sync]\n"
        def fake_git(*args):
            if args[:2]==("show","prior:"+matrix.MANIFEST): return __import__("json").dumps(prior)
            if args[:2]==("show","old:otkrytie/patches.txt"): return original
            if args[:2]==("show","HEAD:otkrytie/patches.txt"): return patches
            if args[0]=="ls-tree": return "100644 blob "+"a"*40
            if args[0]=="diff": return code
            return "same stack"
        new=copy.deepcopy(prior["compatibility"]); patches=original+"otkrytie.patches.second\n"; code=""
        with patch.object(matrix,"releases",return_value={**{v(1):{}},**inputs}),patch.object(matrix,"policy",side_effect=lambda _:new),patch.object(matrix,"git",side_effect=fake_git):
            self.assertEqual(matrix.check_contract(V12),v(1))
            new["boundaries"]=[]
            with self.assertRaisesRegex(ValueError,"rewrite"):
                matrix.check_contract(V12)
            new=copy.deepcopy(prior["compatibility"]);patches="[pre_model_sync]\n[post_model_sync]\n"
            with self.assertRaisesRegex(ValueError,"removed"):
                matrix.check_contract(V12)
            patches=original+"execute:frappe.db.sql('x')\n"
            with self.assertRaisesRegex(ValueError,"unique otkrytie"):
                matrix.check_contract(V12)
            patches=original;code="otkrytie/patches/first.py"
            with self.assertRaisesRegex(ValueError,"patch code"):
                matrix.check_contract(V12)

    def test_only_oldest_and_latest_or_latest_for_exact_locale_profile(self):
        prior=sample(V10,po="old")
        from hashlib import sha256
        inputs={v(1):{},V10:dict(activation="prior",wheel_sha256=sha256(prior).hexdigest())}
        new=future()
        prior_approval=__import__("json").loads(matrix.git("show",ACT10+":"+matrix.MANIFEST))
        with tempfile.TemporaryDirectory() as t,patch.object(matrix,"check_contract",return_value=v(1)),patch.object(matrix,"releases",return_value=inputs),patch.object(matrix,"policy",return_value=new["compatibility"]),patch.object(matrix,"git",return_value=__import__("json").dumps(prior_approval)):
            p=Path(t)/"prior.whl";w=Path(t)/f"otkrytie-{V11}-py3-none-any.whl";p.write_bytes(prior)
            w.write_bytes(sample(V11,po="new"))
            self.assertEqual(matrix.representative_sources(V11,w,p),[V10])
            w.write_bytes(sample(V11,role="schema changed"))
            self.assertEqual(matrix.representative_sources(V11,w,p),[v(1),V10])
            p.write_bytes(b"not exact predecessor")
            with self.assertRaisesRegex(ValueError,"profile input differs"):
                matrix.representative_sources(V11,w,p)

    def test_receipts_only_for_representative_pairs_exact_target(self):
        source=policy.identity(V10)[0]
        inputs=matrix.releases(V10,ACT10)
        selected=[v(1),v(9)]
        with tempfile.TemporaryDirectory() as t, patch.object(matrix,"releases",return_value=inputs),patch.object(matrix,"representative_sources",return_value=selected):
            p=Path(t); w=p/"wheel";w.write_bytes(b"candidate")
            wheel=hashlib.sha256(w.read_bytes()).hexdigest()
            rows=[f"{old} {inputs[old]['source_revision']} {inputs[old]['wheel_sha256']} {V10} {source} {wheel}" for old in selected]
            proof=p/"receipts"
            def check(lines):
                proof.write_text("\n".join(lines)+"\n");matrix.verify_results(V10,proof,w,p/"prior",head=source)
            check(rows)
            for wrong in (rows[:-1],rows+[rows[0]],rows[:-1]+[rows[-1].replace(source,"0"*40)], [r.replace(wheel,"0"*64) for r in rows]):
                with self.assertRaises(ValueError):
                    check(wrong)

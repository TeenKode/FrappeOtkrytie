"""Exact all-source release gate, including tamper, incomplete coverage and downgrade cases."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import app_release_guard as guard
import app_update_release as policy
import release_route_matrix as matrix

V10 = "0.1.0.dev10"
V11 = "0.1.0.dev11"
ACT10 = "69f63650d998fffb41bd68ab896465efe82b8cba"


def future():
    return dict(schema=2, approved=True, version=V11, tag="app-v0.1.0-dev.11", source_revision="e"*40,
                audited_head="f"*40, workflow_run_id=101, workflow_attempt=1, artifact_id=202,
                artifact_sha256="2"*64, files={"SHA256SUMS":"3"*64, f"otkrytie-{V11}.tar.gz":"4"*64,
                f"otkrytie-{V11}-py3-none-any.whl":"5"*64}, direct_from={
                    f"0.1.0.dev{i}": list(policy.identity(f"0.1.0.dev{i}")) for i in range(1,11)})


class DirectMatrix(unittest.TestCase):
    def test_dev10_and_future_individually_bind_both_identities(self):
        a = future()
        for target in (V10, V11):
            count = matrix.number(target)
            dst = policy.identity(V10) if target == V10 else ("e"*40, "5"*64)
            for i in range(1, count):
                old = f"0.1.0.dev{i}"
                src = policy.identity(old)
                self.assertEqual(policy.relation(old,target,installed=src,target=dst,approved=a),1)
                for changed in range(4):
                    forged=list((*src,*dst))
                    forged[changed] = "0"*len(forged[changed])
                    with self.subTest(old=old,new=target,changed=changed), self.assertRaisesRegex(ValueError,"exact published"):
                        policy.relation(old,target,installed=tuple(forged[:2]),target=tuple(forged[2:]),approved=a)
                with self.assertRaises(ValueError):
                    policy.relation(target,old,installed=dst,target=src,approved=a)
        for old, new in ((V10, V11), ("0.1.0.dev1", V11), (V11, "0.1.0.dev12"),
                         ("0.1.1.dev1", V11), ("0.1.0.dev1", "0.2.0.dev10")):
            with self.subTest(old=old,new=new), self.assertRaises(ValueError):
                policy.relation(old,new,installed=policy.identity(V10),target=("e"*40,"5"*64))
        with self.assertRaises(ValueError):  # wrong candidate manifest, adjacent or otherwise
            policy.relation(V10,"0.1.0.dev12",installed=policy.identity(V10),target=("e"*40,"5"*64),approved=a)

    def test_schema_and_complete_immutable_ledger(self):
        a=future()
        self.assertIs(guard.approval(a),a)
        self.assertEqual(a["direct_from"], matrix.ledger(V11, ACT10))
        with patch.object(matrix,"ledger",return_value=a["direct_from"]):
            matrix.check_manifest(a)
        for update in (dict(schema=1),dict(direct_from={}),dict(direct_from={**a["direct_from"],"0.1.0.dev2":None}),
                       dict(direct_from={**a["direct_from"],"0.1.0.dev2":["x"*40,"1"*64]})):
            with self.subTest(update=list(update)), self.assertRaises(ValueError):
                guard.approval(dict(a,**update))
        fake = copy.deepcopy(a)
        fake["direct_from"]["0.1.0.dev1"][0] = "0"*40
        with patch.object(matrix,"ledger",return_value=a["direct_from"]), self.assertRaisesRegex(ValueError,"differs"):
            matrix.check_manifest(fake)

    def test_only_native_matrix_on_exact_tested_run_can_activate(self):
        a=future()
        run=dict(id=101,run_attempt=1,head_sha=a["audited_head"],event="pull_request",path=guard.WORKFLOW,
                 status="completed",conclusion="success",repository={"full_name":guard.REPO},head_repository={"full_name":guard.REPO})
        artifact=dict(id=202,name=guard.ARTIFACT,expired=False,size_in_bytes=150,digest="sha256:"+a["artifact_sha256"],
                      workflow_run=dict(id=101,head_sha=a["audited_head"]))
        steps=[dict(name=s,status="completed",conclusion="success") for s in guard.REQUIRED_STEPS | {guard.UPGRADE_STEP}]
        good=dict(name=guard.MATRIX_STEP,status="completed",conclusion="success")
        def check(extra):
            guard.check_actions(a,run,{"jobs":[dict(name="clean-site",conclusion="success",steps=steps+extra)]},artifact)
        check([good])
        for bad in ([],[good,good],[dict(good,conclusion="skipped")],[dict(good,status="queued")]):
            with self.assertRaisesRegex(ValueError,"Every published predecessor"):
                check(bad)

    def test_missing_duplicate_mixed_target_or_mismatched_wheel_receipts_block_publication(self):
        inputs=matrix.ledger(V10,ACT10)
        source, wheel=policy.identity(V10)
        rows=[f"{old} {s} {w} {V10} {source} {wheel}" for old,(s,w) in inputs.items()]
        with tempfile.TemporaryDirectory() as t, patch.object(matrix,"ledger",return_value=inputs):
            path=Path(t)/"receipts"
            def check(lines):
                path.write_text("\n".join(lines)+"\n")
                matrix.verify_results(V10,path,wheel,head=source)
            check(rows)
            for wrong in (rows[:-1],rows+[rows[0]],rows[:-1]+[rows[-1].replace(source,"0"*40)],
                          [r.replace(wheel,"0"*64) for r in rows],rows[:-1]+[rows[-1].replace(V10,V11)]):
                with self.assertRaises(ValueError):
                    check(wrong)

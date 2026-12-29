"""Evidence-backed activation routing. Git fixtures are real, local and disposable."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import activation_ci as ci
from app_release_guard import ARTIFACT, WORKFLOW


def record(n, source="a"*40, audited="b"*40):
    v = f"0.1.0.dev{n}"
    return dict(schema=1, approved=True, version=v, tag=f"app-v0.1.0-dev.{n}",
                source_revision=source, audited_head=audited,
                workflow_run_id=4123, workflow_attempt=2, artifact_id=51, artifact_sha256="a"*64,
                files={name: "b"*64 for name in ("SHA256SUMS", f"otkrytie-{v}-py3-none-any.whl", f"otkrytie-{v}.tar.gz")})


class GitRoute(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        old = Path.cwd()
        os.chdir(self.tmp.name)
        self.addCleanup(os.chdir, old)
        self.git("init", "-q")
        self.git("config", "user.name", "Local Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.put(ci.MANIFEST, json.dumps(record(6)))
        self.put("otkrytie/__init__.py", "__version__='0.1.0.dev6'")
        self.first = self.snap()
        self.put("otkrytie/__init__.py", "__version__='0.1.0.dev7'")
        self.audited = self.snap()
        self.source = self.git("commit-tree", "HEAD^{tree}", "-p", self.first, "-p", self.audited, "-m", "merged PR")
        self.git("checkout", "--quiet", "--detach", self.source)
        self.put("docs/CI_PERFORMANCE.md","Reviewed CI change")
        self.base = self.snap()
        self.rec = record(7,self.source,self.audited)
        self.head = self.activation(self.rec)
        self.pr = {"draft": False,
                   "base": dict(sha=self.base, ref="main", repo=dict(full_name=ci.REPO)),
                   "head": dict(sha=self.head, repo=dict(full_name=ci.REPO))}

    def git(self,*argv):
        return subprocess.check_output(["git",*argv],text=True,stderr=subprocess.PIPE).strip()

    def put(self,path,content):
        p=Path(path); p.parent.mkdir(exist_ok=True,parents=True); p.write_text(content)

    def snap(self):
        self.git("add","--all"); self.git("commit","--quiet","-m","fixture")
        return self.git("rev-parse","HEAD")

    def activation(self,rec):
        self.put(ci.MANIFEST,json.dumps(rec));return self.snap()

    def test_required_check_and_real_tree_classification(self):
        self.assertEqual(ci.route({"pull_request":self.pr},"pull_request"), "activation")
        self.assertEqual(ci.route({}, "workflow_dispatch"), "full")
        self.assertEqual(ci.verify_git(self.base,self.head),self.rec)
        for k in ("draft","repo","base","checkout"):
            with self.subTest(k=k), self.assertRaises(ValueError):
                p=copy.deepcopy(self.pr)
                if k=="draft": p["draft"]=True
                if k=="repo": p["head"]["repo"]["full_name"]="other/fork"
                if k=="base": p["base"]["ref"]="not-main"
                if k=="checkout": p["head"]["sha"]=self.base
                ci.route({"pull_request":p},"pull_request")
        self.put("other file\nwith spaces","ordinary update")
        p=copy.deepcopy(self.pr);p["head"]["sha"]=self.snap()
        self.assertEqual(ci.route({"pull_request":p},"pull_request"),"full")
        with self.assertRaises(ValueError):
            ci.verify_git(self.base,p["head"]["sha"])

    def test_quick_route_is_not_release_evidence(self):
        for path, draft, expected in (
            ("docs/guide.md", False, "quick"), ("docs/guide.tsv", False, "full"),
            ("README.md", False, "full"), ("scripts/cli.py", True, "quick"),
            ("scripts/cli.py", False, "full"), ("tests/test_cli.py", False, "full"),
        ):
            with self.subTest(path=path,draft=draft):
                self.git("checkout","--quiet","--detach",self.base)
                self.put(path,"example")
                p=copy.deepcopy(self.pr)
                p["draft"]=draft
                p["head"]["sha"]=self.snap()
                self.assertEqual(ci.route({"pull_request":p},"pull_request"),expected)
                self.put("otkrytie/change.py","changed")
                p["draft"]=False
                p["head"]["sha"]=self.snap()
                self.assertEqual(ci.route({"pull_request":p},"pull_request"),"full")

    def test_git_ancestry_tree_regular_file_and_strict_version(self):
        wrong_tree=self.git("commit-tree",self.first+"^{tree}","-p",self.audited,"-m","wrong tree")
        for name,rec in (("not ancestor",dict(self.rec,source_revision=wrong_tree)),
                         ("different tested tree",dict(self.rec,audited_head=self.first)),
                         ("same tree without tested parent",dict(self.rec,source_revision=self.audited)),
                         ("unapproved",dict(self.rec,approved=False)),("version",record(9,self.source,self.audited))):
            self.git("checkout","--quiet","--detach",self.base)
            with self.subTest(name=name),self.assertRaises(ValueError):
                ci.verify_git(self.base,self.activation(rec))
        self.git("checkout","--quiet","--detach",self.base)
        self.put("deploy/stack.lock.json","changed runtime")
        drift=self.snap()
        with self.assertRaisesRegex(ValueError,"unchanged runtime ancestor"):
            ci.verify_git(drift,self.activation(self.rec))
        self.git("checkout","--quiet","--detach",self.base)
        path=Path(ci.MANIFEST);path.unlink();path.symlink_to("elsewhere")
        with self.assertRaisesRegex(ValueError,"regular manifest"):
            ci.verify_git(self.base,self.snap())
        with self.assertRaises(ValueError):
            ci.strict('{"files":{"a":1,"a":2}}')


class PriorRun(unittest.TestCase):
    def test_actual_merged_pr_identity(self):
        a=record(7)
        pr=dict(state="closed",merged_at="2026-12-23T00:00:00Z",draft=False,
                merge_commit_sha=a["source_revision"],base=dict(ref="main",repo=dict(full_name=ci.REPO)),
                head=dict(sha=a["audited_head"],repo=dict(full_name=ci.REPO)))
        ci.verified_pr(a,[[pr]])
        for group in ([],[pr,pr],[dict(pr,draft=True)],[dict(pr,state="open")],[dict(pr,merged_at=None)],
                      [dict(pr,merge_commit_sha="e"*40)],[dict(pr,base=dict(pr["base"],ref="other"))],
                      [dict(pr,head=dict(pr["head"],repo=dict(full_name="other/repo")))],
                      [dict(pr,head=dict(pr["head"],sha="d"*40))]):
            with self.subTest(group=group),self.assertRaises(ValueError):
                ci.verified_pr(a,[group])

    def test_full_ci_attestation_identity_matrix(self):
        a=record(7)
        run=dict(id=4123,run_attempt=2,head_sha=a["audited_head"],event="pull_request",path=WORKFLOW,
                 status="completed",conclusion="success",repository=dict(full_name=ci.REPO),head_repository=dict(full_name=ci.REPO))
        steps=[dict(name=n,status="completed",conclusion="success") for n in sorted(ci.FULL_STEPS)]
        job=dict(name="clean-site",run_id=4123,run_attempt=2,head_sha=a["audited_head"],status="completed",conclusion="success",steps=steps)
        artifact=dict(id=51,name=ARTIFACT,expired=False,size_in_bytes=100,digest="sha256:"+a["artifact_sha256"],
                      workflow_run=dict(id=4123,head_sha=a["audited_head"]))
        ci.full_actions(a,run,{"jobs":[job]},artifact)
        for field,value in (("run_attempt",1),("head_sha","a"*40),("id",4124),("status","queued"),("event","workflow_dispatch"),("path","other")):
            with self.subTest(field=field),self.assertRaises(ValueError):
                ci.full_actions(a,dict(run,**{field:value}),{"jobs":[job]},artifact)
        for field,value in (("run_id",4124),("run_attempt",1),("head_sha","c"*40),("status","queued"),("conclusion","skipped")):
            with self.subTest(job_field=field),self.assertRaises(ValueError):
                ci.full_actions(a,run,{"jobs":[dict(job,**{field:value})]},artifact)
        for opts in (dict(id=52),dict(name="other"),dict(expired=True),dict(digest="sha256:"+"0"*64),
                     dict(workflow_run=dict(id=1,head_sha=a["audited_head"]))):
            with self.subTest(artifact=opts),self.assertRaises(ValueError):
                ci.full_actions(a,run,{"jobs":[job]},dict(artifact,**opts))
        self.assertEqual(len(steps),10)
        for i,step in enumerate(steps):
            for repl in ([],[dict(step,conclusion="skipped")],[dict(step,status="queued")],[step,step]):
                with self.subTest(step=step["name"],replacement=repl),self.assertRaises(ValueError):
                    ci.full_actions(a,run,{"jobs":[dict(job,steps=steps[:i]+repl+steps[i+1:])]},artifact)

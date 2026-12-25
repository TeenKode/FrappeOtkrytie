"""Exact CI-only metadata transport; credentials and public downloads stay separate."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"scripts"))
import ci_release_metadata as ci

SHIM = ROOT/"tests/ci_release_transport/curl"
TAG = "app-v0.1.0-dev.10"
ACTIVATION = "69f63650d998fffb41bd68ab896465efe82b8cba"


def actual_record():
    return json.loads(subprocess.check_output(
        ["git", "-C", ROOT, "show", ACTIVATION + ":" + ci.MANIFEST]))


def metadata(record):
    tag = record["tag"]
    return dict(tag_name=tag,draft=False,prerelease=True,assets=[
        dict(name=name,digest="sha256:"+sha,state="uploaded",
             browser_download_url=f"https://github.com/{ci.REPO}/releases/download/{tag}/{name}")
        for name,sha in record["files"].items()])


def no_credentials():
    return {k:v for k,v in os.environ.items() if k not in ("GH_TOKEN","GITHUB_TOKEN")}


class CIReleaseMetadata(unittest.TestCase):
    def test_only_oldest_possible_and_fixed_cli_canary_are_prefetched(self):
        # Treat the policy as a future release's input, not today's version:
        # this test remains valid when a later critical boundary is declared.
        rows={f"0.1.0.dev{i}":dict(tag=f"app-v0.1.0-dev.{i}",activation=f"{i:040x}")
              for i in range(1,11)}
        with patch.object(ci,"releases",return_value=rows), patch.object(ci,"check_contract") as floor:
            floor.return_value="0.1.0.dev1"
            self.assertEqual(ci.fixtures("0.1.0.dev11"), {
                "app-v0.1.0-dev.1": rows["0.1.0.dev1"]["activation"], TAG: ACTIVATION,
            })
            floor.return_value="0.1.0.dev8"
            self.assertEqual(ci.fixtures("0.1.0.dev11"), {
                "app-v0.1.0-dev.8": rows["0.1.0.dev8"]["activation"], TAG: ACTIVATION,
            })
            floor.return_value="0.1.0.dev10"
            self.assertEqual(ci.fixtures("0.1.0.dev11"), {TAG: ACTIVATION})

    def test_bearer_header_only_on_canonical_https_get_without_redirects(self):
        token = "ghs_synthetic_credential"
        with patch.dict(os.environ,{"GH_TOKEN":token,"GITHUB_TOKEN":"other-secret"}), \
                patch.object(ci.subprocess,"check_output",return_value=b'{}\n200') as curl:
            self.assertEqual(ci.fetch(TAG,token),b"{}")
            args, kwargs = curl.call_args
            cmd=args[0]
            self.assertEqual(cmd[0:3],["/usr/bin/curl","-q","-fsS"])
            self.assertEqual(cmd[-2:],["--",ci.API+TAG])
            self.assertIn("=https",cmd)
            self.assertNotIn("--location",cmd)
            self.assertNotIn("-L",cmd)
            self.assertNotIn(token," ".join(cmd))
            self.assertEqual(kwargs["input"],f"Authorization: Bearer {token}\n".encode())
            self.assertNotIn("GH_TOKEN",kwargs["env"])
            self.assertNotIn("GITHUB_TOKEN",kwargs["env"])
            curl.return_value=b'{}\n302'
            with self.assertRaisesRegex(ValueError,"Unexpected CI release metadata response"):
                ci.fetch(TAG,token)
            curl.reset_mock()
            for forged in ("https://evil.invalid/", TAG+"?redirect=1", TAG+"/assets", "../"+TAG):
                with self.assertRaisesRegex(ValueError,"fixture release tag"):
                    ci.fetch(forged,token)
            with self.assertRaisesRegex(ValueError,"invalid read-only"):
                ci.fetch(TAG,"secret\r\nX: header")
            curl.assert_not_called()

    def test_private_cache_preserves_exact_bytes_and_refuses_bad_metadata(self):
        a=actual_record(); r=metadata(a); raw=(json.dumps(r,indent=2)+"\n").encode()
        with tempfile.TemporaryDirectory() as td, patch.object(ci,"fixtures",return_value={TAG:ACTIVATION}), \
                patch.object(ci,"git",return_value=json.dumps(a)), patch.object(ci,"fetch",return_value=raw):
            dest=Path(td)/"metadata"; ci.prepare("0.1.0.dev10",dest,"synthetic")
            saved=dest/(TAG+".json")
            self.assertEqual(saved.read_bytes(),raw)
            self.assertEqual(dest.stat().st_mode & 0o077,0)
            self.assertEqual(saved.stat().st_mode & 0o777,0o600)
            with self.assertRaises(FileExistsError):
                ci.prepare("0.1.0.dev10",dest,"synthetic")
        mutations=(dict(r,draft=True),dict(r,prerelease=False),dict(r,tag_name="wrong"),
                   dict(r,assets=r["assets"][:-1]),dict(r,assets=[dict(r["assets"][0],digest="sha256:"+"a"*64),*r["assets"][1:]]),
                   dict(r,assets=[dict(r["assets"][0],browser_download_url="https://evil.invalid/"),*r["assets"][1:]]))
        for altered in mutations:
            with self.subTest(metadata=altered), self.assertRaises(ValueError):
                ci.validate(TAG,json.dumps(altered).encode(),a)

    def test_exact_native_curl_metadata_call_and_fail_closed(self):
        with tempfile.TemporaryDirectory() as td:
            dest=Path(td); raw=(json.dumps(metadata(actual_record()),indent=1)+"\n").encode()
            path=dest/(TAG+".json"); path.write_bytes(raw)
            prefix=runpy.run_path(str(SHIM))["PREFIX"]
            argv=[str(SHIM),*prefix,ci.API+TAG]
            env=dict(no_credentials(),OTKRYTIE_CI_RELEASE_METADATA=td)
            result=subprocess.run(argv,env=env,check=True,capture_output=True)
            self.assertEqual(result.stdout,raw)
            forbidden=subprocess.run(argv,env=dict(env,GH_TOKEN="synthetic"),capture_output=True)
            self.assertEqual(forbidden.returncode,22)
            self.assertNotIn(b"synthetic",forbidden.stderr)
            path.unlink()
            missing=subprocess.run(argv,env=env,capture_output=True)
            self.assertEqual(missing.returncode,22)
            self.assertEqual(missing.stdout,b"")
            target=dest/"other"; target.write_bytes(raw); path.symlink_to(target)
            symlink=subprocess.run(argv,env=env,capture_output=True)
            self.assertEqual(symlink.returncode,22); self.assertEqual(symlink.stdout,b"")

    def test_nonmetadata_requests_delegate_real_curl_with_original_arguments(self):
        shim=runpy.run_path(str(SHIM))
        asset=f"https://github.com/{ci.REPO}/releases/download/{TAG}/SHA256SUMS"
        cases=([*shim["PREFIX"],"-o","/unused",asset],
               [*shim["PREFIX"],"https://example.test/releases/tags/"+TAG],
               [*shim["PREFIX"],"--request","POST",ci.API+TAG])
        with patch.dict(os.environ,no_credentials(),clear=True), patch("os.execv") as execute:
            for args in cases:
                shim["main"](args)
                execute.assert_called_with("/usr/bin/curl",["curl",*args])

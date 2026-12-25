"""Offline release evidence: check four real wheels in separate Python 3.14 app environments."""
import argparse
import base64
import csv
import io
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile, ZipInfo
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
import app_update_locale as locale
from app_update_release import identity


def output(*cmd, cwd=None):
    return subprocess.check_output(cmd, text=True, cwd=cwd).strip()


def future_sample(real, destination, change=None):
    """Not a release/publish action: repackage real public dev8 locally as synthetic dev9."""
    with ZipFile(real) as z:
        data = {n.replace("0.1.0.dev8.dist-info/","0.1.0.dev9.dist-info/"): z.read(n) for n in z.namelist()
                if not n.endswith("/RECORD")}
    prefix="otkrytie-0.1.0.dev9.dist-info/"
    for n in ("otkrytie/__init__.py",prefix+"METADATA"):
        data[n]=data[n].replace(b"0.1.0.dev8",b"0.1.0.dev9",1)
    data["otkrytie/locale/ru.po"] += b"\n# Synthetic future locale fixture\n"
    if change=="hook": data["otkrytie/hooks.py"] += b"\n# new code\n"
    if change=="schema": data["otkrytie/doctype/new.json"]=b"{}"
    record=io.StringIO(); rows=csv.writer(record)
    for n,b in data.items():
        rows.writerow([n,"sha256="+base64.urlsafe_b64encode(hashlib.sha256(b).digest()).rstrip(b"=").decode(),str(len(b))])
    n=prefix+"RECORD";rows.writerow([n,"",""]);data[n]=record.getvalue().encode()
    with ZipFile(destination,"w") as z:
        for n,b in data.items():
            i=ZipInfo(n); i.external_attr=0o100644<<16;z.writestr(i,b)
    return "a"*40,hashlib.sha256(destination.read_bytes()).hexdigest()


def run(directory, python):
    results = []
    with tempfile.TemporaryDirectory() as td:
        for v in locale.SOURCE_TREES:
            t=time.monotonic()
            wheel = directory / f"otkrytie-{v}-py3-none-any.whl"
            blob=wheel.read_bytes()
            assert hashlib.sha256(blob).hexdigest() == identity(v)[1]
            profile=locale.normalized(blob,v); assert profile == locale.PROOFS[identity(v)[1]]
            root=Path(td)/v; root.mkdir()
            subprocess.run([python,"-m","venv","--without-pip",root/"env"],check=True)
            py=root/"env/bin/python"; assert output(py,"-c","import sys;print(sys.version_info[:2])") == "(3, 14)"
            pkg=root/"apps/otkrytie"
            subprocess.run(["uv","--no-cache","pip","install","--no-index","--offline","--no-deps","--python",py,
                            "--target",pkg,wheel],check=True,capture_output=True)
            pure=Path(output(py,"-c","import sysconfig;print(sysconfig.get_path('purelib'))"))
            (pure/"otkrytie-local.pth").write_text(str(pkg)+"\n")
            # Exercise a normal cache-producing import before the actual -IB check.
            output(py,"-c","import otkrytie,otkrytie.hooks",cwd=root)
            tree=output(py,"-IB","-c",locale.SOURCE_CHECK,cwd=root); assert tree == locale.SOURCE_TREES[v]
            (pkg/"otkrytie/hooks.py").write_text("# drift\n")
            assert output(py,"-IB","-c",locale.SOURCE_CHECK,cwd=root) != tree
            results.append(dict(version=v,wheel_sha256=identity(v)[1],normalized=profile,
                                actual_installed_tree=tree,drift_rejected=True,elapsed_s=round(time.monotonic()-t,3)))
    for old in sorted(set(locale.SOURCE_TREES)-{"0.1.0.dev8"}):
        target="0.1.0.dev8"
        assert locale.locale_route(old,target,identity(old),identity(target),directory,upstream=locale.AUDITED_CORE)
    # The fictional dev9 samples below retain their original pre-publication
    # counterfactual. The actual live dev9 source and wheel are never changed.
    unpublished = {v: pin for v, pin in locale.HISTORICAL.items() if v not in ("0.1.0.dev9", "0.1.0.dev10")}
    with patch.dict(locale.HISTORICAL, unpublished, clear=True), tempfile.TemporaryDirectory() as work:
        tmp=Path(work); old="0.1.0.dev8"; new="0.1.0.dev9"
        inp=directory/f"otkrytie-{old}-py3-none-any.whl"
        for change in (None,"hook","schema"):
            target=future_sample(inp,tmp/f"otkrytie-{new}-py3-none-any.whl",change)
            proof=locale.locale_route(old,new,identity(old),target,tmp,upstream=locale.AUDITED_CORE)
            assert bool(proof) == (change is None)
            results.append(dict(synthetic_future_change=change or "locale",eligible=bool(proof)))
    return results


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("--python",default=sys.executable)
    args=p.parse_args(); print(json.dumps(run(args.directory.resolve(),args.python),indent=2))

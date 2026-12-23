"""Ephemeral Docker fixture only: simulate the gap between validated and live HTTP."""
import json
from pathlib import Path
import re
import sys
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import app_update as cli


def main():
    state,project,site,*args=sys.argv[1:]
    path=Path(state)
    if not (re.fullmatch(r"/root/otkrytie-cli-smoke\.[A-Za-z0-9]{8}/state",state)
            and re.fullmatch(r"otkrytie-upgrade-[a-f0-9]{16}-rollback",project)
            and site=="rollback-smoke.localhost" and args==["apply","--tag","app-v0.1.0-dev.5"]):
        raise SystemExit("Only the disposable direct-upgrade CI fixture is supported")
    cfg=json.loads((path/"config.json").read_text())
    if (cfg["project"],cfg["site"],cfg["backup_mode"])!=(project,site,"local"):raise SystemExit("Wrong synthetic fixture")
    real=cli.health; injected=False
    def fail(s,row,phase,sha,*,route=None,ca=None):
        nonlocal injected
        if route is not None and phase=="live":
            t=json.loads((path/"transaction.json").read_text())
            if t["phase"]!="validated" or t["operation"]!="check frontend live": raise SystemExit("Wrong injection boundary")
            injected=True
            raise cli.SafeHealthError("Synthetic live health failure")
        return real(s,row,phase,sha,route=route,ca=ca)
    with patch.object(cli,"health",side_effect=fail):
        try:cli.main(["--state-dir",state,*args])
        except cli.SafeHealthError:
            if not injected: raise
        else:raise SystemExit("Expected injected live health failure")
    print("Injected only the final health failure after a real native migration; now using the unmodified resume CLI.")


if __name__=="__main__":main()

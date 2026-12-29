"""`synced_issues`: what `backlog`'s tests can't show about the module on its own."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def test_the_module_loads_neither_the_backlog_nor_an_azure_client():
    probe = (
        "import sys, agentflow.synced_issues; "
        "bad = [m for m in ('agentflow.backlog', 'agentflow.tracker_azure', 'agentflow.ado_http', 'agentflow.ado_auth') "
        "if m in sys.modules]; "
        "print(bad); sys.exit(1 if bad else 0)"
    )
    root = Path(__file__).resolve().parents[2]
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=False, cwd=root)
    assert done.returncode == 0, done.stdout + done.stderr

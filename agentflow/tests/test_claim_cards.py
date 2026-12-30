"""`claim_cards`: which claims of other machines are shown, tested on the function itself."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentflow import claim_cards
from agentflow.claims import Claim


def _claim(item: str) -> Claim:
    return Claim(item, f"run-elsewhere-{item}", "feature", "build", "running", "Other", "2026-12-30T08:00:00Z",
                 "2026-12-30T08:00:00Z")


def _pic(*, file_status="ready", entry_status="backlog", run_id=None, runs=(), state=None) -> dict:
    """What `shown_claims` reads of `backlog._picture`'s dict, for the items `b` and `free`."""
    return {
        "file_items": {"b": SimpleNamespace(status=file_status), "free": SimpleNamespace(status="ready")},
        "entries": [{"id": "b", "status": entry_status, "run_id": run_id},
                    {"id": "free", "status": "backlog", "run_id": None}],
        "runs": list(runs), "state": state or {}}


LIVE_RUN = SimpleNamespace(id="run-here", state={"status": "running", "params": {"module": "b"}})


@pytest.mark.parametrize("pic", [
    pytest.param(_pic(file_status="dropped"), id="dropped"),
    pytest.param(_pic(file_status="done"), id="done in the file"),
    pytest.param(_pic(entry_status="done"), id="done in the entries"),
    pytest.param(_pic(state={"origin_done": ["b"]}), id="done on origin"),
    pytest.param(_pic(run_id="run-here", runs=[LIVE_RUN]), id="held by a run here"),
])
def test_a_claim_that_does_not_decide_its_items_state_is_not_shown(pic):
    held = {"b": _claim("b"), "free": _claim("free")}
    assert claim_cards.shown_claims(pic, held) == {"free": held["free"]}


def test_the_module_does_not_load_the_backlog():
    probe = "import sys, agentflow.claim_cards; sys.exit(1 if 'agentflow.backlog' in sys.modules else 0)"
    root = Path(__file__).resolve().parents[2]
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=False, cwd=root)
    assert done.returncode == 0, done.stdout + done.stderr

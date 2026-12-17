"""#221: archiving a stopped run releases its module back to the Backlog board."""

from __future__ import annotations

from agentflow import backlog
from agentflow.state import Run

from test_backlog import ClaimBoard


def test_archiving_a_failed_run_puts_its_module_back_on_the_backlog(flow_repo, tmp_path):
    cb = ClaimBoard(flow_repo, tmp_path)
    run = Run.create(cb.cfg, cb.root, "feature", {"module": "b"})
    run.emit("phase_started", phase="build")
    run.emit("run_failed", reason="boom")
    run.emit("run_archived", by="test")
    backlog.refresh(cb.cfg, cb.root)
    cards = [c["id"] for c in cb.snap()["cards"] if c["kind"] == "module"]
    assert "b" in cards  # a card to start it again, not only the run's archived card under Done
    assert {v["id"]: v for v in backlog.backlog_view(cb.cfg, cb.root)}["b"]["state"] == "ready"

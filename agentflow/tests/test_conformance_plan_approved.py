"""A `plan_approved` obligation on `done:plan`, against the event order a feature run produces (issue #235)."""

from __future__ import annotations

from agentflow.config import Evidence, Obligation
from agentflow.conformance import evaluate

# What a pack that lets `plan` approve itself states: `{lanes: [feature], require: ["done:plan"]}`.
PLAN_APPROVED = Obligation("plan_approved", (Evidence("done", "plan"),), lanes=("feature",))


def event(seq: int, type_: str, **fields) -> dict:
    return {"seq": seq, "ts": "2026-12-19T09:00:00.000+00:00", "type": type_, **fields}


def test_plan_approved_holds_when_build_commits_after_the_plan_step(cfg):
    """A feature run plans first and builds after, so `plan` always finishes before the last code change. A
    `plan_approved` on `done:plan` must still hold then; with a freshness check on `plan` it never held on a real run."""
    events = [
        event(10, "step_finished", key="define/plan", status="done", summary=""),
        event(12, "step_committed", key="build/build", sha="a"),
    ]
    finding = evaluate(cfg, events, [PLAN_APPROVED], "t")[0]
    assert finding.status == "satisfied", finding.note
    never_planned = [event(12, "step_committed", key="build/build", sha="a")]
    assert evaluate(cfg, never_planned, [PLAN_APPROVED], "t")[0].status == "missing"

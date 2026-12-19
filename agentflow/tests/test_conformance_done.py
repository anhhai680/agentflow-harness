"""The `done:<id>` evidence kind: a step finished clean, whenever it finished (issue #235)."""

from __future__ import annotations

from agentflow.config import Evidence, Obligation, parse_evidence
from agentflow.conformance import evaluate

BLOCKING = [{"severity": "critical", "text": "x"}]


def ev(seq: int, type_: str, **fields) -> dict:
    return {"seq": seq, "ts": "2026-12-19T09:00:00.000+00:00", "type": type_, **fields}


def planned(kind: str = "done") -> Obligation:
    return Obligation("planned", (Evidence(kind, "plan"),))


def test_done_parses_and_needs_an_id():
    assert parse_evidence("done:plan") == Evidence("done", "plan")
    assert parse_evidence("done:") is None


def test_done_holds_after_a_later_code_change_where_step_does_not(cfg):
    events = [ev(10, "step_finished", key="plan/plan", status="done", summary=""),
              ev(12, "step_committed", key="build/build", sha="a")]
    assert evaluate(cfg, events, [planned("step")], "t")[0].status == "missing"
    finding = evaluate(cfg, events, [planned("done")], "t")[0]
    assert finding.status == "satisfied" and finding.evidence == [10]


def test_done_is_missing_when_the_step_never_finished_done(cfg):
    assert evaluate(cfg, [], [planned()], "t")[0].status == "missing"
    failed = [ev(3, "step_finished", key="plan/plan", status="failed", summary="")]
    assert evaluate(cfg, failed, [planned()], "t")[0].status == "missing"


def test_done_keeps_the_blocking_findings_rule(cfg):
    base = [ev(5, "step_finished", key="plan/plan", status="done", summary=""),
            ev(6, "step_findings", key="plan/plan", findings=BLOCKING)]
    assert evaluate(cfg, base, [planned()], "t")[0].status == "missing"
    runner = [*base, ev(7, "phase_approved", phase="plan", by="runner")]
    assert evaluate(cfg, runner, [planned()], "t")[0].status == "missing"
    human = [*base, ev(7, "phase_approved", phase="plan", by="me")]
    finding = evaluate(cfg, human, [planned()], "t")[0]
    assert finding.status == "satisfied" and "human override" in finding.note


def test_done_counts_a_plan_phase_skipped_because_it_is_on_base(cfg):
    on_base = [ev(2, "phase_skipped", phase="plan", reason="exists on base", via="skip_if")]
    finding = evaluate(cfg, on_base, [planned()], "t")[0]
    assert finding.status == "satisfied" and "on base" in finding.note
    for skipped in (ev(2, "phase_skipped", phase="plan", reason="marked done after build"),
                    ev(2, "phase_skipped", phase="plan", reason="r", via="skip_if", decided_by="agent"),
                    ev(2, "phase_skipped", phase="build", reason="r", via="skip_if")):
        assert evaluate(cfg, [skipped], [planned()], "t")[0].status == "missing", skipped
    # `step:` never takes the on-base skip: a fresh finished step is what it asks for
    assert evaluate(cfg, on_base, [planned("step")], "t")[0].status == "missing"

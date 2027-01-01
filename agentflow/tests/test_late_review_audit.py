"""The audit's and auto-merge's rules for what an agent changed in `ship`, through `evaluate` and `eligibility`."""

from __future__ import annotations

import pytest
from test_auto_merge import CONFORMED, DOORS, _cfg
from test_conformance import ev, finished, ob, only, verify_gates

from agentflow import auto_merge
from agentflow.conformance import evaluate

SHA = "c" * 40
REVIEWED = ob("reviewed", "step:branch_review")


def reviewed_at_10(*after: dict) -> list[dict]:
    return [finished(10, "review/branch_review"), *after]


def merge(conflicts=("src/a.py",), agent_edited=True) -> dict:
    return ev(20, "base_synced", key="ship/finish", sha=SHA, conflicts=list(conflicts), agent_edited=agent_edited)


def ci_fix() -> list[dict]:
    return [ev(19, "ci_handed", key="ship/ci", session="ship/ci/fix-1", names=["t"]),
            ev(20, "step_committed", key="ship/ci/fix-1", sha=SHA)]


def late(outcome: str = "clean", seq: int = 30, **over) -> dict:
    fields = {"key": "ship/ci/ci_late_review-1", "step": "ship/ci", "commits": [SHA], "head": SHA, "paths": ["x"],
              "security": False, "overlay": False, "outcome": outcome, "rounds": 0, "fallback": "", **over}
    return ev(seq, "late_reviewed", **fields)


def audited(cfg, events: list[dict], obligation=REVIEWED, **kw):
    return only(evaluate(cfg, events, [obligation], "t", **kw), obligation.id)


def test_a_reviewed_conflict_keeps_the_branch_review(cfg):
    found = audited(cfg, reviewed_at_10(merge(), late()))
    assert (found.status, found.note) == ("satisfied", "")


def test_a_ci_fix_with_no_late_review_is_missing(cfg):
    events = reviewed_at_10(*verify_gates(15, cfg, "ship/ci/fix-1"), *ci_fix())  # the fix's verify gates passed
    found = audited(cfg, events)
    assert found.status == "missing" and "before the last code change at 20" in found.note
    assert audited(cfg, [*events, late()]).status == "satisfied"


def test_an_edited_clean_merge_is_a_change(cfg):
    assert audited(cfg, reviewed_at_10(merge(conflicts=[]))).status == "missing"


@pytest.mark.parametrize("outcome", ["filed", "carried"])
def test_filed_and_carried_are_missing(cfg, outcome):
    assert audited(cfg, reviewed_at_10(merge(), late(outcome))).status == "missing"


def test_an_approved_review_is_a_human_override(cfg):
    found = audited(cfg, reviewed_at_10(merge(), late("approved")))
    assert (found.status, found.note, found.evidence) == ("satisfied", "human override", [10, 30])


def test_an_approval_nothing_depends_on_is_no_override(cfg):
    also_clean = audited(cfg, reviewed_at_10(merge(), late("approved"), late(seq=31)))
    assert (also_clean.status, also_clean.note, also_clean.evidence) == ("satisfied", "", [10])
    later = [merge(), late("approved"), finished(40, "review/branch_review")]  # the review ran after the change
    again = audited(cfg, later)
    assert (again.status, again.note, again.evidence) == ("satisfied", "", [40])


def test_it_never_creates_evidence(cfg):
    found = audited(cfg, [merge(), late()])
    assert found.status == "missing" and "never finished" in found.note


def test_a_persons_conflict_still_makes_it_stale(cfg):
    assert audited(cfg, reviewed_at_10(merge(agent_edited=False))).status == "missing"


def test_accepted_commits_still_make_it_stale(cfg):
    accepted = ev(20, "commits_accepted", key="ship/finish", sha=SHA)
    assert audited(cfg, reviewed_at_10(accepted, late())).status == "missing"


@pytest.mark.parametrize("step, when", [
    ("branch_review", "security_path_resolved_by_agent"),
    ("branch_review", "security_path"),
    ("security_review", None),
])
def test_the_security_obligation_needs_the_overlay(cfg, step, when):
    obligation = ob("secured", f"step:{step}", when=when)
    events = [finished(10, f"review/{step}"), merge()]
    assert audited(cfg, [*events, late(security=True)], obligation).status == "missing"
    assert audited(cfg, [*events, late(security=True, overlay=True)], obligation).status == "satisfied"


def test_an_obligation_that_is_not_about_security_takes_a_review_without_the_overlay(cfg):
    assert audited(cfg, reviewed_at_10(merge(), late(security=True))).status == "satisfied"


def test_verified_and_proven_keep_their_rule(cfg):
    events = [finished(10, "verify/verify"), ev(11, "verify_proof", key="verify/verify"), merge(), late()]
    obligations = [ob("verified", "step:verify"), ob("proven", "proof:verify")]
    assert [f.status for f in evaluate(cfg, events, obligations, "t")] == ["missing", "missing"]


def test_only_an_approved_late_review_is_a_human_override_for_auto_merge():
    cfg = _cfg(auto_merge=["feature"])

    def reason(*events: dict) -> str | None:
        return auto_merge.eligibility(cfg, [CONFORMED, *events], "feature", False, [], **DOORS)

    assert reason() == ""
    assert reason(late("approved")) == "human_override"
    assert reason(late("clean")) == ""

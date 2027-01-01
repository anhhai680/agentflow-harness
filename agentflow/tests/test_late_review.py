"""`late_review`: which of an agent's changes in `ship` no late review covers (`uncovered`), and which commits a
step still owes one (`late_commits`)."""

from __future__ import annotations

import pytest

from agentflow.config import load_config
from agentflow.late_review import (
    LateCommit,
    audit_due,
    late_commits,
    leftover,
    next_pass,
    open_pass,
    rounds_used,
    session_since_commit,
    uncovered,
)
from conftest import PYTHON_CONFIG

A, B = "a" * 40, "b" * 40


def ev(seq, type_, **fields):
    return {"seq": seq, "type": type_, **fields}


def fix(seq=5, sha=A):  # a CI fix commit and the event that names its session
    return [ev(seq - 1, "ci_handed", key="ship/ci", session="ship/ci/fix-1", names=["t"]),
            ev(seq, "step_committed", key="ship/ci/fix-1", sha=sha)]


def passed(seq=9, *shas, **over):
    return ev(seq, "late_reviewed", **{"key": "ship/ci/ci_late_review-1", "step": "ship/ci", "commits": list(shas),
              "head": A, "paths": ["x"], "security": False, "overlay": False, "outcome": "clean", "rounds": 0,
              "fallback": "", **over})


@pytest.mark.parametrize("outcome, open_", [("clean", 0), ("approved", 0), ("filed", 1), ("carried", 1), ("?", 1),
                                            (None, 1)])
def test_only_a_clean_or_approved_review_covers_a_change(outcome, open_):
    assert len(uncovered([*fix(), passed(9, A, outcome=outcome)], security=False)) == open_


def test_a_review_with_no_outcome_covers_nothing():
    review = passed(9, A)
    del review["outcome"]
    assert uncovered([*fix(), review], security=False)


@pytest.mark.parametrize("security, overlay, open_", [(False, False, 0), (True, True, 0), (True, False, 1),
                                                      (None, False, 1)])
def test_a_security_reading_needs_the_overlay(security, overlay, open_):
    review = passed(9, A, security=security, overlay=overlay)
    assert len(uncovered([*fix(), review], security=True)) == open_
    assert uncovered([*fix(), review], security=False) == []


def test_a_review_with_no_security_field_covers_nothing_in_a_security_reading():
    review = passed(9, A, overlay=True)
    del review["security"]
    assert uncovered([*fix(), review], security=True)


def test_a_review_covers_only_the_commits_it_names():
    assert [e["sha"] for e in uncovered([*fix(), passed(9, B)], security=False)] == [A]


@pytest.mark.parametrize("commits", [None, "a" * 40, 3, [None]])
def test_unreadable_commits_cover_nothing(commits):
    assert uncovered([*fix(), {**passed(9), "commits": commits}], security=False)


@pytest.mark.parametrize("merge, count", [
    ({"agent_edited": True, "conflicts": []}, 1),
    ({"agent_edited": False, "conflicts": ["x"]}, 0),
    ({"conflicts": ["x"]}, 1),
    ({"conflicts": []}, 0),
])
def test_a_merge_is_a_change_when_an_agent_edited_it_or_may_have(merge, count):
    events = [ev(5, "base_synced", key="ship/finish", sha=A, **merge)]
    assert len(uncovered(events, security=False)) == count


@pytest.mark.parametrize("type_, key, count", [
    ("step_committed", "ship/finish/final_fix", 1),
    ("step_committed", "ship/ci/late_fix-2", 1),
    ("step_committed", "build/build/task-1", 0),
    ("backlog_updated", "ship/finish", 0),
    ("commits_accepted", "ship/finish", 0),
])
def test_only_a_fixers_commit_in_ship_is_a_change(type_, key, count):
    assert len(uncovered([ev(5, type_, key=key, sha=A)], security=False)) == count


def test_the_changes_come_back_oldest_first():
    merge = ev(3, "base_synced", key="ship/finish", sha=B, agent_edited=True, conflicts=[])
    assert [e["seq"] for e in uncovered([*fix(), merge], security=False)] == [3, 5]


# --------------------------------------------------------------------------- audit_due


def audited(seq):
    return ev(seq, "conformance_checked", key="ship/finish", passed=True)


def test_no_audit_is_due_in_a_run_that_was_never_audited():
    assert not audit_due([*fix(), passed(9, A)])


def test_no_audit_is_due_when_the_audit_came_last():
    assert not audit_due([*fix(), passed(9, A), audited(10)])
    assert not audit_due([audited(1), *fix(), audited(10)])  # only the last audit counts


def test_an_audit_is_due_after_a_late_review():
    assert audit_due([audited(3), passed(9)])


def test_an_audit_is_due_after_a_fix_with_no_review():
    assert audit_due([audited(3), *fix()])


def test_no_audit_is_due_after_a_merge_no_agent_edited():
    merge = ev(5, "base_synced", key="ship/ci", sha=A, agent_edited=False, conflicts=[])
    assert not audit_due([audited(3), merge])


# --------------------------------------------------------------------------- late_commits

FINISH = "ship/finish"
C = "c" * 40


def agent(seq, step=f"{FINISH}/sync-1", **over):
    return ev(seq, "agent_started", **{"step": step, "role": "build", "read_only": False, "sizing": False, **over})


def committed(seq, key, sha):
    return ev(seq, "step_committed", key=key, sha=sha)


def accepted(seq, *shas, key=FINISH):
    return ev(seq, "commits_accepted", key=key, sha=shas[-1], commits=list(shas))


def shas(events, step_key=FINISH):
    return [c.sha for c in late_commits(events, step_key)]


@pytest.mark.parametrize("merge, count", [
    ({"agent_edited": True, "conflicts": []}, 1),
    ({"agent_edited": False, "conflicts": ["x"]}, 0),
    ({"conflicts": ["x"]}, 1),
    ({"conflicts": []}, 0),
])
def test_a_merge_is_late_when_an_agent_edited_it_or_may_have(merge, count):
    assert len(late_commits([ev(5, "base_synced", key=FINISH, sha=A, **merge)], FINISH)) == count


def test_a_late_merge_carries_its_conflicts_and_seq():
    merge = ev(5, "base_synced", key=FINISH, sha=A, agent_edited=True, conflicts=["x", "y"])
    assert late_commits([merge], FINISH) == [LateCommit(A, True, ("x", "y"), 5)]


def test_each_fixers_commit_is_late_oldest_first():
    events = [committed(3, f"{FINISH}/final_fix", A), committed(7, f"{FINISH}/late_fix-1", B)]
    assert late_commits(events, FINISH) == [LateCommit(A, False, (), 3), LateCommit(B, False, (), 7)]


@pytest.mark.parametrize("outcome", ["clean", "filed", "carried", "approved"])
def test_a_reviewed_commit_is_no_longer_owed(outcome):
    events = [committed(3, f"{FINISH}/final_fix", A), committed(7, f"{FINISH}/late_fix-1", B),
              passed(9, A, key=f"{FINISH}/finish_late_review-1", outcome=outcome)]
    assert shas(events) == [B]


@pytest.mark.parametrize("key", ["ship/finish2/x", "ship/ci/fix-1", "build/own", None, 3])
def test_a_commit_under_another_key_is_not_this_steps(key):
    assert shas([committed(3, key, A)]) == []


def test_a_backlog_update_is_never_late():
    assert shas([agent(1), ev(2, "backlog_updated", key=FINISH, sha=A)]) == []


def test_accepted_commits_after_an_editing_session_are_late():
    assert late_commits([agent(1), accepted(4, A, B)], FINISH) == [LateCommit(A, False, (), 4),
                                                                  LateCommit(B, False, (), 4)]


def test_accepted_commits_are_not_late_once_the_session_was_committed():
    events = [agent(1), committed(2, f"{FINISH}/final_fix", A), accepted(4, B, C)]
    assert shas(events) == [A]


@pytest.mark.parametrize("session", [{"read_only": True}, {"role": "review"}, {"sizer": True}, {"sizing": True},
                                     {"step": "ship/finish2/x"}, {"step": "build/build"}, {"step": None}])
def test_accepted_commits_after_no_editing_session_are_not_late(session):
    assert shas([agent(1, **session), accepted(4, A)]) == []


@pytest.mark.parametrize("event", [
    ev(5, "base_synced", key=FINISH, agent_edited=True),
    ev(5, "base_synced", key=FINISH, sha=None, agent_edited=True),
    ev(5, "base_synced", key=FINISH, sha=7, conflicts=["x"]),
    ev(5, "step_committed", key=f"{FINISH}/final_fix", sha=["a"]),
    ev(5, "commits_accepted", key=FINISH, commits=A),
    ev(5, "commits_accepted", key=FINISH, commits=[None, 3]),
    ev(5, "commits_accepted", key=FINISH),
    {"seq": 5},
])
def test_a_malformed_event_owes_nothing_and_raises_nothing(event):
    assert late_commits([agent(1), event], FINISH) == []


@pytest.mark.parametrize("conflicts, kept", [(None, ()), ("x", ()), (7, ()), (["x", None, 3], ("x",))])
def test_unreadable_conflicts_are_left_out(conflicts, kept):
    merge = ev(5, "base_synced", key=FINISH, sha=A, agent_edited=True, conflicts=conflicts)
    assert [c.conflicts for c in late_commits([merge], FINISH)] == [kept]


# --------------------------------------------------------------------------- session_since_commit


@pytest.mark.parametrize("events, found", [
    ([], False),
    ([agent(1)], True),
    ([agent(1, step=f"{FINISH}/resolve-1")], True),
    ([agent(1), committed(2, "build/own", A)], False),
    ([committed(1, "build/own", A), agent(2)], True),
    ([agent(1), ev(2, "backlog_updated", key=FINISH, sha=A)], False),
    ([agent(1, read_only=True)], False),
    ([agent(1, role="review")], False),
    ([agent(1, sizer=True)], False),
    ([agent(1, step="ship/ci/fix-1")], False),
    ([ev(1, "agent_started")], False),
])
def test_session_since_commit(events, found):
    assert session_since_commit(events, FINISH) is found


# --------------------------------------------------------------------------- passes, rounds and leftovers

REVIEW = "late_review"
PASS1, PASS2 = f"{FINISH}/late_review-1", f"{FINISH}/late_review-2"


def test_the_first_pass_is_number_one():
    assert next_pass([], FINISH, REVIEW) == PASS1 and open_pass([], FINISH, REVIEW) is None


def test_a_new_pass_skips_every_number_used():
    events = [ev(1, "agent_started", step=PASS1), ev(2, "gate_result", key=f"{PASS2}/left"),
              ev(3, "review_result", key="ship/ci/late_review-3"), ev(4, "review_result", key=f"{FINISH}/other-3")]
    assert next_pass(events, FINISH, REVIEW) == f"{FINISH}/late_review-3"


def test_a_pass_is_open_until_it_is_recorded_as_reviewed():
    events = [ev(1, "step_started", key=PASS1)]
    assert open_pass(events, FINISH, REVIEW) == PASS1
    events.append(ev(2, "late_reviewed", key=PASS1, step=FINISH, commits=[A], outcome="clean"))
    assert open_pass(events, FINISH, REVIEW) is None
    assert open_pass([*events, ev(3, "review_result", key=PASS2)], FINISH, REVIEW) == PASS2


@pytest.mark.parametrize("results, used", [(0, 0), (1, 0), (2, 1), (3, 2)])
def test_the_rounds_used(results, used):
    events = [ev(n, "review_result", key=PASS1) for n in range(results)]
    assert rounds_used([*events, ev(9, "review_result", key=PASS2)], PASS1) == used


def found(*severities):
    return [{"severity": s} if s else {"text": "no severity"} for s in severities]


@pytest.mark.parametrize("mode, severities, security, sync_prs, lane, result", [
    ("issue", ("medium", "high"), False, False, "feature", "filed"),
    ("issue", ("medium", "critical"), False, False, "feature", "stop"),
    ("carry", ("medium",), False, False, "bug", "carried"),
    ("carry", ("high",), False, False, "bug", "stop"),
    ("human", ("medium",), False, False, "feature", "stop"),
    *[(mode, *rest) for mode in ("issue", "carry") for rest in (
        (("medium",), True, False, "feature", "stop"),
        (("medium",), False, True, "feature", "stop"),
        (("medium",), False, False, "vuln", "stop"),
        ((None,), False, False, "feature", "stop"),
        (("urgent",), False, False, "feature", "stop"),
    )],
])
def test_what_happens_to_the_findings_left(mode, severities, security, sync_prs, lane, result):
    cfg = load_config(PYTHON_CONFIG)
    cfg.autonomy["residual_findings"] = mode
    assert leftover(cfg, lane, security=security, sync_prs=sync_prs, blocking=found(*severities)) == result

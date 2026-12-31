"""`late_review.uncovered`: which of an agent's changes in `ship` no late review covers."""

from __future__ import annotations

import pytest

from agentflow.late_review import uncovered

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

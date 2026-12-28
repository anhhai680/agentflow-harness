"""The pure rules of the early CI fix (issue-306, part 6): which failed checks a session can start on, and what the
round in progress has handed over."""

from __future__ import annotations

import pytest

from agentflow.ci_early import Round, open_round, ready_early
from agentflow.forge import Check

KEY = "ship/ci"


def check(name: str, bucket: str) -> Check:
    return Check(name, bucket)


def handed(session: int, *names: str, head: str = "aaa", early: bool = True, key: str = KEY) -> dict:
    return {"type": "ci_handed", "key": key, "session": f"{key}/fix-{session}", "names": list(names), "head": head,
            "early": early}


def test_ready_early():
    checks = [check("unit", "fail"), check("e2e", "cancel"), check("lint", "pending"), check("types", "fail")]
    assert [c.name for c in ready_early(checks, 0, 2, {"types"})] == ["unit"]
    assert ready_early(checks, 2, 2, ()) == []


def test_two_sessions_join_their_names_once_and_keep_the_first_head():
    events = [handed(1, "unit"), handed(2, "e2e", "unit", head="bbb", early=False)]
    assert open_round(events, KEY) == Round(handed=("unit", "e2e"), sessions=2, head="aaa", early=True)


def test_a_resumed_session_is_counted_once():
    assert open_round([handed(1, "unit"), handed(1, "unit")], KEY).sessions == 1


def test_no_session_is_no_round():
    assert open_round([], KEY) is None


@pytest.mark.parametrize("closing", [
    {"type": "ci_round", "key": KEY, "action": "rerun"},
    {"type": "ci_round", "key": KEY, "action": "fix", "sha": "ccc"},
    {"type": "hitl_approved", "key": KEY},
    {"type": "base_synced", "sha": "ccc"},
    {"type": "pr_updated", "key": "ship/finish", "sha": "ccc"},
])
def test_what_closes_a_round(closing):
    assert open_round([handed(1, "unit"), closing], KEY) is None
    assert open_round([handed(1, "unit"), closing, handed(2, "e2e", head="ccc")], KEY) == Round(
        ("e2e",), 1, "ccc", True)


@pytest.mark.parametrize("other", [
    {"type": "ci_round", "key": "other/ci", "action": "rerun"},
    {"type": "hitl_approved", "key": "other/ci"},
    {"type": "hitl_approved", "key": "ship/ci/fix-1"},  # a session's own stop leaves its round open
    {"type": "base_synced"},  # nothing was pushed
    handed(1, "lint", key="other/ci"),
])
def test_what_leaves_a_round_open(other):
    assert open_round([handed(1, "unit"), other], KEY) == Round(("unit",), 1, "aaa", True)

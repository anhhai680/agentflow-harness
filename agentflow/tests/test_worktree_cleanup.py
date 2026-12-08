"""The pure rules of the worktree cleanup (`worktree_cleanup.py`) and the two events' reducers."""

from datetime import UTC, datetime

import pytest

from agentflow import worktree_cleanup as wc
from agentflow.state import initial_state, replay

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
SHA, OTHER = "a" * 40, "b" * 40


def kept(ts, **kw):
    return {"type": "worktree_kept", "ts": ts, "reason": "pr_open", **kw}


def facts(**kw):  # every check passes unless overridden
    base = dict(
        lock_held=True,
        recorded="/w/r1",
        expected="/w/r1",
        main_checkout=False,
        symlink=False,
        exists=True,
        registered=True,
        pr_state="MERGED",
        pr_head=SHA,
        dirty=(),
        tree_head=SHA,
        ancestor=None,
    )
    return wc.Facts(**{**base, **kw})


def test_due_at_the_boundary():
    assert wc.due([], NOW)
    assert not wc.due([kept("2026-12-08T11:50:01Z")], NOW)  # 9:59 old
    assert wc.due([kept("2026-12-08T11:50:00Z")], NOW)  # 10:00 old
    # the last one counts
    assert wc.due([kept("2026-12-08T11:00:00Z"), kept("2026-12-08T11:55:00Z")], NOW) is False


def test_due_when_the_last_timestamp_is_unreadable():
    assert wc.due([kept("2026-12-08T11:59:00Z"), kept("garbage")], NOW)
    assert wc.due([{"type": "worktree_kept", "reason": "dirty"}], NOW)


def test_known_merge():
    assert wc.known_merge([{"type": "pr_merged", "sha": SHA}]) == ("MERGED", SHA)
    assert wc.known_merge([kept("t", pr_state="MERGED", head=OTHER)]) == ("MERGED", OTHER)
    assert wc.known_merge([kept("t", pr_state="OPEN", head=OTHER)]) is None
    assert wc.known_merge([{"type": "pr_merged", "sha": "not-a-sha"}]) is None
    assert wc.known_merge([]) is None


def test_known_merge_prefers_the_last_pr_merged_event():
    events = [{"type": "pr_merged", "sha": SHA}, {"type": "pr_merged", "sha": OTHER}]
    assert wc.known_merge(events) == ("MERGED", OTHER)
    # a pr_merged beats a kept record, whatever the order
    events = [{"type": "pr_merged", "sha": SHA}, kept("t", pr_state="MERGED", head=OTHER)]
    assert wc.known_merge(events) == ("MERGED", SHA)


@pytest.mark.parametrize(
    "override, action, reason",
    [
        ({}, "remove", "merged"),
        ({"ancestor": True, "tree_head": OTHER}, "remove", "merged"),
        ({"lock_held": False, "pr_state": "OPEN"}, "keep", "runner_live"),
        ({"recorded": "/elsewhere"}, "keep", "path_mismatch"),
        ({"symlink": True}, "keep", "path_mismatch"),
        ({"main_checkout": True}, "keep", "path_mismatch"),
        ({"exists": False, "registered": None, "pr_state": None}, "remove", "missing"),
        ({"registered": False}, "keep", "path_mismatch"),
        ({"registered": None}, "keep", "git_failed"),
        ({"pr_state": "OPEN", "dirty": ("x",)}, "keep", "pr_open"),  # check order: open before dirty
        ({"pr_state": "CLOSED"}, "keep", "pr_closed"),
        ({"pr_state": None}, "keep", "gh_failed"),
        ({"pr_state": "DRAFT"}, "keep", "gh_failed"),
        ({"dirty": ("a.txt",)}, "keep", "dirty"),
        ({"dirty": None}, "keep", "git_failed"),
        ({"tree_head": None}, "keep", "git_failed"),
        ({"tree_head": OTHER, "ancestor": False}, "keep", "unpushed"),
        ({"tree_head": OTHER, "ancestor": None}, "keep", "head_unknown"),
        ({"pr_head": None, "tree_head": OTHER}, "keep", "head_unknown"),
    ],
)
def test_verdict(override, action, reason):
    assert wc.verdict(facts(**override)) == wc.Verdict(action, reason)


def test_verdict_with_nothing_reached_keeps_the_tree():
    bare = wc.Facts(
        lock_held=True,
        recorded="/w/r1",
        expected="/w/r1",
        main_checkout=False,
        symlink=False,
        exists=True,
    )
    assert wc.verdict(bare) == wc.Verdict("keep", "git_failed")


def test_the_reason_sets():
    assert wc.REMOVED_REASONS == ("merged", "missing")
    assert len(set(wc.REASONS)) == 13
    assert set(wc.REMOVED_REASONS) <= set(wc.REASONS)
    for case in (
        facts(),
        facts(exists=False),
        facts(lock_held=False),
        facts(dirty=("x",)),
        facts(pr_state="CLOSED"),
    ):
        assert wc.verdict(case).reason in wc.REASONS


def test_reducers_keep_the_worktree_path():
    state = replay(
        [
            {"type": "run_updated", "ts": "t0", "worktree": "/w/r1"},
            {"type": "worktree_kept", "ts": "t1", "reason": "dirty", "trigger": "sweep", "count": 2},
            {"type": "worktree_kept", "ts": "t2", "reason": "pr_open", "trigger": "sweep"},
            {
                "type": "worktree_removed",
                "ts": "t3",
                "path": "/w/r1",
                "reason": "merged",
                "trigger": "merge",
                "freed_bytes": 123,
            },
        ]
    )
    assert state["worktree"] == "/w/r1"
    assert state["worktree_kept"] == {"at": "t2", "reason": "pr_open", "trigger": "sweep"}
    assert state["worktree_removed"] == {
        "at": "t3",
        "reason": "merged",
        "trigger": "merge",
        "freed_bytes": 123,
    }
    assert initial_state()["worktree_removed"] is None
    assert initial_state()["worktree_kept"] is None


def test_reduce_of_many_kept_events():
    events = [{"type": "run_updated", "ts": "t0", "worktree": "/w/r1"}]
    events += [
        {"type": "worktree_kept", "ts": f"2026-12-08T00:00:{i % 60:02d}Z", "reason": "pr_open", "trigger": "sweep", "n": i}
        for i in range(3000)
    ]
    events.append(kept("2026-12-08T11:58:00Z", trigger="sweep"))
    state = replay(events)
    assert state["worktree_kept"] == {"at": "2026-12-08T11:58:00Z", "reason": "pr_open", "trigger": "sweep"}
    assert not wc.due(events, NOW)  # answered from the last one: 2 minutes old

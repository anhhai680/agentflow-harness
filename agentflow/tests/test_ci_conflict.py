"""`ci_conflict`: the pure rule that syncs or leaves a PR's conflict, and the words it is reported in."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import get_args

import pytest

from agentflow import pack
from agentflow.ci_conflict import (Conflict, Left, Reason, event_fields, flagged, leave_reason, ready_summary,
                                   words)
from agentflow.ci_lane import CILane
from test_config_edit import _fields

PLAIN = Conflict(files=("a.py",), reserved=False, unmarked=False, resuming=False)
OPEN = {"has_sync": True, "can_push": True, "used": 0, "limit": 2}
URL = "https://example.test/pr/7"


def test_a_plain_conflict_is_synced():
    assert leave_reason(PLAIN, **OPEN) is None


@pytest.mark.parametrize(("conflict", "facts", "reason"), [
    ({}, {"has_sync": False}, "no_sync"),
    ({}, {"can_push": False}, "head_moved"),
    ({"reserved": True}, {}, "human_only"),
    ({"unmarked": True}, {}, "no_markers"),
    ({"files": None}, {}, "unknown_files"),
    ({}, {"used": 2}, "limit"),
    ({}, {"limit": 0}, "limit"),
])
def test_each_row_leaves(conflict, facts, reason):
    assert leave_reason(replace(PLAIN, **conflict), **{**OPEN, **facts}) == reason


def test_the_first_row_wins():
    conflict = Conflict(files=None, reserved=True, unmarked=True, resuming=False)
    facts = {"has_sync": False, "can_push": False, "used": 2, "limit": 2}
    seen = [leave_reason(conflict, **facts)]
    for name, value in (("has_sync", True), ("can_push", True)):
        facts[name] = value
        seen.append(leave_reason(conflict, **facts))
    for name, value in (("reserved", False), ("unmarked", False), ("files", ("a.py",))):
        conflict = replace(conflict, **{name: value})
        seen.append(leave_reason(conflict, **facts))
    facts["used"] = 0
    seen.append(leave_reason(conflict, **facts))
    assert seen == ["no_sync", "head_moved", "human_only", "no_markers", "unknown_files", "limit", None]


def test_a_merge_in_progress_skips_the_file_rows():
    resuming = Conflict(files=None, reserved=True, unmarked=True, resuming=True)
    assert leave_reason(resuming, **OPEN) is None
    assert leave_reason(resuming, **{**OPEN, "used": 2}) == "limit"
    assert leave_reason(resuming, **{**OPEN, "has_sync": False}) == "no_sync"
    assert leave_reason(resuming, **{**OPEN, "can_push": False}) == "head_moved"


def test_no_conflicted_file_is_synced():
    assert leave_reason(replace(PLAIN, files=()), **OPEN) is None  # the host's conflict where git merges cleanly


def test_every_reason_has_its_own_words():
    said = [words(reason) for reason in get_args(Reason)]
    assert all(text and "\n" not in text and text != words("gone") for text in said)
    assert len(set(said)) == len(said) == 7


@pytest.mark.parametrize("reason", ["gone", "", None, 3, ["limit"]])
def test_an_unknown_reason_has_words(reason):
    assert words(reason) == "no reason was recorded"


def test_event_fields():
    assert event_fields(None) == {}
    assert event_fields(Left("limit")) == {"conflicts": True, "conflict_reason": "limit", "conflict_files": []}


def test_event_files_are_cut_and_clean():
    many = tuple(f"f{i:02}.txt" for i in range(25))
    assert event_fields(Left("human_only", many))["conflict_files"] == list(many[:20])
    files = event_fields(Left("no_markers", ("n\nl", "caf\udce9.txt", "a\u202eb")))["conflict_files"]
    assert files == ["n l", "caf?.txt", "ab"]
    assert "".join(files).encode("utf-8")


def ready(**fields) -> dict:
    return {"type": "pr_marked_ready", "url": URL, **fields}


FLAG = {"conflicts": True, "conflict_reason": "limit", "conflict_files": []}


def test_flagged():
    assert flagged([]) is None
    assert flagged([ready()]) is None
    assert flagged([ready(**FLAG)]) == "limit"
    assert flagged([ready(**FLAG), {"type": "step_finished"}]) == "limit"
    assert flagged([ready(**FLAG), ready()]) is None  # the last one counts
    for ended in ("ci_synced", "auto_merge_synced"):
        assert flagged([ready(**FLAG), {"type": ended}]) is None
        assert flagged([{"type": ended}, ready(**FLAG)]) == "limit"


def test_a_resent_push_ends_only_a_conflict_it_could_merge():
    resent = {"type": "ci_synced", "reason": "unpushed"}
    assert flagged([ready(**FLAG), resent]) is None
    no_sync = ready(**{**FLAG, "conflict_reason": "no_sync"})
    assert flagged([no_sync, resent]) == "no_sync"
    assert flagged([no_sync, {"type": "auto_merge_synced"}, resent]) is None
    assert flagged([ready(), resent]) is None


def test_a_flag_without_a_reason_is_still_a_flag():
    reason = flagged([ready(conflicts=True)])
    assert reason is not None
    assert "conflicts with origin/main (no reason was recorded)" in ready_summary(URL, "main", reason)


def test_ready_summary():
    assert ready_summary(URL, "main", None) == f"ready for review: {URL}"
    assert ready_summary(URL, "main", "limit") == (
        f"ready for review, but it conflicts with origin/main ({words('limit')}): {URL}")


def test_the_ci_step_says_a_ready_pr_still_conflicts():
    events = [ready(**FLAG)]
    lane = SimpleNamespace(cfg=SimpleNamespace(project=SimpleNamespace(fork_from="develop")),
                           run=SimpleNamespace(events=SimpleNamespace(read=lambda: events)))
    assert CILane._ready_summary(lane, URL) == ready_summary(URL, "develop", "limit")
    events.append({"type": "ci_synced"})
    assert CILane._ready_summary(lane, URL) == f"ready for review: {URL}"


def test_the_settings_help_of_sync_rounds(sparse_repo):
    field = _fields(pack.pack_config(sparse_repo))[("ci", "sync_rounds")]  # a pack that states no `ci.sync_rounds`
    assert (field["value"], field["present"]) == (2, False)
    for named in ("finish", "conflict", "moved target"):
        assert named in field["help"]

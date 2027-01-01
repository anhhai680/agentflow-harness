"""The `ci` step asks about a conflict once more before it marks a pull request ready, and flags one it leaves."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
import test_ci
from conftest import run_git
from conflicts import OURS, once_before_ci
from test_auto_merge import land_after_ready, merging
from test_ci import PASS, PATIENT, PIPE, URL, go, to_ship
from test_ci_conflict_lane import SETTLED, SYNC2, conflicted, counted, person_pushes, rounds, theirs

from agentflow import ci_conflict_lane, ci_lane, forge_github, merge_preview
from agentflow.ci_conflict import Left, ready_summary
from agentflow.forge_github import GhError
from agentflow.merge_preview import Preview
from agentflow.run_control import cancel, pause

gh, clock, notified = test_ci.gh, test_ci.clock, test_ci.notified


def after_watch(monkeypatch, act: Callable[[ci_lane.CILane], None]) -> None:
    """Call `act(lane)` once, when the first watch has ended: after the last poll, before the last question."""
    real = ci_lane.CILane.watch_ci
    done: list[bool] = []

    def watch_ci(lane, *args, **kwargs):
        verdict = real(lane, *args, **kwargs)
        if not done:
            done.append(True)
            act(lane)
        return verdict

    monkeypatch.setattr(ci_lane.CILane, "watch_ci", watch_ci)


def no_fetch(monkeypatch) -> None:
    """Every fetch of the target, as the question about a conflict makes it, fails."""
    monkeypatch.setattr(merge_preview, "fetch_remote_branch", lambda *args, **kwargs: False)


def last_questions(monkeypatch) -> list[str]:
    """The state of each answer to the question asked right before the pull request is ready."""
    seen: list[str] = []
    real = ci_lane.CILane._conflict

    def conflict(lane, key, url, *, last=False):
        answer = real(lane, key, url, last=last)
        if last:
            seen.append(answer.state)
        return answer

    monkeypatch.setattr(ci_lane.CILane, "_conflict", conflict)
    return seen


def waiting(patch: dict, appear_min: float) -> dict:
    """`patch` with a last question that waits `appear_min` minutes of `clock`'s."""
    return {**patch, "ci": {**patch["ci"], "poll_s": 5, "appear_min": appear_min, "timeout_min": appear_min}}


def ready_event(flow, run) -> dict:
    (event,) = flow.events(run, "pr_marked_ready")
    return event


def summaries(flow, run) -> list[str]:
    return [e["summary"] for e in flow.events(run, "step_finished") if e["key"] == "ship/ci"]


def flagged_summary(flow, reason: str) -> str:
    return ready_summary(URL, flow.cfg.project.fork_from, reason)


def test_a_conflict_after_the_last_poll_is_synced(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, acts=SETTLED)
    after_watch(monkeypatch, lambda lane: theirs(flow_repo, tmp_path))
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    (synced,) = flow_repo.events(run, "ci_synced")
    assert synced["reason"] == "conflicts"
    watched = [e["seq"] for e in flow_repo.events(run, "ci_watching")]
    assert len(watched) == 2 and watched[0] < synced["seq"] < watched[1]
    event = ready_event(flow_repo, run)
    assert event["seq"] > watched[1] and "conflicts" not in event


def test_a_left_conflict_is_flagged(flow_repo, gh, notified, tmp_path, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, rounds(PIPE, 0))
    notified.clear()
    conflicted(flow_repo, tmp_path, monkeypatch)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    event = ready_event(flow_repo, run)
    assert (event["conflicts"], event["conflict_reason"], event["conflict_files"]) == (True, "limit", [OURS])
    said = flagged_summary(flow_repo, "limit")
    assert summaries(flow_repo, run) == [said]
    assert notified == [said] and OURS not in notified[0]


def test_no_conflict_means_no_flag_and_no_notification(flow_repo, gh, notified):
    gh.play(PASS)
    run = to_ship(flow_repo)
    notified.clear()
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert set(ready_event(flow_repo, run)) == {"type", "seq", "ts", "by", "url", "key"}
    assert summaries(flow_repo, run) == [f"ready for review: {URL}"]
    assert notified == []


@pytest.mark.parametrize("head, reason", [("", "unfetched"), ("b" * 40, "head_moved")])
def test_a_fetch_that_fails_for_appear_min_is_flagged_unfetched(flow_repo, gh, clock, monkeypatch, head, reason):
    gh.play(PASS)
    run = to_ship(flow_repo, waiting(PIPE, 3))
    no_fetch(monkeypatch)

    # only from the `ci` step on: `finish` reads the host's verdict too
    once_before_ci(monkeypatch, lambda lane, key: monkeypatch.setenv("FAKE_GH_MERGEABLE", "CONFLICTING"))
    if head:  # only after the watch: it takes no checks of a head the runner did not push
        after_watch(monkeypatch, lambda lane: monkeypatch.setenv("FAKE_GH_HEAD", head))
    seen = last_questions(monkeypatch)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert len(seen) > 1 and set(seen) == {"unfetched"}
    event = ready_event(flow_repo, run)
    assert (event["conflict_reason"], event["conflict_files"]) == (reason, [])
    assert summaries(flow_repo, run) == [flagged_summary(flow_repo, reason)]


@pytest.mark.parametrize("host", ["mergeable", "unread"])
def test_a_fetch_that_fails_without_a_host_conflict_is_unflagged(flow_repo, gh, clock, notified, monkeypatch, host):
    gh.play(PASS)
    run = to_ship(flow_repo, waiting(PIPE, 3))
    notified.clear()
    no_fetch(monkeypatch)
    if host == "unread":
        def unread(self, wt, url, **kwargs):
            raise GhError("HTTP 502")

        monkeypatch.setattr(forge_github.GitHubForge, "pr_merge_state", unread)
    seen = last_questions(monkeypatch)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert len(seen) > 1 and set(seen) == {"unfetched"}
    assert "conflicts" not in ready_event(flow_repo, run)
    assert summaries(flow_repo, run) == [f"ready for review: {URL}"] and notified == []


def test_a_deleted_target_branch_ends_the_wait(flow_repo, gh, clock, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, waiting(PIPE, 3))
    target = flow_repo.cfg.project.fork_from
    once_before_ci(monkeypatch, lambda lane, key: run_git(flow_repo.origin, "update-ref", "-d", f"refs/heads/{target}"))
    seen = last_questions(monkeypatch)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert len(seen) > 1 and set(seen) == {"unfetched"}
    assert "conflicts" not in ready_event(flow_repo, run)
    assert not flow_repo.events(run, "ci_synced")


def test_a_fetch_that_works_again_ends_the_wait(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, PATIENT, acts=SETTLED)
    real = merge_preview.fetch_remote_branch
    failed: list[bool] = []

    def twice(*args, **kwargs):
        if len(failed) < 2:
            failed.append(True)
            return False
        return real(*args, **kwargs)

    def act(lane) -> None:
        theirs(flow_repo, tmp_path)
        monkeypatch.setattr(merge_preview, "fetch_remote_branch", twice)

    after_watch(monkeypatch, act)
    seen = last_questions(monkeypatch)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert seen[:3] == ["unfetched", "unfetched", "sync"]
    assert [e["reason"] for e in flow_repo.events(run, "ci_synced")] == ["conflicts"]


@pytest.mark.parametrize("command, status", [(pause, "paused"), (cancel, "cancelled")])
def test_a_halt_ends_the_wait(flow_repo, gh, monkeypatch, command, status):
    gh.play(PASS)
    run = to_ship(flow_repo, PATIENT)
    asked: list[bool] = []

    def halt(*args, **kwargs):
        if not asked:
            command(run, "me")
        asked.append(True)
        return False

    after_watch(monkeypatch, lambda lane: monkeypatch.setattr(merge_preview, "fetch_remote_branch", halt))
    assert go(flow_repo, run) == status
    assert len(asked) == 1
    assert not flow_repo.events(run, "pr_marked_ready") and not gh.did("pr", "ready", URL)


@pytest.mark.parametrize("command, status", [(pause, "paused"), (cancel, "cancelled")])
def test_a_halt_after_the_last_poll_starts_no_sync(flow_repo, gh, tmp_path, monkeypatch, command, status):
    gh.play(PASS)
    run = to_ship(flow_repo, acts=SETTLED)

    def act(lane) -> None:
        theirs(flow_repo, tmp_path)
        command(run, "me")

    after_watch(monkeypatch, act)
    assert go(flow_repo, run) == status
    assert not flow_repo.events(run, "sync_started") and not flow_repo.events(run, "ci_synced")
    assert not flow_repo.events(run, "pr_marked_ready")


def test_a_conflict_at_another_head_is_flagged_head_moved(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, acts=SETTLED)

    def act(lane) -> None:
        person_pushes(flow_repo, tmp_path, lane.run.state["branch"])
        theirs(flow_repo, tmp_path)
        monkeypatch.setenv("FAKE_GH_MERGEABLE", "CONFLICTING")

    after_watch(monkeypatch, act)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    event = ready_event(flow_repo, run)
    assert (event["conflict_reason"], event["conflict_files"]) == ("head_moved", [])
    assert not flow_repo.events(run, "ci_synced")


def test_a_merged_pr_is_not_flagged(flow_repo, gh, notified, tmp_path, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo)
    notified.clear()
    conflicted(flow_repo, tmp_path, monkeypatch, FAKE_GH_STATE="MERGED", FAKE_GH_MERGEABLE="CONFLICTING")
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert "conflicts" not in ready_event(flow_repo, run)
    assert summaries(flow_repo, run) == [f"ready for review: {URL}"] and notified == []


def test_an_unknown_verdict_is_read_again_when_git_cannot_say(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, rounds(PIPE, 0))
    monkeypatch.setattr(ci_conflict_lane, "preview", lambda *args, **kwargs: Preview("unknown"))

    def act(lane) -> None:
        theirs(flow_repo, tmp_path)
        Path(f"{gh.path}.mergeable").unlink(missing_ok=True)  # the fake's place in the verdicts: start at the first
        monkeypatch.setenv("FAKE_GH_MERGEABLE", "UNKNOWN,UNKNOWN,CONFLICTING")

    after_watch(monkeypatch, act)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert ready_event(flow_repo, run)["conflict_reason"] == "limit"


def test_a_resumed_step_keeps_the_flagged_summary(flow_repo, gh, notified, tmp_path, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, rounds(PIPE, 0))
    notified.clear()
    conflicted(flow_repo, tmp_path, monkeypatch)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    said = flagged_summary(flow_repo, "limit")
    phase = flow_repo.cfg.phases["ship"]
    step = next(s for s in phase.steps if s.id == "ci")
    lane = flow_repo.executor(run)
    assert lane.run_ci(phase, step, "ship/ci") == "done"
    assert summaries(flow_repo, run) == [said, said]
    assert lane._ready("ship/ci", URL, Left("limit", (OURS,))) == "done"  # marked again: told once
    assert len(flow_repo.events(run, "pr_marked_ready")) == 1
    assert notified == [said]


@pytest.mark.usefixtures("eligible_rates")
def test_a_skipped_merge_keeps_the_flagged_summary(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, rounds(merging("bug"), 0))
    conflicted(flow_repo, tmp_path, monkeypatch)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert flow_repo.events(run, "auto_merge_skipped")
    assert summaries(flow_repo, run) == [flagged_summary(flow_repo, "limit")]


@pytest.mark.usefixtures("eligible_rates")
def test_a_synced_merge_drops_the_flag(flow_repo, gh, notified, tmp_path, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, rounds(merging("bug"), 1), acts={**SETTLED, SYNC2: SETTLED["ship/ci/sync-1"]})
    notified.clear()

    def act(lane, key) -> None:  # the one conflict sync of the watch is used up
        lane.run.emit("ci_synced", key=key, sha=lane._pushed_sha(), round=1, reason="conflicts")
        theirs(flow_repo, tmp_path)

    once_before_ci(monkeypatch, act)
    land_after_ready(monkeypatch, flow_repo, tmp_path, times=None)  # so the merge is skipped after its own sync
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert ready_event(flow_repo, run)["conflict_reason"] == "limit"
    assert flow_repo.events(run, "auto_merge_synced") and flow_repo.events(run, "auto_merge_skipped")
    assert summaries(flow_repo, run) == [f"ready for review: {URL}"]
    assert [m for m in notified if "conflicts" in m] == [flagged_summary(flow_repo, "limit")]


def test_a_name_that_is_not_utf8_reaches_the_event(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, rounds(PIPE, 0))
    previews = counted(monkeypatch, ci_conflict_lane, "preview",
                       lambda *args, **kwargs: Preview("conflict", ("caf\udce9.txt",)))
    conflicted(flow_repo, tmp_path, monkeypatch, {"docs/later.md": "later\n"})
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert previews and ready_event(flow_repo, run)["conflict_files"] == ["caf?.txt"]
    assert run.events.path.read_bytes().decode("utf-8")


def test_a_failed_mark_ready_sends_no_notification(flow_repo, gh, notified, tmp_path, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, rounds(PIPE, 0))

    def refuse(worktree, url):
        raise GhError("not allowed")

    monkeypatch.setattr("agentflow.forge_github.mark_pr_ready", refuse)
    conflicted(flow_repo, tmp_path, monkeypatch)
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "blocked"
    assert "could not be marked ready" in run.state["waiting"]["summary"]
    assert not flow_repo.events(run, "pr_marked_ready")
    assert not [m for m in notified if "conflicts with" in m]

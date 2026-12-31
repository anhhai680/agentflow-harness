"""The `ci` step asks about a conflict on every poll: it syncs at once, or leaves the conflict and watches on."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
import test_ci
import test_ci_evidence_lane
from conftest import land_on_origin, run_git
from conflicts import OURS, during_checks, host_conflicts, once_before_ci
from test_ci import FAIL, FIX, NONE, PASS, PATIENT, PENDING, PIPE, URL, WATCH, go, to_ship
from test_ci_evidence_lane import check
from test_sync import own_work, resolving

from agentflow import ci_conflict_lane, ci_lane, forge_github, merge_preview, vuln
from agentflow.ci_conflict import Answer, Left
from agentflow.config import PR_SYNC_PIPELINE
from agentflow.forge_github import GhError
from agentflow.hitl import approve
from agentflow.merge_preview import Preview

gh, clock, notified, api = test_ci.gh, test_ci.clock, test_ci.notified, test_ci_evidence_lane.api

SYNC, SYNC2 = "ship/ci/sync-1", "ship/ci/sync-2"
SETTLED = {SYNC: [resolving(OURS, "ok\n")]}


def theirs(flow, tmp_path, files: dict[str, str] | None = None) -> None:
    """The target moves on; by default with its own `OURS`, which conflicts with the run's."""
    land_on_origin(flow, tmp_path, files or {OURS: "theirs\n"})


def conflicted(flow, tmp_path, monkeypatch, files: dict[str, str] | None = None, **env: str) -> None:
    """When the `ci` step starts the target moves on, and the host's replies are as `env` says from then on."""

    def act(lane, key) -> None:
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        theirs(flow, tmp_path, files)

    once_before_ci(monkeypatch, act)


def answers(monkeypatch) -> list[Answer]:
    """Every answer the `ci` step's polls get."""
    seen: list[Answer] = []
    real = ci_lane.CILane._conflict

    def conflict(lane, key, url, **kwargs):
        seen.append(real(lane, key, url, **kwargs))
        return seen[-1]

    monkeypatch.setattr(ci_lane.CILane, "_conflict", conflict)
    return seen


def lefts(seen: list[Answer]) -> list[Left]:
    return [a.left for a in seen if a.state == "leave"]


def rounds(patch: dict, sync_rounds: int) -> dict:
    return {**patch, "ci": {**patch["ci"], "sync_rounds": sync_rounds}}


def counted(monkeypatch, owner, name: str, result: Callable | None = None) -> list:
    """Count the calls of `owner.name`, which answers as `result` does (by default, as before)."""
    calls: list = []
    real = result or getattr(owner, name)

    def call(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, name, call)
    return calls


def test_a_conflict_while_checks_run_is_synced_at_the_next_poll(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(PENDING, PASS)
    run = to_ship(flow_repo, PATIENT, acts=SETTLED)
    reads = during_checks(monkeypatch, forge_github.GitHubForge, lambda: theirs(flow_repo, tmp_path))
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    (synced,) = flow_repo.events(run, "ci_synced")
    assert synced["reason"] == "conflicts" and synced["round"] == 1
    assert reads == [1]  # the one read after the landing is the synced head's
    assert gh.did("pr", "ready", URL)


def test_a_conflict_goes_before_a_failed_check(flow_repo, gh, tmp_path, monkeypatch):
    run = to_ship(flow_repo, acts=SETTLED)
    real = forge_github.GitHubForge.checks

    def red_until_synced(self, wt, url):
        gh.play(PASS if flow_repo.events(run, "ci_synced") else FAIL)
        return real(self, wt, url)

    monkeypatch.setattr(forge_github.GitHubForge, "checks", red_until_synced)
    conflicted(flow_repo, tmp_path, monkeypatch)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert [e["reason"] for e in flow_repo.events(run, "ci_synced")] == ["conflicts"]
    assert not flow_repo.events(run, "ci_handed") and not flow_repo.events(run, "ci_round")


def test_a_conflict_in_a_hold_ends_it_once(flow_repo, gh, clock, notified, tmp_path, monkeypatch):
    gh.play(PENDING, PASS)
    run = to_ship(flow_repo, WATCH, acts=SETTLED)
    during_checks(monkeypatch, forge_github.GitHubForge, lambda: theirs(flow_repo, tmp_path))
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    (held,) = flow_repo.events(run, "run_held")
    (ended,) = flow_repo.events(run, "run_hold_ended")
    (synced,) = flow_repo.events(run, "ci_synced")
    assert held["seq"] < ended["seq"] < synced["seq"] and run.state["hold"] is None


def test_a_conflict_in_a_settling_fix_round_waits_for_the_session(flow_repo, gh, tmp_path, monkeypatch):
    mixed = {"checks": [*FAIL["checks"], {**PENDING["checks"][0], "name": "e2e"}]}
    gh.play(mixed, PASS)
    unchanged = {"result": {"status": "done", "summary": "nothing to change"}}
    run = to_ship(flow_repo, PATIENT, acts={FIX: [unchanged], **SETTLED})
    real = ci_lane.CILane._fix

    def fix(lane, *args):
        theirs(flow_repo, tmp_path)
        return real(lane, *args)

    monkeypatch.setattr(ci_lane.CILane, "_fix", fix)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    (synced,) = flow_repo.events(run, "ci_synced")
    assert synced["reason"] == "conflicts"
    finished = [e for e in flow_repo.events(run, "step_finished") if e["key"] == FIX]
    assert finished and finished[0]["seq"] < synced["seq"]


def test_a_conflict_while_named_checks_run_is_synced(flow_repo, gh, api, tmp_path, monkeypatch):
    gh.play(PASS)
    api.runs(check(conclusion=None, status="in_progress"))
    run = to_ship(flow_repo, {**PATIENT, "verify": {"evidence": "ci", "ci_checks": ["tests"]}}, acts=SETTLED)
    real, landed = forge_github.GitHubForge.checks_at, []

    def checks_at(self, wt, sha, *, url=""):
        found = real(self, wt, sha, url=url)
        if not landed:  # the named check is pending; the target moves on meanwhile, and the next push passes
            landed.append(sha)
            theirs(flow_repo, tmp_path)
            api.runs(check())
        else:
            assert flow_repo.events(run, "ci_synced"), "the named checks of the old head were read again"
        return found

    monkeypatch.setattr(forge_github.GitHubForge, "checks_at", checks_at)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    (synced,) = flow_repo.events(run, "ci_synced")
    assert synced["reason"] == "conflicts"
    assert [e["sha"] for e in flow_repo.events(run, "ci_evidence")] == [synced["sha"]]


def test_a_failed_fetch_starts_no_sync(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(PENDING, PASS)
    run = to_ship(flow_repo, PATIENT)
    monkeypatch.setattr(merge_preview, "fetch_remote_branch", lambda *args, **kwargs: False)
    host_conflicts(flow_repo, run, tmp_path, monkeypatch, times=1)
    seen = answers(monkeypatch)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert seen and {a.state for a in seen} == {"unfetched"}
    assert not flow_repo.events(run, "ci_synced")


def test_a_contained_target_never_asks_the_host(flow_repo, gh, monkeypatch):
    gh.play(PENDING, PASS)
    run = to_ship(flow_repo, PATIENT)
    once_before_ci(monkeypatch, lambda lane, key: monkeypatch.setenv("FAKE_GH_MERGEABLE", "CONFLICTING"))
    asked = counted(monkeypatch, forge_github.GitHubForge, "pr_merge_state")
    seen = answers(monkeypatch)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert seen and {a.state for a in seen} == {"none"} and not asked
    assert not flow_repo.events(run, "ci_synced")


def test_a_host_conflict_at_another_head_starts_no_sync(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, acts=SETTLED)
    conflicted(flow_repo, tmp_path, monkeypatch, FAKE_GH_HEAD=flow_repo.head(), FAKE_GH_MERGEABLE="CONFLICTING")
    seen = answers(monkeypatch)
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "ci_failed"  # today's rule for a head the runner did not push
    assert seen == [Answer("other_head", Left("head_moved"))]
    assert not flow_repo.events(run, "ci_synced")


def person_pushes(flow, tmp_path, branch: str, merge: str = "") -> str:
    """Someone else pushes to the run's branch: a file of their own, or with `merge` a merge of that ref."""
    clone = tmp_path / "person"
    run_git(tmp_path, "clone", "-q", str(flow.origin), str(clone))
    for key, value in (("user.name", "Person"), ("user.email", "person@example.com"), ("commit.gpgsign", "false")):
        run_git(clone, "config", key, value)
    run_git(clone, "checkout", "-q", branch)
    if merge:
        run_git(clone, "merge", "-q", "--no-ff", "-m", "Merge the target", merge)
    else:
        (clone / "theirs.md").write_text("theirs\n", encoding="utf-8")
        run_git(clone, "add", "-A")
        run_git(clone, "commit", "-q", "-m", "their work")
    run_git(clone, "push", "-q", "origin", branch)
    return run_git(clone, "rev-parse", "HEAD").strip()


def test_a_persons_push_is_never_synced_over(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, acts=SETTLED)
    pushed: list[str] = []

    def act(lane, key) -> None:
        pushed.append(person_pushes(flow_repo, tmp_path, lane.run.state["branch"]))
        theirs(flow_repo, tmp_path)

    once_before_ci(monkeypatch, act)
    seen = answers(monkeypatch)
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "ci_failed"
    assert seen == [Answer("other_head")]
    assert not flow_repo.events(run, "ci_synced")
    assert run_git(flow_repo.origin, "rev-parse", run.state["branch"]).strip() == pushed[0]


@pytest.mark.parametrize("state", ["MERGED", "CLOSED"])
def test_a_pr_that_is_not_open_is_not_synced(flow_repo, gh, tmp_path, monkeypatch, state):
    gh.play(PENDING, PASS)
    run = to_ship(flow_repo, PATIENT, acts=SETTLED)
    conflicted(flow_repo, tmp_path, monkeypatch, FAKE_GH_STATE=state)
    seen = answers(monkeypatch)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert seen and {a.state for a in seen} == {"none"}
    assert not flow_repo.events(run, "ci_synced")


def test_a_host_that_cannot_be_read_leaves_it_to_git(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, acts=SETTLED)

    def unread(self, wt, url, **kwargs):
        raise GhError("HTTP 502")

    monkeypatch.setattr(forge_github.GitHubForge, "pr_merge_state", unread)
    conflicted(flow_repo, tmp_path, monkeypatch)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert [e["reason"] for e in flow_repo.events(run, "ci_synced")] == ["conflicts"]


@pytest.mark.parametrize("verdict, syncs", [("CONFLICTING", 1), ("UNKNOWN", 0)])
def test_an_old_git_leaves_it_to_the_host(flow_repo, gh, tmp_path, monkeypatch, verdict, syncs):
    gh.play(PASS)
    run = to_ship(flow_repo, acts=SETTLED)
    monkeypatch.setattr(ci_conflict_lane, "preview", lambda *args, **kwargs: Preview("unknown"))
    conflicted(flow_repo, tmp_path, monkeypatch, FAKE_GH_MERGEABLE=verdict)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert len(flow_repo.events(run, "ci_synced")) == syncs
    assert gh.did("pr", "checks")


@pytest.mark.parametrize("listed, reason", [(True, "human_only"), (False, "unknown_files")])
def test_an_old_git_looks_at_the_files_both_sides_changed(flow_repo, gh, tmp_path, monkeypatch, listed, reason):
    gh.play(PENDING, PASS)
    run = to_ship(flow_repo, PATIENT)
    own_work(flow_repo, run, {"uv.lock": "ours\n"})
    monkeypatch.setattr(ci_conflict_lane, "preview", lambda *args, **kwargs: Preview("unknown"))
    if not listed:
        monkeypatch.setattr(ci_conflict_lane, "both_changed", lambda *args, **kwargs: None)
    conflicted(flow_repo, tmp_path, monkeypatch, {"uv.lock": "theirs\n"}, FAKE_GH_MERGEABLE="CONFLICTING")
    seen = answers(monkeypatch)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert lefts(seen)[0] == Left(reason)  # no names: git gave none
    assert not flow_repo.events(run, "ci_synced")


def test_only_the_backlog_file_conflicts(flow_repo, gh, tmp_path, monkeypatch):
    """The runner settles the backlog file of a sync itself, so it is no person's, although it is a forbidden path."""
    gh.play(PASS)
    run = to_ship(flow_repo, {**PIPE, "work_source": {"kind": "backlog", "path": "backlog.yml"}})
    assert "backlog.yml" in flow_repo.cfg.guardrails.forbidden_paths
    own_work(flow_repo, run, {"backlog.yml": "items: []  # ours\n"})
    conflicted(flow_repo, tmp_path, monkeypatch, {"backlog.yml": "items: []  # theirs\n"})
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert [e["reason"] for e in flow_repo.events(run, "ci_synced")] == ["conflicts"]


def test_a_reserved_file_starts_no_sync(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(PENDING, PASS)
    run = to_ship(flow_repo, PATIENT)
    own_work(flow_repo, run, {"uv.lock": "ours\n"})
    conflicted(flow_repo, tmp_path, monkeypatch, {"uv.lock": "theirs\n"})
    seen = answers(monkeypatch)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert lefts(seen)[0] == Left("human_only", ("uv.lock",))
    assert not flow_repo.events(run, "ci_synced") and not flow_repo.events(run, "hitl_raised")


def test_a_forbidden_file_of_a_vuln_run_starts_no_sync(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(PENDING, PASS)
    run = to_ship(flow_repo, PATIENT)
    own_work(flow_repo, run, {"pinned.txt": "ours\n"})

    def act(lane, key) -> None:
        monkeypatch.setattr(vuln, "run_forbidden", lambda cfg, run: ["pinned.txt"])
        theirs(flow_repo, tmp_path, {"pinned.txt": "theirs\n"})

    once_before_ci(monkeypatch, act)
    seen = answers(monkeypatch)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert lefts(seen)[0] == Left("human_only", ("pinned.txt",))
    assert not flow_repo.events(run, "ci_synced")


def test_no_finish_sync_starts_none(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(PENDING, PASS)
    run = to_ship(flow_repo, PATIENT)

    def act(lane, key) -> None:
        ci_conflict_lane.ci_finish_step(lane.cfg, lane.cfg.phases["ship"]).sync = None
        theirs(flow_repo, tmp_path)

    once_before_ci(monkeypatch, act)
    seen = answers(monkeypatch)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert lefts(seen)[0] == Left("no_sync", (OURS,))
    assert not flow_repo.events(run, "ci_synced") and not flow_repo.events(run, "hitl_raised")


def test_an_adopted_head_is_left(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(PENDING, PASS)
    run = to_ship(flow_repo, PATIENT, acts=SETTLED)
    merged: list[str] = []
    target = flow_repo.cfg.project.fork_from

    def act(lane, key) -> None:
        theirs(flow_repo, tmp_path, {"docs/later.md": "later\n"})
        merged.append(person_pushes(flow_repo, tmp_path, lane.run.state["branch"], merge=f"origin/{target}"))
        run_git(flow_repo.root, "fetch", "-q", "origin")
        lane.run.emit("head_adopted", sha=merged[0], target=target, previous=lane._pushed_sha())
        theirs(flow_repo, tmp_path)

    once_before_ci(monkeypatch, act)
    seen = answers(monkeypatch)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert lefts(seen)[0] == Left("head_moved", (OURS,))
    assert not flow_repo.events(run, "ci_synced")
    assert run_git(flow_repo.origin, "rev-parse", run.state["branch"]).strip() == merged[0]


def test_a_left_conflict_with_no_checks_is_todays_stop(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(NONE)
    run = to_ship(flow_repo, rounds(PIPE, 0))
    conflicted(flow_repo, tmp_path, monkeypatch)
    assert go(flow_repo, run) == "waiting_human"
    waiting = run.state["waiting"]
    assert waiting["kind"] == "blocked" and waiting["key"] == "ship/ci"
    assert "still conflicts" in waiting["summary"] and "GitHub runs no CI" in waiting["summary"]


def test_a_stale_conflict_with_no_checks_is_ci_failed(flow_repo, gh, monkeypatch):
    gh.play(NONE)
    run = to_ship(flow_repo)
    once_before_ci(monkeypatch, lambda lane, key: monkeypatch.setenv("FAKE_GH_MERGEABLE", "CONFLICTING"))
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "ci_failed"
    assert not flow_repo.events(run, "ci_synced")


def test_a_red_check_after_a_left_conflict_brings_the_target_in(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(FAIL, PASS)
    run = to_ship(flow_repo, rounds(PIPE, 1), acts=SETTLED)

    def act(lane, key) -> None:  # the one conflict sync of this stop is used up
        lane.run.emit("ci_synced", key=key, sha=lane._pushed_sha(), round=1, reason="conflicts")
        theirs(flow_repo, tmp_path)

    once_before_ci(monkeypatch, act)
    seen = answers(monkeypatch)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert lefts(seen)[0] == Left("limit", (OURS,))
    (_, moved) = flow_repo.events(run, "ci_synced")
    assert moved["reason"] == "base_moved" and moved["round"] == 1
    assert not flow_repo.events(run, "ci_handed") and not flow_repo.events(run, "ci_round")


def test_each_reason_has_its_own_count(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(FAIL, PASS)
    run = to_ship(flow_repo, rounds(PIPE, 1), acts=SETTLED)
    conflicted(flow_repo, tmp_path, monkeypatch)
    during_checks(monkeypatch, forge_github.GitHubForge,
                  lambda: theirs(flow_repo, tmp_path, {"docs/later.md": "later\n"}))
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    synced = flow_repo.events(run, "ci_synced")
    assert [(e["reason"], e["round"]) for e in synced] == [("conflicts", 1), ("base_moved", 1)]


def test_a_merge_left_by_a_stop_is_finished_first(flow_repo, gh, git, tmp_path, monkeypatch):
    gh.play(PASS)
    idle = {"result": {"status": "done", "summary": "left the markers"}}
    run = to_ship(flow_repo, acts={SYNC: [idle], SYNC2: [idle]})
    conflicted(flow_repo, tmp_path, monkeypatch)
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "blocked" and not flow_repo.events(run, "ci_synced")
    worktree = Path(run.state["worktree"])
    (worktree / OURS).write_text("both\n", encoding="utf-8")
    git(worktree, "add", OURS)
    # the file a person resolved is one they are reserved: the rules for a new conflict don't apply to a merge left
    ci_conflict_lane.ci_finish_step(flow_repo.cfg, flow_repo.cfg.phases["ship"]).sync.human_paths.append(OURS)
    approve(run, "ship/ci", by="me")
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    (synced,) = flow_repo.events(run, "ci_synced")
    assert git(flow_repo.origin, "rev-parse", run.state["branch"]).strip() == synced["sha"]
    assert git(flow_repo.origin, "show", f"{run.state['branch']}:{OURS}") == "both\n"


@pytest.mark.parametrize("git_says", ["conflict", "unknown"])
def test_the_same_commits_are_previewed_once(flow_repo, gh, tmp_path, monkeypatch, git_says):
    gh.play(PENDING, PENDING, PENDING, PENDING, PASS)
    run = to_ship(flow_repo, rounds(PATIENT, 0))
    unknown = git_says == "unknown"
    previews = counted(monkeypatch, ci_conflict_lane, "preview",
                       (lambda *args, **kwargs: Preview("unknown")) if unknown else None)
    listings = counted(monkeypatch, ci_conflict_lane, "both_changed")
    conflicted(flow_repo, tmp_path, monkeypatch, FAKE_GH_MERGEABLE="CONFLICTING" if unknown else "MERGEABLE")
    seen = answers(monkeypatch)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert len(lefts(seen)) == 6  # five polls, and the question before the pull request is ready
    assert len(previews) == 1 and len(listings) == (1 if unknown else 0)


def test_a_pr_sync_record_is_never_asked(flow_repo, gh, monkeypatch):
    flow_repo.configure(PIPE)
    run = flow_repo.new_run()
    run.emit("pr_opened", url=URL, sha=flow_repo.head(), key="ship/finish")
    lane = flow_repo.executor(run)
    fetches = counted(monkeypatch, merge_preview, "fetch_remote_branch")
    assert lane._conflict("ship/ci", URL) == Answer("none") and len(fetches) == 1  # a run of a lane is asked
    lane.run.state["pipeline"] = PR_SYNC_PIPELINE
    assert lane._conflict("ship/ci", URL) == Answer("none") and len(fetches) == 1

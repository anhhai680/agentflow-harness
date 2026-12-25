"""After an acceptance the runner reruns the finished steps it made stale, and pushes their result."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentflow.accept import accept
from agentflow.accept_rules import stale_steps
from agentflow.hitl import approve
from agentflow.pipeline import RunOptions, start
from conftest import run_git
from test_accept_event import BLOCKED, hand
from test_ci import AT_FINISH, FAIL, FIXED, GOOD_TEST, PASS, PIPE, RED, REVIEW, gh, go, origin_hook, to_ship

__all__ = ["gh"]  # the fixture of the fake `gh`

VERIFY, FIX_STEP, FINISH = "verify/verify", "build/fix", "ship/finish"
REASON = "a person's commit was accepted"


@pytest.fixture(autouse=True)
def _a_persons_terminal(monkeypatch):
    """These tests are a person's terminal, even when an agent session runs the suite."""
    monkeypatch.delenv("AGENTFLOW_STEP", raising=False)
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)


def numbered(*events: tuple) -> list[dict]:
    return [{"seq": seq, "type": etype, "key": key} for seq, (etype, key) in enumerate(events, 1)]


def done(*keys: str) -> dict:
    return {key: {"status": "done"} for key in keys}


def finished(*keys: str) -> list[tuple]:
    return [("step_finished", key) for key in keys]


ACCEPTED = ("commits_accepted", FINISH)
NEEDED = [FIX_STEP, VERIFY, REVIEW, FINISH]
OTHERS = ["define/define", RED, "build/build/task-1/implement"]


def test_stale_steps_table(flow_repo):
    cfg = flow_repo.configure(autopilot=True)
    keys = [*OTHERS, *NEEDED]
    events = numbered(*finished(*keys), ACCEPTED)
    assert stale_steps(cfg, done(*keys), events) == NEEDED
    assert stale_steps(cfg, done(*keys), numbered(*finished(*keys))) == []  # nothing was accepted
    # rule 1: only the run's last key of a step counts
    two = ["early/verify", VERIFY]
    assert stale_steps(cfg, done(*two), numbered(*finished(*two), ACCEPTED)) == [VERIFY]
    # rule 2: done, and finished before the last acceptance
    for status in ("pending", "running", "failed", "waiting_human", "unchanged"):
        assert stale_steps(cfg, {VERIFY: {"status": status}}, numbered(*finished(VERIFY), ACCEPTED)) == []
    assert stale_steps(cfg, done(VERIFY), numbered(ACCEPTED, *finished(VERIFY))) == []
    assert stale_steps(cfg, done(VERIFY), numbered(*finished(VERIFY), ACCEPTED, *finished(VERIFY))) == []
    assert stale_steps(cfg, done(VERIFY), numbered(ACCEPTED, *finished(VERIFY), ACCEPTED)) == [VERIFY]
    # rule 3: not retried since the acceptance
    retry = ("step_retry", VERIFY)
    assert stale_steps(cfg, done(VERIFY), numbered(*finished(VERIFY), ACCEPTED, retry)) == []
    assert stale_steps(cfg, done(VERIFY), numbered(*finished(VERIFY), retry, ACCEPTED)) == [VERIFY]
    # `finish` is stale by rules 2 and 3 alone: no obligation names it
    cfg.policy.obligations.clear()
    assert stale_steps(cfg, done(*keys), events) == [FINISH]
    assert stale_steps(cfg, done(FINISH), numbered(ACCEPTED, *finished(FINISH))) == []
    assert stale_steps(cfg, done(FINISH), numbered(*finished(FINISH), ACCEPTED, ("step_retry", FINISH))) == []


def test_a_second_look_after_the_retries_finds_nothing(flow_repo):
    cfg = flow_repo.configure(autopilot=True)
    events = numbered(*finished(*NEEDED), ACCEPTED, *[("step_retry", key) for key in NEEDED])
    assert stale_steps(cfg, done(*NEEDED), events) == []


# --------------------------------------------------------------------------- whole runs


def seq_of(run, etype: str, **fields) -> list[int]:
    return [e["seq"] for e in run.events.read()
            if e["type"] == etype and all(e.get(k) == v for k, v in fields.items())]


def runner_retries(run) -> list[str]:
    return [e["key"] for e in run.events.read() if e["type"] == "step_retry" and e.get("by") == "runner"]


def no_resolver(*phases: str):
    def edit(data: dict) -> None:
        for name in phases:
            data["phases"][name].pop("resolve", None)

    return edit


def fix_by_hand(flow_repo, run) -> str:
    """A person commits in the run's work tree and accepts it; returns the sha."""
    sha = hand(Path(run.state["worktree"]), {"hand.txt": "by hand\n"})
    accept(run, flow_repo.cfg, sha, "me")
    return sha


def bug_run(flow_repo, acts: dict | None = None, **configure) -> object:
    """A bug run past `define`."""
    flow_repo.configure(**configure)
    flow_repo.script({RED: [GOOD_TEST], FIX_STEP: [FIXED] * 3, **(acts or {})})
    run = start(flow_repo.cfg, flow_repo.root, "bug", {"task": "x"}, RunOptions())
    assert go(flow_repo, run) == "awaiting_approval"
    approve(run, "define", by="me")
    return run


@pytest.mark.parametrize("enforce", ["block", "report"])
def test_accepted_at_ship_is_verified_and_reviewed_before_the_push(flow_repo, gh, enforce):
    gh.play(PASS)
    marker = flow_repo.origin.parent / "refused"
    origin_hook(flow_repo, "pre-receive",
                f"if [ ! -e '{marker}' ]; then touch '{marker}'; echo 'remote down' >&2; exit 1; fi")
    run = bug_run(flow_repo, patch={**AT_FINISH, "policy": {"enforce": enforce}}, autopilot=True,
                  edit=no_resolver("ship"))
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["key"] == FINISH
    sha = fix_by_hand(flow_repo, run)
    approve(run, FINISH, by="me")
    assert go(flow_repo, run) == "done"
    (accepted,) = seq_of(run, "commits_accepted")
    (opened,) = seq_of(run, "pr_opened")
    for step in (VERIFY, REVIEW):
        assert any(accepted < seq < opened for seq in seq_of(run, "agent_started", step=step)), step
    assert not [e for e in flow_repo.events(run, "hitl_raised") if e["seq"] > accepted]
    assert not [e for e in flow_repo.events(run, "hitl_raised") if e["kind"] == "conformance_failed"]
    audit = flow_repo.events(run, "conformance_checked")[-1]  # the first one ran before the refused push
    assert accepted < audit["seq"] < opened
    assert not [f for f in audit["obligations"] if f["status"] == "missing"]
    run_git(flow_repo.origin, "merge-base", "--is-ancestor", sha, run.state["branch"])


def test_accepted_while_approving_review_is_reviewed_again(flow_repo, gh):
    gh.play(PASS)
    run = bug_run(flow_repo, patch={**PIPE, "policy": {"enforce": "report"}})

    def until(phase: str) -> None:
        while go(flow_repo, run) == "awaiting_approval":
            if run.state["waiting"]["phase"] == phase:
                return
            approve(run, run.state["waiting"]["phase"], by="me")
        raise AssertionError(f"no approval of {phase}: {run.state['waiting']}")

    until("review")
    sha = fix_by_hand(flow_repo, run)
    assert go(flow_repo, run) == "awaiting_approval"  # nothing is retried while an approval waits
    assert not runner_retries(run)
    approve(run, "review", by="me")
    (approved,) = seq_of(run, "phase_approved", phase="review")
    until("verify")
    until("review")
    assert any(seq > approved for seq in seq_of(run, "agent_started", step=REVIEW))
    assert sha not in run_git(flow_repo.origin, "rev-list", "--all")
    assert not flow_repo.events(run, "pr_updated")
    approve(run, "review", by="me")
    assert go(flow_repo, run) == "done"
    run_git(flow_repo.origin, "merge-base", "--is-ancestor", sha, run.state["branch"])


def test_a_bug_run_proves_red_then_green_again(flow_repo, gh):
    gh.play(PASS)
    run = bug_run(flow_repo, {REVIEW: [BLOCKED, {"result": {"status": "done", "summary": "ok"}}]},
                  patch={**PIPE, "policy": {"enforce": "block"}}, autopilot=True, edit=no_resolver("review"))
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["key"] == REVIEW
    fix_by_hand(flow_repo, run)
    approve(run, REVIEW, by="me")
    assert go(flow_repo, run) == "done"
    (accepted,) = seq_of(run, "commits_accepted")
    assert FIX_STEP in runner_retries(run) and RED not in runner_retries(run)
    assert any(seq > accepted for seq in seq_of(run, "agent_started", step=FIX_STEP))
    assert any(seq > accepted for seq in seq_of(run, "expectation_checked", expect="green", ok=True))
    (audit,) = flow_repo.events(run, "conformance_checked")
    assert not [f for f in audit["obligations"] if f["status"] == "missing"]


def test_a_commit_accepted_at_a_ci_stop_reaches_the_pull_request(flow_repo, gh):
    gh.play(FAIL)
    run = to_ship(flow_repo, AT_FINISH, acts={FIX_STEP: [FIXED] * 3})
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "ci_failed"
    sha = fix_by_hand(flow_repo, run)
    gh.play(PASS)
    approve(run, run.state["waiting"]["key"], by="me")
    assert go(flow_repo, run) == "done"
    (updated,) = flow_repo.events(run, "pr_updated")
    assert updated["key"] == FINISH
    run_git(flow_repo.origin, "merge-base", "--is-ancestor", sha, updated["sha"])
    assert updated["sha"] == run_git(flow_repo.origin, "rev-parse", run.state["branch"]).strip()
    assert len([c for c in gh.calls() if c[:2] == ["pr", "create"]]) == 1
    (ready,) = flow_repo.events(run, "pr_marked_ready")
    assert ready["seq"] > updated["seq"]
    assert any(seq > updated["seq"] for seq in seq_of(run, "ci_watching"))
    assert [c for c in gh.calls() if c[:2] == ["pr", "view"] and "headRefOid" in c]


def test_after_an_acceptance_the_old_heads_green_checks_never_count(flow_repo, gh, monkeypatch):
    gh.play(FAIL)
    run = to_ship(flow_repo, AT_FINISH, acts={FIX_STEP: [FIXED] * 3})
    assert go(flow_repo, run) == "waiting_human"
    (opened,) = flow_repo.events(run, "pr_opened")
    assert "early" not in opened
    fix_by_hand(flow_repo, run)
    monkeypatch.setenv("FAKE_GH_HEAD", opened["sha"])  # the host still shows the push before the acceptance
    gh.play(PASS)
    checked = len([c for c in gh.calls() if c[:2] == ["pr", "checks"]])
    approve(run, run.state["waiting"]["key"], by="me")
    assert go(flow_repo, run) == "waiting_human"
    (updated,) = flow_repo.events(run, "pr_updated")
    waiting = run.state["waiting"]
    assert waiting["key"] == "ship/ci" and updated["sha"][:12] in waiting["summary"]
    assert len([c for c in gh.calls() if c[:2] == ["pr", "checks"]]) == checked  # a stale head's checks are not read
    assert not gh.did("pr", "ready") and not flow_repo.events(run, "pr_marked_ready")


def test_accepted_during_build_retries_nothing(flow_repo, gh):
    gh.play(PASS)
    run = bug_run(flow_repo, {FIX_STEP: [BLOCKED, FIXED]}, patch=PIPE, autopilot=True, edit=no_resolver("build"))
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["key"] == FIX_STEP
    fix_by_hand(flow_repo, run)
    approve(run, FIX_STEP, by="me")
    assert go(flow_repo, run) == "done"
    assert not flow_repo.events(run, "step_retry")

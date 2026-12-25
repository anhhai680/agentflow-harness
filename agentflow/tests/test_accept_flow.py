"""After an acceptance the runner reruns the finished steps it made stale, and pushes their result. Also what a stop
tells a person to do, and what the pull request lists."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest

from agentflow.accept import accept, find
from agentflow.accept_rules import stale_steps
from agentflow.config import Evidence, Obligation
from agentflow.feature_lane import render_pr_body
from agentflow.flow import main
from agentflow.hitl import approve
from agentflow.pipeline import RunOptions, start
from conftest import run_git
from test_accept import attach
from test_accept_event import BLOCKED, KEY, blocked_then_fixed, hand, run_step
from test_ci import AT_FINISH, FAIL, FIXED, GOOD_TEST, PASS, PIPE, RED, REVIEW, gh, go, origin_hook, to_ship
from test_feature_lane import BIG, DONE_RESULT, IMPL, begin_build, begin_finish, build, commit_plan, plan_text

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


def retry_of(key: str) -> tuple:
    return ("step_retry", key)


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
    # rule 2: done or unchanged, and last answered before the last acceptance
    for status in ("pending", "running", "failed", "waiting_human"):
        assert stale_steps(cfg, {VERIFY: {"status": status}}, numbered(*finished(VERIFY), ACCEPTED)) == []
    unchanged, answer = {VERIFY: {"status": "unchanged"}}, ("step_unchanged", VERIFY)
    assert stale_steps(cfg, unchanged, numbered(*finished(VERIFY), answer, ACCEPTED)) == [VERIFY]
    assert stale_steps(cfg, unchanged, numbered(*finished(VERIFY), ACCEPTED, answer)) == []
    assert stale_steps(cfg, unchanged, numbered(*finished(VERIFY), answer, ACCEPTED, retry_of(VERIFY))) == []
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


def test_a_planning_step_an_obligation_names_is_not_rerun(flow_repo):
    cfg = flow_repo.configure(autopilot=True)
    cfg.policy.obligations["plan_approved"] = Obligation("plan_approved", (Evidence("step", "plan"),),
                                                         lanes=("feature",))
    keys = ["plan/plan", VERIFY, REVIEW]
    assert stale_steps(cfg, done(*keys), numbered(*finished(*keys), ACCEPTED)) == [VERIFY, REVIEW]


def test_a_skipped_review_is_decided_again(flow_repo):
    cfg = flow_repo.configure(autopilot=True)
    skipped = {REVIEW: {"status": "skipped"}}
    skip, retry = ("step_skipped", REVIEW), ("step_retry", REVIEW)
    assert stale_steps(cfg, skipped, numbered(skip, ACCEPTED)) == [REVIEW]
    assert stale_steps(cfg, skipped, numbered(ACCEPTED, skip)) == []  # decided with the commit already there
    assert stale_steps(cfg, skipped, numbered(skip, ACCEPTED, retry)) == []
    assert stale_steps(cfg, skipped, numbered(skip, ACCEPTED, skip, ACCEPTED)) == [REVIEW]
    for key in (VERIFY, FIX_STEP, FINISH):  # only a review is decided again
        assert stale_steps(cfg, {key: {"status": "skipped"}}, numbered(("step_skipped", key), ACCEPTED)) == []
    cfg.policy.obligations.clear()  # no obligation needs it
    assert stale_steps(cfg, skipped, numbered(skip, ACCEPTED)) == []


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


def fix_by_hand(flow_repo, run, name: str = "hand.txt") -> str:
    """A person commits in the run's work tree and accepts it; returns the sha."""
    sha = hand(Path(run.state["worktree"]), {name: "by hand\n"})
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


@pytest.mark.parametrize("answered", ["done", "unchanged"])
@pytest.mark.parametrize("enforce", ["block", "report"])
def test_accepted_at_ship_is_verified_and_reviewed_before_the_push(flow_repo, gh, enforce, answered):
    gh.play(PASS)
    marker = flow_repo.origin.parent / "refused"
    origin_hook(flow_repo, "pre-receive",
                f"if [ ! -e '{marker}' ]; then touch '{marker}'; echo 'remote down' >&2; exit 1; fi")
    run = bug_run(flow_repo, patch={**AT_FINISH, "policy": {"enforce": enforce}}, autopilot=True,
                  edit=no_resolver("ship"))
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["key"] == FINISH
    if answered == "unchanged":  # as a refine round leaves a step that had nothing to change
        for step in (VERIFY, REVIEW):
            run.emit("step_unchanged", key=step, reason="the note needs no change")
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


def guarded_security_review(data: dict) -> None:
    """A security review that only a change to `guarded.txt` calls for, and the obligation that then needs it."""
    data["conditions"]["guarded_path"] = {"check": "changed_paths", "globs": ["guarded.txt"]}
    for step in data["phases"]["review"]["steps"]:
        if step.get("id") == "security_review":
            step["when"] = "guarded_path"
    data["policy"]["obligations"]["guarded_reviewed"] = {"when": "guarded_path", "require": ["step:security_review"]}
    no_resolver("ship")(data)


@pytest.mark.parametrize("name", ["guarded.txt", "hand.txt"])
@pytest.mark.parametrize("enforce", ["block", "report"])
def test_a_review_skipped_before_an_acceptance_is_decided_again(flow_repo, gh, enforce, name):
    gh.play(PASS)
    marker = flow_repo.origin.parent / "refused"
    origin_hook(flow_repo, "pre-receive",
                f"if [ ! -e '{marker}' ]; then touch '{marker}'; echo 'remote down' >&2; exit 1; fi")
    security = "review/security_review"
    run = bug_run(flow_repo, patch={**AT_FINISH, "policy": {"enforce": enforce}}, autopilot=True,
                  edit=guarded_security_review)
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["key"] == FINISH
    assert run.state["steps"][security]["status"] == "skipped"
    fix_by_hand(flow_repo, run, name)
    approve(run, FINISH, by="me")
    assert go(flow_repo, run) == "done"
    (accepted,) = seq_of(run, "commits_accepted")
    (opened,) = seq_of(run, "pr_opened")
    started = seq_of(run, "agent_started", step=security)
    if name == "guarded.txt":
        assert started and all(accepted < seq < opened for seq in started)
    else:
        assert not started and run.state["steps"][security]["status"] == "skipped"
    assert not [e for e in flow_repo.events(run, "hitl_raised") if e["kind"] == "conformance_failed"]


def test_an_accepted_fix_does_not_rerun_the_plan(flow_repo, gh):
    gh.play(PASS)
    plan_approved = {"plan_approved": {"lanes": ["feature"], "require": ["step:plan"]}}
    run = planned_stop(flow_repo, {"policy": {"obligations": plan_approved}})
    key = run.state["waiting"]["key"]
    # the run starts at build, so give it the plan row a whole run has
    run.emit("step_started", key="plan/plan", phase="plan")
    run.emit("step_finished", key="plan/plan", status="done", summary="")
    accept(run, flow_repo.cfg, hand(Path(run.state["worktree"]), {"LOCK.md": "by hand\n"}), "me")
    approve(run, key, by="me")
    assert go(flow_repo, run) == "done"
    (accepted,) = seq_of(run, "commits_accepted")
    assert "plan/plan" not in runner_retries(run)
    assert not [seq for seq in seq_of(run, "agent_started", step="plan/plan") if seq > accepted]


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


# --------------------------------------------------------------------------- what a person is told, and what they get

LOCKED = {"guardrails": {"forbidden_paths": ["LOCK.md"]}}
SHA_HERE = "<HEAD sha>"


def planned_stop(flow_repo, patch: dict | None = None):
    """A feature run whose build stopped before its first task, because the plan names a forbidden file."""
    flow_repo.configure({**AT_FINISH, **LOCKED, "conditions": {"plan_is_small": {"max": 0}}, **(patch or {})},
                        autopilot=True,
                        edit=no_resolver("build"))
    spec = flow_repo.root / "docs" / "specs" / "SPEC-demo.md"
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text("# Spec: `demo`\n\n## M5\n\nToken handling.\n", encoding="utf-8")
    commit_plan(flow_repo, plan_text(count=1, files={1: ["LOCK.md"]}))
    run_git(flow_repo.root, "push", "-q", "origin", "next")
    flow_repo.script({})
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="build"))
    assert go(flow_repo, run) == "waiting_human"
    return run


def follow(flow_repo, run, key: str, files: dict[str, str]) -> None:
    """Do what the stop on `key` says to do for a commit of one's own: commit `files`, then run its command."""
    text = run.inbox_path(key).read_text(encoding="utf-8")
    (command,) = set(re.findall(rf"`agentflow (approve [^`]*--accept-commits {SHA_HERE})`", text))
    sha = hand(Path(run.state["worktree"]), files)
    argv = shlex.split(command.replace(SHA_HERE, sha))
    assert main([*argv, "--by", "me", "--no-continue", "--config", str(flow_repo.cfg.path)]) == 0
    run.refresh()


def way_on(run, key: str) -> str:
    return f"`agentflow approve {run.id} {key} --accept-commits {SHA_HERE}`"


def test_the_stops_name_the_way_on(flow_repo, gh):
    run = planned_stop(flow_repo)
    key = run.state["waiting"]["key"]
    assert way_on(run, key) in run.state["waiting"]["summary"]

    run = begin_finish(flow_repo)
    (Path(run.state["worktree"]) / "scratch.txt").write_text("wip\n", encoding="utf-8")
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "dirty_tree"
    assert way_on(run, FINISH) in run.inbox_path(FINISH).read_text(encoding="utf-8")


def test_the_reset_it_first_stop_names_the_way_on(flow_repo):
    run, _sha = blocked_then_fixed(flow_repo)
    for _ in range(2):  # the first restart sees the moved `HEAD`; the one after a failed step says to reset it
        approve(run, KEY, "me")
        assert run_step(flow_repo) == "stopped"
    (violation,) = flow_repo.events(run, "guard_tripped")[-1]["violations"]
    assert "reset it first" in violation["detail"] and "--accept-commits" in violation["detail"]
    assert way_on(run, KEY) in run.inbox_path(KEY).read_text(encoding="utf-8")


def test_following_a_planned_file_stops_own_text_gets_past_it(flow_repo, gh):
    gh.play(PASS)
    run = planned_stop(flow_repo)
    follow(flow_repo, run, run.state["waiting"]["key"], {"LOCK.md": "by hand\n"})
    assert go(flow_repo, run) == "done"


def test_following_a_dirty_tree_stops_own_text_gets_past_it(flow_repo, gh):
    run = begin_finish(flow_repo)
    (Path(run.state["worktree"]) / "scratch.txt").write_text("wip\n", encoding="utf-8")
    assert go(flow_repo, run) == "waiting_human"
    follow(flow_repo, run, FINISH, {"scratch.txt": "wip\n"})
    assert go(flow_repo, run) == "done"


def accepted_section(body: str) -> list[str]:
    return body.split("## Commits a person accepted\n\n", 1)[1].split("\n\n", 1)[0].splitlines()


def test_the_pull_request_lists_accepted_commits(flow_repo):
    run = flow_repo.new_run()
    assert "Commits a person accepted" not in render_pr_body(run)
    first, second = "a" * 40, "b" * 40
    run.emit("commits_accepted", by="Eve\n## Injected **x**\u202e", key=KEY, sha=second, commits=[first, second],
             paths=[], forbidden=["LOCK.md"], target=None)
    body = render_pr_body(run)
    assert accepted_section(body) == [f"- `{'a' * 12}` accepted by Eve ## Injected **x**",
                                      f"- `{'b' * 12}` accepted by Eve ## Injected **x**",
                                      "- Forbidden files in them: `LOCK.md`"]
    assert "\n## Injected" not in body and "\u202e" not in body


def ordinary_fix(flow_repo) -> object:
    run = bug_run(flow_repo, {FIX_STEP: [BLOCKED, FIXED]}, patch=AT_FINISH, autopilot=True, edit=no_resolver("build"))
    assert go(flow_repo, run) == "waiting_human"
    fix_by_hand(flow_repo, run)
    approve(run, FIX_STEP, by="me")
    return run


def merge_of_the_target(flow_repo) -> object:
    run = bug_run(flow_repo, {FIX_STEP: [BLOCKED, FIXED]}, patch=AT_FINISH, autopilot=True, edit=no_resolver("build"))
    assert go(flow_repo, run) == "waiting_human"
    theirs = hand(flow_repo.root, {"theirs.txt": "from the target\n"}, "target work")
    run_git(flow_repo.root, "push", "-q", "origin", "next")
    worktree = Path(run.state["worktree"])
    run_git(worktree, "fetch", "-q", "origin", "next")
    run_git(worktree, "merge", "-q", "--no-ff", "-m", "merge the target", "origin/next")
    accept(run, flow_repo.cfg, run_git(worktree, "rev-parse", "HEAD").strip(), "me")
    (event,) = flow_repo.events(run, "commits_accepted")
    assert event["target"] == theirs and theirs not in event["commits"]
    approve(run, FIX_STEP, by="me")
    return run


def asked_forbidden_file(flow_repo) -> object:
    run = planned_stop(flow_repo)
    key = run.state["waiting"]["key"]
    sha = hand(Path(run.state["worktree"]), {"LOCK.md": "by hand\n"})
    accept(run, flow_repo.cfg, sha, "me")  # no `forbidden_ok`: the plan asked for it
    approve(run, key, by="me")
    return run


def buried_commit(flow_repo) -> object:
    flow_repo.configure(AT_FINISH, autopilot=True, edit=no_resolver("ship"))
    flow_repo.script({RED: [GOOD_TEST], FIX_STEP: [FIXED]})
    run = start(flow_repo.cfg, flow_repo.root, "bug", {"task": "x"}, RunOptions())
    assert go(flow_repo, run) == "awaiting_approval"
    sha = hand(Path(run.state["worktree"]), {"hand.txt": "by hand\n"})  # the runner then commits on top of it
    approve(run, "define", by="me")
    assert go(flow_repo, run) == "waiting_human"
    key = run.state["waiting"]["key"]
    assert find(run, flow_repo.cfg).buried
    accept(run, flow_repo.cfg, run_git(Path(run.state["worktree"]), "rev-parse", "HEAD").strip(), "me")
    assert flow_repo.events(run, "commits_accepted")[0]["commits"] == [sha]
    approve(run, key, by="me")
    return run


@pytest.mark.parametrize("case", [ordinary_fix, merge_of_the_target, asked_forbidden_file, buried_commit])
def test_each_accepted_case_reaches_a_pull_request(flow_repo, gh, case):
    gh.play(PASS)
    run = case(flow_repo)
    assert go(flow_repo, run) == "done"
    (opened,) = flow_repo.events(run, "pr_opened")
    (accepted,) = flow_repo.events(run, "commits_accepted")
    assert accepted["seq"] < opened["seq"]
    for sha in accepted["commits"]:
        run_git(flow_repo.origin, "merge-base", "--is-ancestor", sha, run.state["branch"])
    body = (run.dir / "pr.md").read_text(encoding="utf-8")
    assert [line.split("`")[1] for line in accepted_section(body) if "accepted by me" in line] == \
        [sha[:12] for sha in accepted["commits"]]
    assert ("`LOCK.md`" in "\n".join(accepted_section(body))) == (case is asked_forbidden_file)


def test_a_failing_gate_on_an_accepted_commit_still_stops(flow_repo, gh):
    gh.play(PASS)
    patch = {**AT_FINISH, "gates": {"clean": {"run": "test ! -f broken.txt"}},
             "gate_sets": {"build": ["ok"], "verify": ["clean"], "setup": []}}
    run = bug_run(flow_repo, {FIX_STEP: [BLOCKED, FIXED]}, patch=patch, autopilot=True,
                  edit=no_resolver("build", "verify"))
    assert go(flow_repo, run) == "waiting_human"
    sha = hand(Path(run.state["worktree"]), {"broken.txt": "by hand\n"})
    accept(run, flow_repo.cfg, sha, "me")
    approve(run, FIX_STEP, by="me")
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "fix_attempts_exhausted" and "clean" in run.state["waiting"]["summary"]
    assert flow_repo.events(run, "gate_result")[-1]["gate"] == "clean"
    assert not flow_repo.events(run, "gate_result")[-1]["passed"]
    assert not flow_repo.events(run, "pr_opened") and not gh.did("pr", "create")
    assert run.state["branch"] not in run_git(flow_repo.origin, "branch", "--list")


def test_a_shelved_task_needs_at_most_one_more_approve(flow_repo, capsys):
    flow_repo.configure(BIG)
    run = begin_build(flow_repo, plan_text({1: "none", 2: "none"}))
    attach(flow_repo, run, flow_repo.root)
    first = IMPL.format(n=1)
    flow_repo.script({first: [{"write": {"src/one.py": "one\n"}, **BLOCKED}, {"result": DONE_RESULT}]})
    assert build(flow_repo, run) == ("stopped", True)
    (parked,) = flow_repo.events(run, "step_parked")
    sha = hand(flow_repo.root, {"src/one.py": "one\n"})  # the person commits the work the runner shelved
    capsys.readouterr()
    assert main(["approve", run.id, first, "--by", "me", "--no-continue", "--config", str(flow_repo.cfg.path),
                 "--accept-commits", sha]) == 0
    out = capsys.readouterr().out
    assert "build/build/task-1" in out and parked["shelf"][:12] in out and "shelved work" in out
    approvals, outcome = 1, build(flow_repo, run)
    while outcome[0] == "stopped" and approvals < 2:
        approve(run, run.refresh()["waiting"]["key"], by="me")
        approvals, outcome = approvals + 1, build(flow_repo, run)
    assert outcome[0] == "done"


def test_an_auto_merge_lane_leaves_it_to_a_person(flow_repo, gh):
    gh.play(PASS)
    patch = {**AT_FINISH, "ci": {**AT_FINISH["ci"], "auto_merge": ["bug"]}}
    run = bug_run(flow_repo, {FIX_STEP: [BLOCKED, FIXED]}, patch=patch, autopilot=True, edit=no_resolver("build"))
    assert go(flow_repo, run) == "waiting_human"
    fix_by_hand(flow_repo, run)
    approve(run, FIX_STEP, by="me")
    assert go(flow_repo, run) == "done"
    assert [e["reason"] for e in flow_repo.events(run, "auto_merge_skipped")] == ["human_override"]
    assert not gh.did("pr", "merge")

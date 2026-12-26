"""The `ci` step: wait for GitHub CI, fix what fails, mark the pull request ready, and never merge."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentflow import ci_lane, forge_github
from agentflow.forge_github import GhError
from agentflow.hitl import approve
from agentflow.pipeline import RunOptions, advance, start
from agentflow.run_control import pause

BIN = Path(__file__).resolve().parent / "bin"
URL = "https://github.com/acme/repo/pull/42"
LINK = "https://github.com/acme/repo/actions/runs/111/job/222"
PIPE = {"gate_sets": {"build": ["ok"], "verify": ["ok"], "setup": []},
        "ci": {"poll_s": 0, "appear_min": 0, "timeout_min": 0}}
PATIENT = {**PIPE, "ci": {"poll_s": 0, "appear_min": 1, "timeout_min": 1}}
WATCH = {**PATIENT, "ci": {**PATIENT["ci"], "watch_max_h": 1}}
RED = "build/regression_test"
GOOD_TEST = {"result": {"status": "done", "summary": "red", "signals": {"test_command": "test -f fixed.txt"}}}
FIXED = {"write": {"fixed.txt": "ok\n"}, "result": {"status": "done", "summary": "fixed"}}
FIX = "ship/ci/fix-1"
PASS = {"checks": [{"name": "backend", "state": "SUCCESS", "bucket": "pass", "link": LINK},
                   {"name": "eval", "state": "SKIPPED", "bucket": "skipping", "link": LINK}]}
FAIL = {"checks": [{"name": "backend", "state": "FAILURE", "bucket": "fail", "link": LINK}]}  # `--json` exits 0 here
PENDING = {"checks": [{"name": "backend", "state": "IN_PROGRESS", "bucket": "pending", "link": LINK}], "exit": 8}
NONE = {"stderr": "no checks reported on the 'x' branch", "exit": 1}


class Gh:
    def __init__(self, path: Path, checks: Path) -> None:
        self.path = path
        self.checks = checks

    def play(self, *entries: dict) -> None:
        self.checks.write_text(json.dumps(list(entries)), encoding="utf-8")

    def calls(self) -> list[list[str]]:
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines()]

    def did(self, *argv: str) -> bool:
        return any(call[: len(argv)] == list(argv) for call in self.calls())


@pytest.fixture
def gh(monkeypatch, tmp_path):
    log, checks = tmp_path / "gh.jsonl", tmp_path / "checks.json"
    monkeypatch.setenv("PATH", f"{BIN}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_LOG", str(log))
    monkeypatch.setenv("FAKE_GH_URL", URL)
    monkeypatch.setenv("FAKE_GH_CHECKS", str(checks))
    log.touch()
    return Gh(log, checks)


def go(flow, run) -> str:
    return advance(run, flow.cfg, RunOptions())


def to_ship(flow, patch=PIPE, acts=None):
    """A bug run past `define`, whose next stop or end is the `ci` step."""
    flow.configure(patch, autopilot=True)
    flow.script({RED: [GOOD_TEST], "build/fix": [FIXED], **(acts or {})})
    run = start(flow.cfg, flow.root, "bug", {"task": "đăng nhập lỗi"}, RunOptions())
    assert go(flow, run) == "awaiting_approval"
    approve(run, "define", by="me")
    return run


def change(path: str = "src/ci.py") -> dict:
    return {"write": {path: "x = 1\n"}, "result": {"status": "done", "summary": "sửa lỗi CI"}}


def test_passing_checks_mark_the_pull_request_ready(flow_repo, gh):
    gh.play(PASS)
    run = to_ship(flow_repo)
    assert go(flow_repo, run) == "done"
    assert gh.did("pr", "ready", URL) and gh.did("pr", "edit", URL)
    assert flow_repo.events(run, "pr_marked_ready")[0]["url"] == URL
    assert run.state["ci"] is None


def test_nothing_is_ever_merged(flow_repo, gh):
    gh.play(FAIL, PASS)
    run = to_ship(flow_repo, acts={FIX: [change()]})
    assert go(flow_repo, run) == "done"
    assert not gh.did("pr", "merge") and not any("--auto" in call for call in gh.calls())


def test_only_a_settled_set_of_checks_decides(flow_repo, gh):
    gh.play(NONE, PENDING, PASS)
    run = to_ship(flow_repo, PATIENT)
    assert go(flow_repo, run) == "done"
    assert len([c for c in gh.calls() if c[:2] == ["pr", "checks"]]) == 3


def test_a_failure_still_pending_elsewhere_waits_for_the_rest(flow_repo, gh):
    mixed = {"checks": [*FAIL["checks"], {**PENDING["checks"][0], "name": "e2e"}]}
    gh.play(mixed, PASS)
    run = to_ship(flow_repo, PATIENT)
    assert go(flow_repo, run) == "done"
    assert not flow_repo.events(run, "ci_round")


def test_a_failure_is_fixed_committed_pushed_and_checked_again(flow_repo, gh, git):
    gh.play(FAIL, PASS)
    run = to_ship(flow_repo, acts={FIX: [change()]})
    assert go(flow_repo, run) == "done"
    worktree = Path(run.state["worktree"])
    assert git(worktree, "log", "-1", "--format=%s").strip() == "Fix CI failures"
    assert git(worktree, "rev-parse", "HEAD") == git(flow_repo.origin, "rev-parse", run.state["branch"])
    assert gh.did("run", "view", "--job", "222", "--log-failed")
    assert flow_repo.events(run, "ci_round")[0]["action"] == "fix"
    assert gh.did("pr", "ready", URL)


def test_a_fix_round_outside_the_vuln_lane_runs_no_probe(flow_repo, gh):
    """Only a vuln run probes a CI fix before its push: a bug run with a probe gate configured pushes as before."""
    gh.play(FAIL, PASS)
    run = to_ship(flow_repo, {**PIPE, "vuln": {"probe": "ok"}}, acts={FIX: [change()]})
    assert go(flow_repo, run) == "done"
    assert flow_repo.events(run, "ci_round")[0]["action"] == "fix"
    assert not [e for e in flow_repo.events(run, "expectation_checked") if str(e.get("expect")).startswith("advisory")]
    assert not (run.gate_log_dir("ship/ci") / "probe").exists()


def test_ci_fix_round_names_the_failed_checks(flow_repo, gh):
    two = {"checks": [{"name": "unit", "state": "FAILURE", "bucket": "fail", "link": LINK},
                      {"name": "lint", "state": "FAILURE", "bucket": "fail", "link": LINK}]}
    gh.play(two, PASS)
    run = to_ship(flow_repo, acts={FIX: [change()]})
    assert go(flow_repo, run) == "done"
    ev = flow_repo.events(run, "ci_round")[0]
    assert ev["action"] == "fix" and ev["failed"] == ["lint", "unit"] and "### lint" in ev["tail"]


def test_ci_rerun_round_names_the_failed_checks(flow_repo, gh):
    gh.play(FAIL, PASS)
    run = to_ship(flow_repo)
    assert go(flow_repo, run) == "done"
    ev = flow_repo.events(run, "ci_round")[0]
    assert ev["action"] == "rerun" and ev["failed"] == ["backend"] and "tail" not in ev


def test_the_fix_session_is_told_the_failed_job_on_opus(flow_repo, gh):
    gh.play(FAIL, PASS)
    run = to_ship(flow_repo, acts={FIX: [change()]})
    assert go(flow_repo, run) == "done"
    call = next(c for c in flow_repo.calls() if c["step"] == FIX)
    assert "opus" in call["argv"]


def test_a_session_that_changes_nothing_runs_the_failed_jobs_again(flow_repo, gh):
    gh.play(FAIL, PASS)
    run = to_ship(flow_repo)
    assert go(flow_repo, run) == "done"
    assert gh.did("run", "rerun", "111", "--failed")
    assert flow_repo.events(run, "ci_round")[0]["action"] == "rerun"


def test_a_second_failure_with_no_change_stops_for_a_human(flow_repo, gh):
    gh.play(FAIL)
    run = to_ship(flow_repo)
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "ci_failed"
    assert not gh.did("pr", "ready", URL)


def _target_checks(monkeypatch, conclusion):
    rows = [{"name": "backend", "status": "completed", "conclusion": conclusion, "id": 1,
             "app": {"slug": "github-actions"}}]
    monkeypatch.setattr(forge_github.GitHubForge, "checks_at",
                        lambda self, wt, sha, *, url="": forge_github.CommitChecks(rows, []))


def test_a_red_ci_that_the_target_shares_stops_naming_the_target(flow_repo, gh, monkeypatch):
    """Issue #197: the head holds the target and CI is still red; when the target fails the same check, the stop says so."""
    _target_checks(monkeypatch, "failure")
    gh.play(FAIL)
    run = to_ship(flow_repo)
    assert go(flow_repo, run) == "waiting_human"
    summary = run.state["waiting"]["summary"]
    assert run.state["waiting"]["kind"] == "ci_failed"
    assert f"origin/{flow_repo.cfg.project.fork_from}" in summary and "backend" in summary
    assert "fails the same checks itself" in summary


def test_a_red_ci_with_a_green_target_keeps_the_plain_stop(flow_repo, gh, monkeypatch):
    _target_checks(monkeypatch, "success")
    gh.play(FAIL)
    run = to_ship(flow_repo)
    assert go(flow_repo, run) == "waiting_human"
    assert "fails the same checks itself" not in run.state["waiting"]["summary"]


def test_rounds_run_out_then_a_human_earns_fresh_ones(flow_repo, gh):
    gh.play(FAIL, FAIL, FAIL, FAIL, FAIL, PASS)
    run = to_ship(flow_repo, acts={f"ship/ci/fix-{n}": [change(f"src/ci{n}.py")] for n in (1, 2, 3, 4)})
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "ci_failed"
    assert len(flow_repo.events(run, "ci_round")) == 3  # `ci.fix_rounds`
    assert not gh.did("pr", "ready", URL)
    approve(run, "ship/ci", by="me")
    assert go(flow_repo, run) == "done"
    assert "ship/ci/fix-4" in [c["step"] for c in flow_repo.calls()]  # a fresh round is a new session
    assert gh.did("pr", "ready", URL)


def test_no_checks_at_all_stops(flow_repo, gh):
    gh.play(NONE)
    run = to_ship(flow_repo)
    assert go(flow_repo, run) == "waiting_human"
    assert "no checks" in run.state["waiting"]["summary"]
    assert not flow_repo.events(run, "ci_synced")  # a mergeable pull request with no checks is not synced


def conflicting_while_watched(flow, run, tmp_path, monkeypatch, *, times: int) -> None:
    """GitHub calls the pull request `CONFLICTING` the first `times` looks the `ci` step takes (each time the target
    moves on, so a sync has something to merge), and `MERGEABLE` before the watch and after."""
    from conftest import land_on_origin
    from agentflow.sync_lane import SyncLane

    looks = iter(range(times))

    def mergeable(self, url):
        if not flow.events(run, "ci_watching"):  # `finish`'s own look, before the watch
            return "MERGEABLE"
        n = next(looks, None)
        if n is None:
            return "MERGEABLE"
        land_on_origin(flow, tmp_path, {f"docs/later{n}.md": f"later {n}\n"})
        return "CONFLICTING"

    monkeypatch.setattr(SyncLane, "_mergeable", mergeable)


def test_a_conflicting_pull_request_with_no_checks_is_synced_and_watched_again(flow_repo, gh, git, tmp_path,
                                                                                monkeypatch):
    """GitHub runs no pull-request CI on a branch that cannot merge: the `ci` step brings the target in and pushes,
    and the checks of the merge decide, with no human in between."""
    gh.play(NONE, PASS)
    run = to_ship(flow_repo)
    conflicting_while_watched(flow_repo, run, tmp_path, monkeypatch, times=1)
    assert go(flow_repo, run) == "done"
    (synced,) = flow_repo.events(run, "ci_synced")
    merged = [e for e in flow_repo.events(run, "base_synced") if e["key"] == "ship/ci"]
    assert synced["key"] == "ship/ci" and synced["reason"] == "conflicts" and synced["round"] == 1
    assert merged and synced["sha"] == merged[-1]["sha"]
    assert synced["sha"] == git(flow_repo.origin, "rev-parse", run.state["branch"]).strip()
    assert not flow_repo.events(run, "hitl_raised")
    assert gh.did("pr", "ready", URL)


def test_a_pull_request_that_stays_conflicting_with_no_checks_is_a_humans(flow_repo, gh, tmp_path, monkeypatch):
    from agentflow.sync_lane import DEFAULT_ROUNDS

    gh.play(NONE)
    run = to_ship(flow_repo)
    conflicting_while_watched(flow_repo, run, tmp_path, monkeypatch, times=99)
    assert go(flow_repo, run) == "waiting_human"
    waiting = run.state["waiting"]
    assert waiting["key"] == "ship/ci" and waiting["kind"] == "blocked" and "still conflicts" in waiting["summary"]
    rounds = int(flow_repo.cfg.ci.get("sync_rounds", DEFAULT_ROUNDS))
    assert len(flow_repo.events(run, "ci_synced")) == rounds
    assert not gh.did("pr", "ready", URL)
    gh.play(PASS)
    approve(run, "ship/ci", by="me")
    monkeypatch.setattr("agentflow.sync_lane.SyncLane._mergeable", lambda self, url: "MERGEABLE")
    assert go(flow_repo, run) == "done" and gh.did("pr", "ready", URL)


def test_a_red_ci_on_a_moved_target_is_synced_before_any_fix_round(flow_repo, gh, git, tmp_path, monkeypatch):
    """Issue #197: the target moved on while CI ran and the checks came back red. The red may be the target's own
    (or fixed there since), so the `ci` step merges the target in and watches the new head (`ci_synced`,
    `base_moved`) before it spends a fix session or a rerun on the branch."""
    from conftest import land_on_origin

    gh.play(FAIL, PASS)
    run = to_ship(flow_repo, acts={FIX: [change()]})
    real, state = forge_github.pr_checks, {"n": 0}

    def moved(worktree, url):
        state["n"] += 1
        if state["n"] == 1:  # the target moves on while the first checks run
            land_on_origin(flow_repo, tmp_path, {"docs/later.md": "later\n"})
        return real(worktree, url)

    monkeypatch.setattr("agentflow.forge_github.pr_checks", moved)
    assert go(flow_repo, run) == "done"
    (synced,) = flow_repo.events(run, "ci_synced")
    assert synced["key"] == "ship/ci" and synced["reason"] == "base_moved"
    assert synced["sha"] == git(flow_repo.origin, "rev-parse", run.state["branch"]).strip()
    assert not flow_repo.events(run, "ci_round")
    assert FIX not in [c["step"] for c in flow_repo.calls()]
    assert gh.did("pr", "ready", URL)


def test_checks_that_never_settle_stop(flow_repo, gh):
    gh.play(PENDING)
    run = to_ship(flow_repo)
    assert go(flow_repo, run) == "waiting_human"
    assert "did not settle" in run.state["waiting"]["summary"]


def test_a_pause_ends_the_wait_and_a_resume_picks_it_up(flow_repo, gh, monkeypatch):
    gh.play(PENDING, PASS)
    run = to_ship(flow_repo, PATIENT)
    real = forge_github.pr_checks
    state = {"n": 0}

    def once(worktree, url):
        state["n"] += 1
        if state["n"] == 1:
            pause(run, "me")
        return real(worktree, url)

    monkeypatch.setattr("agentflow.forge_github.pr_checks", once)
    assert go(flow_repo, run) == "paused"
    assert not gh.did("pr", "ready", URL)
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    assert gh.did("pr", "ready", URL)


def test_ci_cannot_be_fixed_by_editing_ci(flow_repo, gh):
    gh.play(FAIL)
    run = to_ship(flow_repo, acts={FIX: [change(".github/workflows/ci.yml")]})
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "guard_violation"
    assert ".github/workflows/ci.yml" in run.state["waiting"]["summary"]
    assert not gh.did("pr", "ready", URL)


def test_a_failed_ready_call_stops_rather_than_finishing(flow_repo, gh, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo)

    def refuse(worktree, url):
        raise GhError("not allowed")

    monkeypatch.setattr("agentflow.forge_github.mark_pr_ready", refuse)
    assert go(flow_repo, run) == "waiting_human"
    assert "could not be marked ready" in run.state["waiting"]["summary"]


def test_only_define_and_plan_ask_and_the_run_ends_with_a_ready_pr(flow_repo, gh):
    spec, plan = "docs/specs/SPEC-demo.md", "docs/plans/2026-10-29-demo.md"
    gh.play(FAIL, PASS)
    flow_repo.configure(PIPE, autopilot=True)
    flow_repo.script({
        "define/draft": [{"write": {spec: "# Spec: `demo`\n\n**Status: approved** 2026-10-01\n\n## Open Questions\n\nNone for this module.\n"},
                          "result": {"status": "done", "summary": "drafted"}}],
        "plan/plan": [{"write": {plan: "# Plan: demo\n\n### Task 1: One\n\n**Depends on:** none\n\n- [ ] **Step 1: Do it**\n"},
                       "result": {"status": "done", "summary": "planned"}}],
        FIX: [change()],
    })
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions())
    asked = []
    status = go(flow_repo, run)
    while status == "awaiting_approval":
        asked.append(run.state["waiting"]["phase"])
        approve(run, asked[-1], by="me")
        status = go(flow_repo, run)
    assert status == "done", run.state["waiting"]
    assert asked == ["define", "plan"]
    assert [e["kind"] for e in flow_repo.events(run, "hitl_raised")] == []
    assert gh.did("pr", "ready", URL) and not gh.did("pr", "merge")


def test_the_pull_request_body_is_the_audit_trail(flow_repo, gh):
    question = {"id": "q1", "question": "Lưu bao lâu?", "evidence": [], "kind": "other",
                "options": [{"key": "A", "label": "1 giờ", "recommended": True}]}
    minor = {"severity": "minor", "file": "src/one.py", "line": 9, "text": "đổi tên biến"}
    blocking = {"severity": "blocking", "file": "src/one.py", "line": 3, "text": "Thiếu kiểm tra quyền"}
    gh.play(FAIL, PASS)
    run = to_ship(flow_repo, acts={
        RED: [{"result": {"status": "blocked", "summary": "kẹt"}}, GOOD_TEST],
        f"{RED}/resolve-1": [{"result": {"status": "done", "summary": "đã tìm ra nguyên nhân"}}],
        "build/fix": [{"result": {"status": "needs_human", "summary": "hỏi", "questions": [question]}}, FIXED],
        "review/branch_review": [{"result": {"status": "done", "summary": "x", "findings": [blocking]}},
                                 {"result": {"status": "done", "summary": "y", "findings": [minor]}}],
        FIX: [change()],
    })
    assert go(flow_repo, run) == "done"
    body = (run.dir / "pr.md").read_text(encoding="utf-8")
    assert "Lưu bao lâu? → 1 giờ" in body
    assert "đã tìm ra nguyên nhân" in body
    assert "round 1 (the runner)" in body and "Thiếu kiểm tra quyền" in body
    assert "fixed and pushed" in body
    assert "src/one.py:9: đổi tên biến" in body
    edits = [c for c in gh.calls() if c[:2] == ["pr", "edit"]]
    assert edits and edits[-1][edits[-1].index("--body-file") + 1] == str(run.dir / "pr.md")  # the final body, not the draft's


def test_the_refreshed_body_keeps_the_issue_line(flow_repo, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_ISSUE", json.dumps({"title": "Login breaks", "body": "b", "url": "u", "labels": []}))
    gh.play(PASS)
    flow_repo.configure(PIPE, autopilot=True)
    flow_repo.script({RED: [GOOD_TEST], "build/fix": [FIXED]})
    run = start(flow_repo.cfg, flow_repo.root, "bug", {"issue": "7"}, RunOptions())
    assert go(flow_repo, run) == "awaiting_approval"
    approve(run, "define", by="me")
    assert go(flow_repo, run) == "done"
    assert (run.dir / "pr.md").read_text(encoding="utf-8").split("\n\n")[1] == "Closes #7"
    assert gh.did("pr", "edit", URL) and gh.did("pr", "ready", URL)


def test_a_link_that_failed_at_finish_is_tried_again_each_ci_round_until_it_holds(flow_repo, gh, monkeypatch):
    """The PR must land in the issue's Development section: a failed link is retried while the run waits on CI."""
    from agentflow import issue_link_lane, issue_status

    monkeypatch.setenv("FAKE_GH_ISSUE", json.dumps({"title": "Login breaks", "body": "b", "url": "u", "labels": [],
                                                    "id": "I_fake7"}))
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "api graphql")  # GitHub refuses the link at `finish` and on round 1
    tries: list[int] = []

    def link(run, cfg=None):
        finished = any(e["type"] == "step_finished" and e["key"].endswith("/finish") for e in run.events.read())
        if finished:  # `finish` links through the same name; only the `ci` step's tries are counted
            tries.append(len(tries))
            if len(tries) == 2:
                monkeypatch.delenv("FAKE_GH_FAIL_ON")
        issue_status.link(run, cfg)

    monkeypatch.setattr(issue_link_lane, "link", link)
    gh.play(FAIL, PASS)
    flow_repo.configure(AT_FINISH, autopilot=True)
    flow_repo.script({RED: [GOOD_TEST], "build/fix": [FIXED]})
    run = start(flow_repo.cfg, flow_repo.root, "bug", {"issue": "7"}, RunOptions())
    assert go(flow_repo, run) == "awaiting_approval"
    approve(run, "define", by="me")
    assert go(flow_repo, run) == "done"
    assert len(tries) == 2  # the start of the ci step, then the second round
    assert [e["action"] for e in flow_repo.events(run, "issue_status_failed")] == ["link", "link"]
    assert [(e["issue"], e["how"]) for e in flow_repo.events(run, "issue_linked")] == [("7", "api")]
    ready = next(i for i, c in enumerate(gh.calls()) if c[:2] == ["pr", "ready"])
    mutations = [i for i, c in enumerate(gh.calls()) if c[:2] == ["api", "graphql"]]
    assert mutations[-1] < ready


# --------------------------------------------------------------------------- CI still pending is watched, not a stop


@pytest.fixture
def clock(monkeypatch):
    """`ci_lane`'s clock, 60 s on at every reading (`monotonic` and `time` apart) and no sleeping; the global
    `time` module is untouched."""
    marks = {"monotonic": 0.0, "time": time.time()}

    def reader(name: str):
        def read() -> float:
            marks[name] += 60
            return marks[name]
        return read

    monkeypatch.setattr(ci_lane, "time", SimpleNamespace(monotonic=reader("monotonic"), time=reader("time"),
                                                         sleep=lambda seconds: None))
    return marks


@pytest.fixture
def notified(monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr("agentflow.hitl.notify", lambda cfg, title, message, run=None: seen.append(message))
    return seen


def watching(timeout_min: float = 1, watch_max_h: float = 1) -> dict:
    return {**WATCH, "ci": {**WATCH["ci"], "timeout_min": timeout_min, "watch_max_h": watch_max_h}}


def test_pending_checks_past_the_timeout_are_watched(flow_repo, gh, clock, notified):
    gh.play(PENDING, PENDING, PENDING, PASS)
    run = to_ship(flow_repo, WATCH)
    assert go(flow_repo, run) == "done"
    assert gh.did("pr", "ready", URL)
    held = flow_repo.events(run, "run_held")
    assert [e["reason"] for e in held] == ["ci_pending"] and held[0]["key"] == "ship/ci"
    assert len(flow_repo.events(run, "run_hold_ended")) == 1
    assert not flow_repo.events(run, "hitl_raised")
    assert len([m for m in notified if "needs nothing from you" in m]) == 1
    assert run.state["hold"] is None


def test_a_gh_error_or_no_checks_during_the_watch_keeps_watching(flow_repo, gh, clock):
    gh.play(PENDING, PENDING, {"stderr": "HTTP 502", "exit": 1}, NONE, PASS)
    run = to_ship(flow_repo, WATCH)
    assert go(flow_repo, run) == "done"
    assert not flow_repo.events(run, "hitl_raised")
    assert len(flow_repo.events(run, "run_held")) == 1 and len(flow_repo.events(run, "run_hold_ended")) == 1


def test_the_watch_gives_up_after_watch_max_h(flow_repo, gh, clock):
    gh.play(PENDING)
    run = to_ship(flow_repo, watching(timeout_min=1, watch_max_h=0.05))  # 3 minutes of watching
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "ci_failed"
    assert "of watching" in run.state["waiting"]["summary"]
    assert len(flow_repo.events(run, "run_held")) == 1 and len(flow_repo.events(run, "run_hold_ended")) == 1
    types = [e["type"] for e in run.events.read()]
    assert types.index("run_hold_ended") < types.index("hitl_raised")
    assert run.state["hold"] is None


def test_no_checks_forever_during_the_watch_gives_up(flow_repo, gh, clock):
    gh.play(PENDING, NONE)
    run = to_ship(flow_repo, watching(timeout_min=1, watch_max_h=0.05))
    assert go(flow_repo, run) == "waiting_human"
    assert "of watching" in run.state["waiting"]["summary"]
    assert len(flow_repo.events(run, "run_hold_ended")) == 1


def test_an_exception_during_the_watch_ends_the_hold(flow_repo, gh, clock, monkeypatch):
    gh.play(PENDING)
    run = to_ship(flow_repo, WATCH)
    real = forge_github.pr_checks
    calls = {"n": 0}

    def third_fails(worktree, url):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("boom")
        return real(worktree, url)

    monkeypatch.setattr("agentflow.forge_github.pr_checks", third_fails)
    with pytest.raises(RuntimeError, match="boom"):
        go(flow_repo, run)
    assert len(flow_repo.events(run, "run_hold_ended")) == 1
    run.refresh()
    assert run.state["hold"] is None


def test_a_pause_ends_the_ci_watch(flow_repo, gh, clock, monkeypatch):
    gh.play(PENDING, PENDING, PENDING, PASS)
    run = to_ship(flow_repo, WATCH)
    real = forge_github.pr_checks
    state = {"n": 0}

    def third(worktree, url):
        state["n"] += 1
        if state["n"] == 3:
            pause(run, "me")
        return real(worktree, url)

    monkeypatch.setattr("agentflow.forge_github.pr_checks", third)
    assert go(flow_repo, run) == "paused"
    assert len(flow_repo.events(run, "run_held")) == 1 and len(flow_repo.events(run, "run_hold_ended")) == 1
    assert not gh.did("pr", "ready", URL)
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    assert gh.did("pr", "ready", URL)


def test_the_watch_off_stops_as_today(flow_repo, gh):
    gh.play(PENDING)
    run = to_ship(flow_repo)
    assert "watch_max_h" not in flow_repo.cfg.ci  # the fixture pack writes its own `ci` without it: the watch is off
    assert go(flow_repo, run) == "waiting_human"
    summary = run.state["waiting"]["summary"]
    assert "did not settle" in summary and "of watching" not in summary
    assert not flow_repo.events(run, "run_held")


def test_a_gh_error_at_the_timeout_with_the_watch_off_stops_as_today(flow_repo, gh):
    gh.play({"stderr": "HTTP 502", "exit": 1})
    run = to_ship(flow_repo)
    assert go(flow_repo, run) == "waiting_human"
    assert "HTTP 502" in run.state["waiting"]["summary"] and not flow_repo.events(run, "run_held")


# --------------------------------------------------------------------------- the early draft pull request (`ci.early_pr_after`)

EARLY = {**PIPE, "ci": {**PIPE["ci"], "early_pr_after": "verify"}}
AT_FINISH = {**PIPE, "ci": {**PIPE["ci"], "early_pr_after": ""}}  # the pack keeps the draft PR for `finish`
EARLY_KEY = "verify/early_pr"
REVIEW = "review/branch_review"


def origin_hook(flow, name: str, body: str) -> None:
    """A server-side hook in the fixture's bare `origin` (`--no-verify` skips only the pusher's own hooks)."""
    hook = flow.origin / "hooks" / name
    hook.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    hook.chmod(0o755)


def count_pushes(flow, run) -> Path:
    """Each push to `origin` appends how many events the run had logged by then."""
    log = flow.origin.parent / "pushes.log"
    origin_hook(flow, "post-receive", f"wc -l < '{run.dir / 'events.jsonl'}' >> '{log}'")
    return log


def position(run, etype: str, **fields) -> int:
    """The 1-based line of the first `etype` event whose fields match."""
    for index, event in enumerate(run.events.read(), 1):
        if event["type"] == etype and all(event.get(k) == v for k, v in fields.items()):
            return index
    raise AssertionError(f"no {etype} {fields}")


def test_the_draft_pr_opens_when_verify_is_approved(flow_repo, gh):
    from agentflow.feature_lane import render_pr_body

    gh.play(PASS)
    run = to_ship(flow_repo, EARLY)
    assert go(flow_repo, run) == "done"
    opened = flow_repo.events(run, "pr_opened")
    assert len(opened) == 1 and opened[0]["early"] is True
    assert opened[0]["key"] == EARLY_KEY and opened[0]["url"] == URL
    assert position(run, "phase_approved", phase="verify") < position(run, "pr_opened")
    assert position(run, "pr_opened") < position(run, "agent_started", step=REVIEW)
    create = [c for c in gh.calls() if c[:2] == ["pr", "create"]]
    assert len(create) == 1 and "--draft" in create[0]
    assert render_pr_body(run, early=True).splitlines()[0] == (
        "Early draft: review is still running. The runner audits conformance and updates this description before it "
        "marks the pull request ready.")
    assert not render_pr_body(run).startswith("Early draft")


def test_default_pack_opens_draft_after_verify(flow_repo, gh):
    gh.play(PASS)
    assert "early_pr_after" not in PIPE["ci"]  # the pack says nothing: the engine's default applies
    run = to_ship(flow_repo, PIPE)
    assert go(flow_repo, run) == "done"
    (opened,) = flow_repo.events(run, "pr_opened")
    assert opened["early"] is True and opened["key"] == EARLY_KEY
    assert position(run, "phase_approved", phase="verify") < position(run, "pr_opened") < position(
        run, "agent_started", step=REVIEW)
    assert [c for c in gh.calls() if c[:2] == ["pr", "create"]][0].count("--draft") == 1


def test_finish_updates_the_early_pr_instead_of_opening_one(flow_repo, gh, git, tmp_path):
    from conftest import land_on_origin

    gh.play(PASS)
    run = to_ship(flow_repo, EARLY)
    land_on_origin(flow_repo, tmp_path, {"docs/landed.md": "landed\n"})  # `finish` merges it: a new commit to push
    pushes = count_pushes(flow_repo, run)
    assert go(flow_repo, run) == "done"
    calls = gh.calls()
    before_ci = calls[: next(i for i, c in enumerate(calls) if c[:2] == ["pr", "checks"])]
    assert len([c for c in calls if c[:2] == ["pr", "create"]]) == 1
    edits = [c for c in before_ci if c[:2] == ["pr", "edit"]]  # the `ci` step's own edit comes after its checks
    assert len(edits) == 1 and edits[0][2] == URL and "--body-file" in edits[0]
    counts = [int(line) for line in pushes.read_text(encoding="utf-8").split()]
    assert len(counts) == 2  # the early push and the push at `finish`
    assert counts[0] < position(run, "conformance_checked") <= counts[1]
    updated = flow_repo.events(run, "pr_updated")
    assert len(updated) == 1 and updated[0]["key"] == "ship/finish" and updated[0]["url"] == URL
    worktree = Path(run.state["worktree"])
    pushed = git(flow_repo.origin, "rev-parse", run.state["branch"]).strip()
    assert updated[0]["sha"] == git(worktree, "rev-parse", "HEAD").strip() == pushed
    assert flow_repo.events(run, "base_synced")  # the merge `finish` brought in is on the updated pull request
    assert len(flow_repo.events(run, "pr_opened")) == 1
    assert run.state["steps"]["ship/finish"]["status"] == "done"
    executor = flow_repo.executor(run)  # `finish` again, as a resume would: its own `pr_updated` says it is done
    ship = flow_repo.cfg.phases["ship"]
    finish = next(step for step in ship.steps if step.type == "finish")
    assert executor.run_finish(ship, finish, "ship/finish") == "done"
    assert len([c for c in gh.calls() if c[:2] in (["pr", "create"], ["pr", "edit"])]) == 3  # create + 2 edits, as before
    assert len(pushes.read_text(encoding="utf-8").split()) == 2


def test_no_early_pr_for_a_run_that_stops_before_finish(flow_repo, gh):
    flow_repo.configure(EARLY, autopilot=True)
    flow_repo.script({RED: [GOOD_TEST], "build/fix": [FIXED]})
    run = start(flow_repo.cfg, flow_repo.root, "bug", {"task": "x"}, RunOptions(to_phase="verify"))
    assert go(flow_repo, run) == "awaiting_approval"
    approve(run, "define", by="me")
    go(flow_repo, run)
    assert run.state["phases"]["verify"]["status"] == "approved"
    assert not flow_repo.events(run, "pr_opened") and not flow_repo.events(run, "early_pr_failed")
    assert not gh.did("pr", "create")


@pytest.mark.parametrize("down", ["gh", "push"])
def test_a_failed_early_pr_never_stops_the_run(flow_repo, gh, monkeypatch, down):
    if down == "gh":
        monkeypatch.setenv("FAKE_GH_FAIL_ONCE", "pr create")
    else:
        marker = flow_repo.origin.parent / "refused"
        origin_hook(flow_repo, "pre-receive",
                    f"if [ ! -e '{marker}' ]; then touch '{marker}'; echo 'remote down' >&2; exit 1; fi")
    gh.play(PASS)
    run = to_ship(flow_repo, EARLY)
    assert go(flow_repo, run) == "done"
    failed = flow_repo.events(run, "early_pr_failed")
    assert len(failed) == 1 and failed[0]["phase"] == "verify"
    assert ("failing once" if down == "gh" else "remote down") in failed[0]["reason"]
    assert "\n" not in failed[0]["reason"]
    assert not flow_repo.events(run, "hitl_raised")
    opened = flow_repo.events(run, "pr_opened")
    assert len(opened) == 1 and opened[0]["key"] == "ship/finish" and "early" not in opened[0]
    assert position(run, "early_pr_failed") < position(run, "agent_started", step=REVIEW)
    assert not flow_repo.events(run, "pr_updated")
    assert gh.did("pr", "ready", URL)


def test_ci_watches_the_early_pr(flow_repo, gh):
    gh.play(PASS)
    run = to_ship(flow_repo, EARLY)
    assert go(flow_repo, run) == "done"
    (opened,) = flow_repo.events(run, "pr_opened")
    assert opened["early"] is True
    assert [e["url"] for e in flow_repo.events(run, "ci_watching")] == [opened["url"]]
    assert flow_repo.events(run, "pr_marked_ready")[0]["url"] == opened["url"]


def test_no_early_pr_when_the_key_is_empty(flow_repo, gh):
    gh.play(PASS)
    run = to_ship(flow_repo, {**PIPE, "ci": {**PIPE["ci"], "early_pr_after": ""}})
    pushes = count_pushes(flow_repo, run)
    assert go(flow_repo, run) == "done"
    (opened,) = flow_repo.events(run, "pr_opened")
    assert opened["key"] == "ship/finish" and "early" not in opened
    assert not flow_repo.events(run, "pr_updated") and not flow_repo.events(run, "early_pr_failed")
    assert len(pushes.read_text(encoding="utf-8").split()) == 1


def test_dry_run_shows_the_early_pr(flow_repo, capsys):
    from agentflow.flow import main

    line = "  ⇪ early draft PR: git push origin <branch>; gh pr create --draft"
    flow_repo.configure(EARLY, autopilot=True)
    assert main(["run", "bug", "--task", "x", "--dry-run", "--config", str(flow_repo.cfg.path)]) == 0
    out = capsys.readouterr().out
    assert out.count(line) == 1
    assert out.index("verify/verify") < out.index(line) < out.index("\nreview:")
    flow_repo.configure(AT_FINISH, autopilot=True)
    assert main(["run", "bug", "--task", "x", "--dry-run", "--config", str(flow_repo.cfg.path)]) == 0
    assert "early draft PR" not in capsys.readouterr().out


def skip_finish(data: dict) -> None:
    """A pack whose `finish` does not run (a `when:` that never holds here) while its `ci` step still does."""
    next(step for step in data["phases"]["ship"]["steps"] if step.get("type") == "finish")["when"] = "refine_round"


def head_reads(gh) -> list[list[str]]:
    return [c for c in gh.calls() if c[:2] == ["pr", "view"] and "headRefOid" in c]


def test_ci_never_takes_an_early_pr_that_finish_did_not_update(flow_repo, gh):
    gh.play(PASS)
    flow_repo.configure(EARLY, autopilot=True, edit=skip_finish)
    flow_repo.script({RED: [GOOD_TEST], "build/fix": [FIXED]})
    run = start(flow_repo.cfg, flow_repo.root, "bug", {"task": "x"}, RunOptions())
    assert go(flow_repo, run) == "awaiting_approval"
    approve(run, "define", by="me")
    assert go(flow_repo, run) == "waiting_human"
    assert flow_repo.events(run, "pr_opened")[0]["early"] is True and not flow_repo.events(run, "pr_updated")
    waiting = run.state["waiting"]
    assert waiting["key"] == "ship/ci" and "`finish` has not opened one" in waiting["summary"]
    assert not gh.did("pr", "ready") and not gh.did("pr", "checks") and not flow_repo.events(run, "pr_marked_ready")


def test_a_stale_head_with_green_checks_is_never_a_pass(flow_repo, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_HEAD", "0" * 40)  # GitHub still shows the early push
    gh.play(PASS)
    run = to_ship(flow_repo, EARLY)
    assert go(flow_repo, run) == "waiting_human"
    waiting = run.state["waiting"]
    assert waiting["key"] == "ship/ci" and "0000000000" in waiting["summary"]
    assert flow_repo.events(run, "pr_updated")[0]["sha"][:12] in waiting["summary"]
    assert head_reads(gh) and not gh.did("pr", "checks")  # a stale head's checks are not read at all
    assert not gh.did("pr", "ready") and not flow_repo.events(run, "pr_marked_ready")


def test_a_head_that_only_merged_the_target_in_is_read_and_marked_ready(flow_repo, gh, tmp_path, monkeypatch, git):
    """#205: GitHub's "Update branch" puts a merge of the target on top of the runner's push. That head descends
    from the pushed sha and adds no foreign commit of its own, so its green checks count; it is not stale forever."""
    from conftest import land_on_origin

    moved: list[str] = []
    real_wait = ci_lane.CILane._wait

    def update_branch_then_wait(self, key, url):
        if not moved:  # once, before the first poll: someone presses "Update branch" on the PR
            branch = self.run.state["branch"]
            land_on_origin(flow_repo, tmp_path, {"docs/later.md": "later\n"}, fetch=False)
            clone = tmp_path / "updater"
            git(tmp_path, "clone", "-q", str(flow_repo.origin), str(clone))
            for name, value in (("user.name", "GitHub"), ("user.email", "noreply@example.com"),
                                ("commit.gpgsign", "false")):
                git(clone, "config", name, value)
            git(clone, "checkout", "-q", branch)
            git(clone, "merge", "-q", "--no-ff", "-m", "Merge branch 'main' into " + branch,
                "origin/" + flow_repo.cfg.project.fork_from)
            git(clone, "push", "-q", "origin", branch)
            moved.append(git(clone, "rev-parse", "HEAD").strip())
        return real_wait(self, key, url)

    monkeypatch.setattr(ci_lane.CILane, "_wait", update_branch_then_wait)
    gh.play(PASS)
    run = to_ship(flow_repo, EARLY)
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    (head,) = moved
    assert head != flow_repo.events(run, "pr_updated")[-1]["sha"]  # GitHub's head really is past the pushed sha
    assert head_reads(gh) and gh.did("pr", "checks") and gh.did("pr", "ready", URL)
    assert flow_repo.events(run, "pr_marked_ready")[0]["url"] == URL


def test_a_matching_head_with_green_checks_is_marked_ready(flow_repo, gh):
    gh.play(PASS)
    run = to_ship(flow_repo, EARLY)
    assert go(flow_repo, run) == "done"
    assert head_reads(gh) and gh.did("pr", "ready", URL)


def test_without_an_early_pr_the_head_is_never_read(flow_repo, gh):
    gh.play(PASS)
    run = to_ship(flow_repo, AT_FINISH)
    assert go(flow_repo, run) == "done"
    assert not head_reads(gh) and gh.did("pr", "ready", URL)


def test_a_failing_pr_body_is_an_early_pr_failure_with_no_push(flow_repo, gh, monkeypatch):
    from agentflow import feature_lane

    real = feature_lane.render_pr_body

    def render(run, plan=None, *, early=False, cfg=None):
        if early:
            raise ValueError("body broke\nsecond line")
        return real(run, plan, early=early, cfg=cfg)

    monkeypatch.setattr(feature_lane, "render_pr_body", render)
    gh.play(PASS)
    run = to_ship(flow_repo, EARLY)
    pushes = count_pushes(flow_repo, run)
    assert go(flow_repo, run) == "done"
    (failed,) = flow_repo.events(run, "early_pr_failed")
    assert failed["reason"] == "body broke second line"
    counts = [int(line) for line in pushes.read_text(encoding="utf-8").split()]
    assert len(counts) == 1 and counts[0] > position(run, "early_pr_failed")  # only `finish` pushed
    assert flow_repo.events(run, "pr_opened")[0]["key"] == "ship/finish"


def remerge_after_finish(flow, run, tmp_path, monkeypatch, *, head_stays: bool = False) -> None:
    """GitHub calls the updated early PR conflicting once, while the target moves: `confirm_mergeable` merges it
    again and pushes. `head_stays`: GitHub keeps showing the commit `finish` pushed."""
    from conftest import land_on_origin
    from agentflow.sync_lane import SyncLane

    verdicts = iter(["CONFLICTING", "MERGEABLE"])

    def mergeable(self, url):
        verdict = next(verdicts, "MERGEABLE")
        if verdict == "CONFLICTING":
            land_on_origin(flow, tmp_path, {"docs/later.md": "later\n"})
            if head_stays:
                monkeypatch.setenv("FAKE_GH_HEAD", flow.events(run, "pr_updated")[-1]["sha"])
        return verdict

    monkeypatch.setattr(SyncLane, "_mergeable", mergeable)


def test_ci_follows_the_re_merge_push_of_an_early_pr(flow_repo, gh, tmp_path, monkeypatch, git):
    gh.play(PASS)
    run = to_ship(flow_repo, EARLY)
    remerge_after_finish(flow_repo, run, tmp_path, monkeypatch)
    assert go(flow_repo, run) == "done"
    updated, again = flow_repo.events(run, "pr_updated")[0], flow_repo.events(run, "base_synced")[-1]
    assert again["seq"] > updated["seq"] and again["sha"] != updated["sha"]
    assert again["sha"] == git(flow_repo.origin, "rev-parse", run.state["branch"]).strip()
    assert head_reads(gh) and gh.did("pr", "ready", URL)


def test_a_head_left_behind_the_re_merge_is_never_a_pass(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(PASS)
    run = to_ship(flow_repo, EARLY)
    remerge_after_finish(flow_repo, run, tmp_path, monkeypatch, head_stays=True)
    assert go(flow_repo, run) == "waiting_human"
    waiting = run.state["waiting"]
    assert waiting["key"] == "ship/ci" and flow_repo.events(run, "base_synced")[-1]["sha"][:12] in waiting["summary"]
    assert not gh.did("pr", "checks") and not gh.did("pr", "ready")


def test_an_early_pr_with_no_pushed_sha_is_stale(flow_repo, gh):
    flow_repo.configure(EARLY)
    executor = flow_repo.executor()
    executor._early = True
    assert "no pushed commit" in executor._stale_head(URL)
    assert not head_reads(gh)  # nothing to compare with: GitHub is not even asked

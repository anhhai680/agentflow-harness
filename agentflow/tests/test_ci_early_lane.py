"""A CI fix starts while other checks still run (issue-306, part 6): one push is still one round."""

from __future__ import annotations

from pathlib import Path

import pytest

import test_ci
from agentflow import ci_lane
from agentflow.hitl import approve
from conftest import land_on_origin
from test_ci import FIX, LINK, PASS, PATIENT, URL, change, count_pushes, go, to_ship

gh, clock = test_ci.gh, test_ci.clock  # the fixtures
FIX2, FIX3 = "ship/ci/fix-2", "ship/ci/fix-3"
STATES = {"fail": "FAILURE", "pending": "IN_PROGRESS", "pass": "SUCCESS", "cancel": "CANCELLED"}


@pytest.fixture(autouse=True)
def job_log(monkeypatch):
    monkeypatch.setenv("FAKE_GH_JOB_LOG", "boom\n")


def checks(**buckets: str) -> dict:
    return {"checks": [{"name": n, "state": STATES[b], "bucket": b, "link": LINK} for n, b in buckets.items()]}


MIXED = checks(unit="fail", e2e="pending")
BOTH = checks(unit="fail", e2e="fail")
E2E = checks(unit="pass", e2e="fail")


def sessions(flow, run) -> list[str]:
    return [c["step"] for c in flow.calls() if c["step"].startswith("ship/ci/fix-")]


def rounds(flow, run) -> list[tuple]:
    return [(e["action"], e["failed"], e["early"]) for e in flow.events(run, "ci_round")]


def handed(flow, run) -> list[tuple]:
    return [(e["session"], e["names"], e["early"]) for e in flow.events(run, "ci_handed")]


def test_a_fix_starts_while_others_run(flow_repo, gh, git):
    gh.play(MIXED, MIXED, PASS)
    run = to_ship(flow_repo, PATIENT, acts={FIX: [change()]})
    pushes = count_pushes(flow_repo, run)
    assert go(flow_repo, run) == "done"
    assert sessions(flow_repo, run) == [FIX]
    assert rounds(flow_repo, run) == [("fix", ["unit"], True)]
    assert handed(flow_repo, run) == [(FIX, ["unit"], True)]
    [started] = flow_repo.events(run, "ci_handed")
    worktree = Path(run.state["worktree"])
    assert started["head"] == git(worktree, "rev-parse", "HEAD~1").strip()  # the head before its session
    assert len(pushes.read_text().splitlines()) == 2  # `finish`'s, then the fix


def test_the_report_uses_the_log_read_while_others_run(flow_repo, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "run view")  # `gh` refuses while the workflow run is still going
    gh.play(MIXED, MIXED, PASS)
    run = to_ship(flow_repo, PATIENT, acts={FIX: [change()]})
    assert go(flow_repo, run) == "done"
    [done] = flow_repo.events(run, "ci_round")
    assert "### unit (job 222)" in done["tail"] and "boom" in done["tail"]
    assert (run.gate_log_dir("ship/ci") / "ci-222.log").read_text(encoding="utf-8") == "boom\n"


def test_a_coloured_log_still_starts_the_fix_early(flow_repo, gh, monkeypatch):
    """issue-337: `gh api` refuses a log with terminal colour codes unless it is told to allow them."""
    monkeypatch.setenv("FAKE_GH_JOB_LOG", "\x1b[31mboom\x1b[0m\n")
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "run view")  # `gh` refuses while the workflow run is still going
    gh.play(MIXED, MIXED, PASS)
    run = to_ship(flow_repo, PATIENT, acts={FIX: [change()]})
    assert go(flow_repo, run) == "done"
    assert handed(flow_repo, run) == [(FIX, ["unit"], True)]
    assert (run.gate_log_dir("ship/ci") / "ci-222.log").read_text(encoding="utf-8") == "boom\n"


def test_a_second_failure_meanwhile_joins_the_push(flow_repo, gh):
    gh.play(MIXED, BOTH, PASS)
    run = to_ship(flow_repo, PATIENT, acts={FIX: [change()], FIX2: [change("src/b.py")]})
    pushes = count_pushes(flow_repo, run)
    assert go(flow_repo, run) == "done"
    assert handed(flow_repo, run) == [(FIX, ["unit"], True), (FIX2, ["e2e"], True)]
    assert rounds(flow_repo, run) == [("fix", ["e2e", "unit"], True)]
    assert len(pushes.read_text().splitlines()) == 2
    [done] = flow_repo.events(run, "ci_round")
    assert "### unit" in done["tail"] and "### e2e" in done["tail"]


def test_a_failure_after_the_push_is_the_next_round(flow_repo, gh):
    gh.play(MIXED, MIXED, E2E, PASS)
    run = to_ship(flow_repo, PATIENT, acts={FIX: [change()], FIX2: [change("src/b.py")]})
    assert go(flow_repo, run) == "done"
    assert rounds(flow_repo, run) == [("fix", ["unit"], True), ("fix", ["e2e"], False)]


def test_a_session_that_changes_nothing_gets_the_next_failure_in_the_same_round(flow_repo, gh):
    gh.play(MIXED, BOTH, BOTH, PASS)
    run = to_ship(flow_repo, PATIENT)
    assert go(flow_repo, run) == "done"
    assert handed(flow_repo, run) == [(FIX, ["unit"], True), (FIX2, ["e2e"], True)]
    assert rounds(flow_repo, run) == [("rerun", ["e2e", "unit"], True)]
    assert gh.did("run", "rerun", "111", "--failed")


def test_a_session_that_changes_nothing_waits_for_the_rest(flow_repo, gh):
    gh.play(MIXED, checks(unit="fail", e2e="pending"), checks(unit="fail", e2e="pass"), PASS)
    run = to_ship(flow_repo, PATIENT)
    assert go(flow_repo, run) == "done"
    assert sessions(flow_repo, run) == [FIX]
    assert rounds(flow_repo, run) == [("rerun", ["unit"], True)]
    reads = [c for c in gh.calls() if c[:2] == ["pr", "checks"]]
    assert len(reads) == 4  # the early read, two until every check settled, one after the rerun


def test_a_failed_check_that_passes_meanwhile_and_fails_again_is_rerun_not_handed_twice(flow_repo, gh):
    gh.play(MIXED, PASS, checks(unit="fail", e2e="pass"), PASS)
    run = to_ship(flow_repo, PATIENT)
    assert go(flow_repo, run) == "done"
    assert sessions(flow_repo, run) == [FIX]
    assert rounds(flow_repo, run) == [("rerun", ["unit"], True)]


def test_no_readable_log_waits(flow_repo, gh, monkeypatch):
    monkeypatch.delenv("FAKE_GH_JOB_LOG")
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "run view")  # `gh` refuses while the workflow run is still going
    gh.play(MIXED, checks(unit="fail", e2e="pass"), PASS)
    run = to_ship(flow_repo, PATIENT, acts={FIX: [change()]})
    assert go(flow_repo, run) == "done"
    assert handed(flow_repo, run) == [(FIX, ["unit"], False)]
    assert rounds(flow_repo, run) == [("fix", ["unit"], False)]
    assert not flow_repo.events(run, "ci_early_blocked")  # one miss is normal: a log can appear shortly after its job


def blocked(flow, run) -> list[tuple]:
    return [(e["key"], e["names"]) for e in flow.events(run, "ci_early_blocked")]


@pytest.fixture
def unreadable(monkeypatch):
    """No read of a job's log works while the workflow run is still going."""
    monkeypatch.delenv("FAKE_GH_JOB_LOG")
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "run view")


def test_a_log_unreadable_at_two_polls_is_recorded_once_for_each_check(flow_repo, gh, git, unreadable):
    one = checks(unit="fail", lint="pending", e2e="pending")
    two = checks(unit="fail", lint="fail", e2e="pending")
    gh.play(one, one, one, two, two, two, checks(unit="fail", lint="fail", e2e="pass"), PASS)
    run = to_ship(flow_repo, PATIENT, acts={FIX: [change()]})
    assert go(flow_repo, run) == "done"
    assert blocked(flow_repo, run) == [("ship/ci", ["unit"]), ("ship/ci", ["lint"])]
    [first, second] = flow_repo.events(run, "ci_early_blocked")
    before_the_fix = git(Path(run.state["worktree"]), "rev-parse", "HEAD~1").strip()
    assert first["sha"] == second["sha"] == before_the_fix


def test_an_unreadable_log_is_recorded_once_for_a_head_over_a_rerun(flow_repo, gh, unreadable):
    gh.play(MIXED, MIXED, checks(unit="fail", e2e="pass"), MIXED, MIXED, PASS)
    run = to_ship(flow_repo, PATIENT)
    assert go(flow_repo, run) == "done"
    assert rounds(flow_repo, run) == [("rerun", ["unit"], False)]
    assert blocked(flow_repo, run) == [("ship/ci", ["unit"])]


def test_an_unreadable_log_is_recorded_again_for_a_new_head(flow_repo, gh, unreadable):
    gh.play(MIXED, MIXED, checks(unit="fail", e2e="pass"), MIXED, MIXED, PASS)
    run = to_ship(flow_repo, PATIENT, acts={FIX: [change()]})
    assert go(flow_repo, run) == "done"
    assert blocked(flow_repo, run) == [("ship/ci", ["unit"])] * 2
    assert len({e["sha"] for e in flow_repo.events(run, "ci_early_blocked")}) == 2


def test_the_log_read_after_every_check_settled_is_cleaned_too(flow_repo, gh, monkeypatch):
    """`failed_log`'s text reaches a session through the same report as the early one, on every host."""
    monkeypatch.delenv("FAKE_GH_JOB_LOG")
    monkeypatch.setenv("FAKE_GH_JSON", "\x1b[31mlate boom\x1b[0m\x01")
    gh.play(checks(unit="cancel", e2e="pass"), PASS)
    run = to_ship(flow_repo, PATIENT, acts={FIX: [change()]})
    assert go(flow_repo, run) == "done"
    assert (run.gate_log_dir("ship/ci") / "ci-222.log").read_text(encoding="utf-8") == "late boom\n"


def test_a_cancelled_check_waits(flow_repo, gh):
    cancelled = checks(unit="cancel", e2e="pending")
    gh.play(cancelled, cancelled, checks(unit="cancel", e2e="pass"), PASS)
    run = to_ship(flow_repo, PATIENT, acts={FIX: [change()]})
    assert go(flow_repo, run) == "done"
    assert handed(flow_repo, run) == [(FIX, ["unit"], False)]


def test_the_last_round_waits_for_every_check(flow_repo, gh):
    gh.play(MIXED, MIXED, MIXED, BOTH)
    run = to_ship(flow_repo, {**PATIENT, "ci": {**PATIENT["ci"], "fix_rounds": 1}}, acts={FIX: [change()]})
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "ci_failed"
    assert "e2e, unit" in run.state["waiting"]["summary"]
    assert sessions(flow_repo, run) == [FIX]


def test_a_round_has_at_most_three_sessions(flow_repo, gh):
    pending = {"e2e": "pending"}
    gh.play(checks(c1="fail", **pending), checks(c1="fail", c2="fail", **pending),
            checks(c1="fail", c2="fail", c3="fail", **pending),
            checks(c1="fail", c2="fail", c3="fail", c4="fail", **pending), PASS)
    run = to_ship(flow_repo, PATIENT, acts={FIX: [change()], FIX2: [change("src/b.py")], FIX3: [change("src/c.py")]})
    pushes = count_pushes(flow_repo, run)
    assert go(flow_repo, run) == "done"
    assert sessions(flow_repo, run) == [FIX, FIX2, FIX3]
    assert rounds(flow_repo, run) == [("fix", ["c1", "c2", "c3"], True)]
    assert len(pushes.read_text().splitlines()) == 2


@pytest.mark.parametrize("fixes, action", [(True, "fix"), (False, "rerun")])
def test_one_name_is_handed_over_once(flow_repo, gh, fixes, action):
    """Review Focus 4: two checks share a name (`push` and `pull_request` run one workflow)."""
    def twice(second: str) -> dict:
        return {"checks": [*checks(unit="fail")["checks"], *checks(unit=second)["checks"]]}

    gh.play(twice("pending"), twice("fail"), PASS)
    run = to_ship(flow_repo, PATIENT, acts={FIX: [change()]} if fixes else None)
    assert go(flow_repo, run) == "done"
    assert sessions(flow_repo, run) == [FIX]
    assert rounds(flow_repo, run) == [(action, ["unit"], True)]


def test_unreadable_checks_before_the_push_still_push(flow_repo, gh, git):
    gh.play(MIXED, {"stderr": "HTTP 502: Bad Gateway", "exit": 1}, PASS)
    run = to_ship(flow_repo, PATIENT, acts={FIX: [change()]})
    assert go(flow_repo, run) == "done"
    assert rounds(flow_repo, run) == [("fix", ["unit"], True)]
    worktree = Path(run.state["worktree"])
    assert git(worktree, "rev-parse", "HEAD") == git(flow_repo.origin, "rev-parse", run.state["branch"])


def test_a_resume_finishes_the_session(flow_repo, gh):
    gh.play(MIXED, MIXED, MIXED, PASS)
    blocked = {"result": {"status": "blocked", "summary": "no access"}}
    run = to_ship(flow_repo, PATIENT, acts={FIX: [blocked, change()]})
    assert go(flow_repo, run) == "waiting_human"
    approve(run, FIX, by="me")
    assert go(flow_repo, run) == "done"
    assert set(sessions(flow_repo, run)) == {FIX}  # the same session goes on
    assert {e["session"] for e in flow_repo.events(run, "ci_handed")} == {FIX}
    assert rounds(flow_repo, run) == [("fix", ["unit"], True)]


def test_a_resume_pushes_the_commit_of_an_interrupted_round(flow_repo, gh, git, monkeypatch):
    gh.play(MIXED, MIXED, MIXED, PASS)
    run = to_ship(flow_repo, PATIENT, acts={FIX: [change()]})
    real, died = ci_lane.probe_before_push, []

    def die_once(*args):
        if not died:
            died.append(True)
            raise RuntimeError("the runner died after the commit")
        return real(*args)

    monkeypatch.setattr(ci_lane, "probe_before_push", die_once)
    with pytest.raises(RuntimeError):
        go(flow_repo, run)
    assert not flow_repo.events(run, "ci_round")
    assert go(flow_repo, run) == "done"
    assert sessions(flow_repo, run) == [FIX]
    assert rounds(flow_repo, run) == [("fix", ["unit"], True)]
    assert not gh.did("run", "rerun")
    worktree = Path(run.state["worktree"])
    assert git(worktree, "rev-parse", "HEAD") == git(flow_repo.origin, "rev-parse", run.state["branch"])


def test_a_failed_target_is_synced_first(flow_repo, gh, tmp_path, monkeypatch):
    gh.play(MIXED, PASS)
    run = to_ship(flow_repo, PATIENT, acts={FIX: [change()]})
    real, state = ci_lane.CILane._wait, []

    def moved(self, key, url, **kwargs):
        if not state:  # the target moves on while the first checks run
            state.append(land_on_origin(flow_repo, tmp_path, {"docs/later.md": "later\n"}))
        return real(self, key, url, **kwargs)

    monkeypatch.setattr(ci_lane.CILane, "_wait", moved)
    assert go(flow_repo, run) == "done"
    [synced] = flow_repo.events(run, "ci_synced")
    assert synced["reason"] == "base_moved"
    assert not flow_repo.events(run, "ci_handed") and not sessions(flow_repo, run)


def test_ready_still_needs_every_check(flow_repo, gh, clock):
    gh.play(MIXED)
    run = to_ship(flow_repo, PATIENT)
    assert go(flow_repo, run) == "waiting_human"
    assert "did not settle" in run.state["waiting"]["summary"]
    assert sessions(flow_repo, run) == [FIX]
    assert not gh.did("pr", "ready", URL) and not flow_repo.events(run, "pr_marked_ready")

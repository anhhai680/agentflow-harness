"""The `ci` step with `verify.evidence: ci`: the pull request is made ready (or merged) only on CI's named checks for the
commit the runner pushed, or, when they never report, on a full local run of the verify gates."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest
import test_ci
from test_ci import FIX, FIXED, LINK, PASS, PIPE, URL, change, go, to_ship

from agentflow import ci_lane, forge_github

gh = test_ci.gh  # the fake `gh` fixture of the `ci` step's tests
CI ={**PIPE, "verify": {"evidence": "ci", "ci_checks": ["tests"]}}
pytestmark = pytest.mark.usefixtures("eligible_rates")  # a lane that lists `ci.auto_merge` needs its revert rate

SHA = "a" * 40


def check(name: str = "tests", conclusion: str | None = "success", status: str = "completed", ident: int = 1) -> dict:
    return {"id": ident, "name": name, "status": status, "conclusion": conclusion, "app": "github-actions", "url": LINK}


class Api:
    """The check runs and statuses the fake `gh` returns: per commit sha, or `ANY` for every sha with no file."""

    def __init__(self, tmp_path: Path, monkeypatch) -> None:
        self.runs_dir, self.statuses_dir = tmp_path / "check-runs", tmp_path / "statuses"
        self.runs_dir.mkdir()
        self.statuses_dir.mkdir()
        monkeypatch.setenv("FAKE_GH_CHECK_RUNS_DIR", str(self.runs_dir))
        monkeypatch.setenv("FAKE_GH_STATUSES_DIR", str(self.statuses_dir))

    def runs(self, *rows: dict, sha: str = "ANY") -> None:
        (self.runs_dir / sha).write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def statuses(self, *rows: dict, sha: str = "ANY") -> None:
        (self.statuses_dir / sha).write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


@pytest.fixture
def api(tmp_path, monkeypatch, gh):
    return Api(tmp_path, monkeypatch)


def order(flow_repo, run, *types: str) -> list[int]:
    """The seq of the first event of each type (-1 for none), to compare what came before what."""
    events = run.events.read()
    return [next((e["seq"] for e in events if e["type"] == kind), -1) for kind in types]


def pushed(flow_repo, run) -> str:
    return [e["sha"] for e in flow_repo.events(run, "pr_updated")][-1]


def test_ready_only_after_ci_evidence(flow_repo, gh, api):
    gh.play(PASS)
    api.runs(check())
    run = to_ship(flow_repo, CI)
    assert go(flow_repo, run) == "done"
    [evidence] = flow_repo.events(run, "ci_evidence")
    assert evidence["sha"] == pushed(flow_repo, run) and evidence["checks"][0]["app"] == "github-actions"
    assert evidence["checks"][0]["name"] == "tests" and evidence["checks"][0]["conclusion"] == "success"
    seqs = order(flow_repo, run, "ci_evidence", "pr_marked_ready")
    assert -1 < seqs[0] < seqs[1] and gh.did("pr", "ready", URL)
    assert not flow_repo.events(run, "ci_evidence_missing")


def test_evidence_from_other_sha_ignored(flow_repo, gh, api):
    gh.play(PASS)
    api.runs(check(), sha=SHA)  # the checks of a commit nobody pushed
    run = to_ship(flow_repo, CI)
    assert go(flow_repo, run) == "done"
    assert not flow_repo.events(run, "ci_evidence")
    assert flow_repo.events(run, "ci_evidence_missing")[0]["sha"] == pushed(flow_repo, run)


def test_failed_named_check_goes_to_fix(flow_repo, gh, api, monkeypatch):
    gh.play(PASS)
    api.runs(check(conclusion="failure"))
    seen: list[str] = []
    real = forge_github.check_runs_at

    def read(worktree, sha):  # the first commit's check fails, a later commit's passes
        seen.append(sha)
        return real(worktree, sha) if sha == seen[0] else [check()]

    monkeypatch.setattr(forge_github, "check_runs_at", read)
    run = to_ship(flow_repo, CI, acts={FIX: [change()]})
    assert go(flow_repo, run) == "done"
    [fix] = flow_repo.events(run, "ci_round")
    assert fix["action"] == "fix" and fix["failed"] == ["tests"]
    [evidence] = flow_repo.events(run, "ci_evidence")
    assert evidence["sha"] == fix["sha"] != pushed(flow_repo, run)
    assert FIX in [c["step"] for c in flow_repo.calls()]


def test_missing_check_runs_local_full_suite(flow_repo, gh, api):
    gh.play(PASS)  # no check run named `tests` ever reports
    run = to_ship(flow_repo, CI)
    assert go(flow_repo, run) == "done"
    [missing] = flow_repo.events(run, "ci_evidence_missing")
    assert missing["sha"] == pushed(flow_repo, run) and missing["missing"] == ["tests"]
    local = [e for e in flow_repo.events(run, "gate_result") if e["key"] == "ship/ci" and e["gate"] == "ok"]
    assert local and all(e.get("tier", "full") == "full" and e["passed"] for e in local)
    assert gh.did("pr", "ready", URL) and not flow_repo.events(run, "ci_evidence")


def test_missing_check_local_failure_goes_to_fix(flow_repo, gh, api, monkeypatch):
    gh.play(PASS)
    real = ci_lane.run_gates
    failed: list[str] = []

    def run_gates(cfg, names, cwd, log_dir, **kwargs):  # the first full local run of `verify` fails, the rest are real
        results = real(cfg, names, cwd, log_dir, **kwargs)
        if names == "verify" and not failed:
            failed.append("once")
            return [dataclasses.replace(r, passed=False, tail="1 failed: tests/test_x.py") for r in results]
        return results

    monkeypatch.setattr(ci_lane, "run_gates", run_gates)
    run = to_ship(flow_repo, CI, acts={FIX: [change()]})
    assert go(flow_repo, run) == "done"
    assert failed and [e["action"] for e in flow_repo.events(run, "ci_round")] == ["fix"]
    assert len(flow_repo.events(run, "ci_evidence_missing")) == 2  # the fix's commit has no check either
    assert FIX in [c["step"] for c in flow_repo.calls()]
    assert gh.did("pr", "ready", URL)


def test_status_only_success_is_evidence(flow_repo, gh, api):
    gh.play(PASS)
    api.statuses({"id": 3, "context": "tests", "state": "success", "url": LINK})
    run = to_ship(flow_repo, CI)
    assert go(flow_repo, run) == "done"
    [evidence] = flow_repo.events(run, "ci_evidence")
    assert [c["app"] for c in evidence["checks"]] == ["status"]
    assert not flow_repo.events(run, "ci_evidence_missing")


def test_never_merge_while_waiting_ci(flow_repo, gh, api):
    gh.play(PASS)
    api.runs(check(conclusion=None, status="in_progress"))  # CI is still running its `tests` check
    run = to_ship(flow_repo, {**CI, "ci": {**CI["ci"], "auto_merge": ["bug"]}})
    assert go(flow_repo, run) == "waiting_human"
    assert flow_repo.events(run, "hitl_raised")[-1]["kind"] == "ci_failed"
    assert not gh.did("pr", "merge") and not gh.did("pr", "ready", URL)
    assert not flow_repo.events(run, "ci_evidence") and not flow_repo.events(run, "pr_marked_ready")


def test_fix_runs_affected_and_forbids_ci_paths(flow_repo, gh, api, monkeypatch):
    gh.play(PASS)
    api.runs(check(conclusion="failure"))
    monkeypatch.setattr(forge_github, "job_log", lambda worktree, job: "FAILED tests/test_x.py::test_y - assert 0")
    gate = {"gates": {"ok": {"affected": {"run": "true {paths}", "paths": ["tests/**"]}}}}
    build = {"write": {"fixed.txt": "ok\n", "tests/test_x.py": "def test_y():\n    pass\n"},
             "result": FIXED["result"]}
    patch = {**CI, **gate, "verify": {**CI["verify"], "ci_paths": ["tools/ci/**"]}}
    run = to_ship(flow_repo, patch, acts={"build/fix": [build], FIX: [change("tools/ci/run.sh")]})
    assert go(flow_repo, run) == "waiting_human"
    raised = flow_repo.events(run, "hitl_raised")[-1]
    assert raised["kind"] == "guard_violation" and "tools/ci/run.sh" in json.dumps(raised)
    assert not gh.did("pr", "ready", URL)


@pytest.mark.parametrize("host, forbids", [("github", False), ("azure_repos", True)])
def test_ci_fix_forbids_azure_paths_on_azure_only(flow_repo, gh, host, forbids):
    from agentflow.integrations import Hosts

    cfg = flow_repo.configure(CI, autopilot=True)
    cfg.hosts = Hosts(host, "github")
    executor, seen = flow_repo.executor(), []
    executor._report = lambda key, checks: ""  # the failed-job report reads the forge, which is not this test's business
    executor.run_agent_step = lambda phase, step, key, **kw: seen.append(step.forbid) or "done"
    phase = cfg.phases["ship"]
    step = next(s for s in phase.steps if s.type == "ci")
    executor._fix(phase, step, "ship/ci", 1, [])
    [forbid] = seen
    assert (".github/workflows/**" in forbid) is True
    assert ("azure-pipelines*.yml" in forbid) is forbids
    assert (".azure-pipelines/**" in forbid) is forbids and (".azuredevops/**" in forbid) is forbids


def test_fix_gates_run_at_the_affected_tier_over_the_failed_paths(flow_repo, gh, api, monkeypatch):
    gh.play(PASS)
    api.runs(check(conclusion="failure"))
    seen: list[str] = []
    real = forge_github.check_runs_at

    def read(worktree, sha):
        seen.append(sha)
        return real(worktree, sha) if sha == seen[0] else [check()]

    monkeypatch.setattr(forge_github, "check_runs_at", read)
    monkeypatch.setattr(forge_github, "job_log", lambda worktree, job: "FAILED tests/test_x.py::test_y - assert 0")
    gate = {"gates": {"ok": {"affected": {"run": "true {paths}", "paths": ["tests/**"]}}}}
    build = {"write": {"fixed.txt": "ok\n", "tests/test_x.py": "def test_y():\n    pass\n"},
             "result": FIXED["result"]}
    run = to_ship(flow_repo, {**CI, **gate}, acts={"build/fix": [build], FIX: [change()]})
    assert go(flow_repo, run) == "done"
    fixed = [e for e in flow_repo.events(run, "gate_result") if str(e.get("key")).startswith(FIX)]
    assert fixed and {e.get("tier") for e in fixed} == {"affected"}


def test_fix_step_without_gates_runs_unscoped(flow_repo, gh, api, monkeypatch):
    gh.play(PASS)
    api.runs(check(conclusion="failure"))
    seen: list[str] = []
    real = forge_github.check_runs_at

    def read(worktree, sha):
        seen.append(sha)
        return real(worktree, sha) if sha == seen[0] else [check()]

    monkeypatch.setattr(forge_github, "check_runs_at", read)
    replace = ci_lane.replace
    monkeypatch.setattr(ci_lane, "replace", lambda step, **kw: replace(step, **kw, gates=None))  # `gates:` left out
    run = to_ship(flow_repo, CI, acts={FIX: [change()]})
    assert go(flow_repo, run) == "done"  # no TypeError from resolving None
    assert [e["action"] for e in flow_repo.events(run, "ci_round")] == ["fix"]


def test_new_push_needs_new_evidence(flow_repo, gh, api):
    gh.play(PASS)
    api.runs(check())
    run = to_ship(flow_repo, CI)
    run.emit("ci_evidence", sha=SHA, checks=[])  # another commit's evidence does not count for the pushed one
    assert go(flow_repo, run) == "done"
    shas = [e["sha"] for e in flow_repo.events(run, "ci_evidence")]
    assert shas == [SHA, pushed(flow_repo, run)]
    seqs = order(flow_repo, run, "pr_marked_ready")
    last = [e["seq"] for e in flow_repo.events(run, "ci_evidence")][-1]
    assert last < seqs[0]  # ready came after the pushed commit's own evidence, not the stale one


def test_finish_skips_the_full_verify_set_when_ci_stands_in(flow_repo, gh, api):
    gh.play(PASS)
    api.runs(check())
    gate = {"gates": {"ok": {"affected": {"run": "true {paths}", "paths": ["src/**"]}}}}
    verify = {"write": {"src/v.py": "v = 1\n"}, "result": {"status": "done", "summary": "verified"}}
    run = to_ship(flow_repo, {**CI, **gate}, acts={"verify/verify": [verify]})
    assert go(flow_repo, run) == "done"
    results = [e for e in flow_repo.events(run, "gate_result") if e["gate"] == "ok"]
    assert [(e["key"], e.get("tier", "full")) for e in results if e["key"] == "verify/verify"] == [("verify/verify", "affected")]
    assert [e for e in results if e["key"] == "ship/finish" and e.get("tier", "full") == "full"] == []
    assert flow_repo.events(run, "ci_evidence") and gh.did("pr", "ready", URL)


def test_verify_prerun_gates_run_affected_when_ci_stands_in(flow_repo, gh, api):
    """#249: the `gates_first` pre-run of the verify step ran its gates at the full tier before the session, so CI
    standing in never saved the full run. `web_e2e` is named by verify/verify only, so no earlier pass is reused."""
    gh.play(PASS)
    api.runs(check())
    # `fixed.txt` is what the run's fix step changed before verify starts: the pre-run's affected paths
    e2e = {"gates": {"web_e2e": {"affected": {"run": "true {paths}", "paths": ["fixed.txt", "src/**"]}}}}
    verify = {"write": {"src/v.py": "v = 1\n"}, "result": {"status": "done", "summary": "verified"}}
    run = to_ship(flow_repo, {**CI, **e2e}, acts={"verify/verify": [verify]})
    assert go(flow_repo, run) == "done"
    started = [e for e in flow_repo.events(run, "gate_started") if e["key"] == "verify/verify" and e["gate"] == "web_e2e"]
    assert len(started) == 2 and {e["tier"] for e in started} == {"affected"}  # the pre-run and the step's own run
    seqs = order(flow_repo, run, "gates_prerun")
    assert -1 < min(e["seq"] for e in started) < seqs[0]  # one of them came before the session: the pre-run


def test_local_mode_ci_step_unchanged(flow_repo, gh, api):
    gh.play(PASS)
    api.runs(check(conclusion="failure"))  # never read: the evidence is local
    run = to_ship(flow_repo, {**PIPE, "verify": {"evidence": "local"}})
    assert go(flow_repo, run) == "done"
    assert not flow_repo.events(run, "ci_evidence") and not flow_repo.events(run, "ci_evidence_missing")
    assert gh.did("pr", "ready", URL)

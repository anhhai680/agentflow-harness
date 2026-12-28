"""The vuln lane's frozen installs (`gate_sets.lockfiles`, `step_gates_lane.run_lockfiles`): after `patch`, at
`advisory_green`, in the audit and before each later push."""

from __future__ import annotations

import shlex
import subprocess
import sys

import pytest
import test_vuln_lane as vl
import test_vuln_pin_lane as pp
from conftest import deep_merge

from agentflow import pipeline, step_gates_lane

# Fails, as a frozen install does, when the lockfile does not record the manifest's `resolutions`.
LOCKCHECK = (
    "import json, pathlib, sys\n"
    "folder = pathlib.Path(sys.argv[1])\n"
    "manifest = json.loads((folder / 'package.json').read_text(encoding='utf-8'))\n"
    "lock = json.loads((folder / 'package-lock.json').read_text(encoding='utf-8'))\n"
    "if manifest.get('resolutions', {}) != lock['packages'].get('', {}).get('resolutions', {}):\n"
    "    print(f'lockfile out of date in {folder.as_posix()}')\n"
    "    sys.exit(1)\n"
)
ROOT_GATE = "root_lockfile"
API_GATE = "api_lockfile"
PIN = {"lodash": "4.17.21"}


def locked(resolutions: dict | None = None) -> str:
    """A patched lockfile that records `resolutions`."""
    root = {"": {"resolutions": resolutions}} if resolutions else {}
    packages = {**root, "node_modules/lodash": {"version": "4.17.21"}}
    return pp.text({"name": "app", "lockfileVersion": 3, "packages": packages})


GOOD = {"package.json": pp.pinned(), "package-lock.json": locked(PIN)}
STALE = {"package.json": pp.pinned(), "package-lock.json": locked()}  # the pin passes and the probe is clean


def gate(folder: str) -> dict:
    prefix = "" if folder == "." else f"{folder}/"
    return {"run": f"{shlex.quote(sys.executable)} lockcheck.py {folder}",
            "inputs": [f"{prefix}package.json", f"{prefix}package-lock.json"]}


LOCKFILES = {"gates": {ROOT_GATE: gate(".")}, "gate_sets": {"lockfiles": [ROOT_GATE]}}


def lock_run(flow_repo, gh_alerts, *, patch: dict | None = None, files: dict | None = None, autopilot: bool = False):
    return pp.npm_run(flow_repo, gh_alerts, patch=deep_merge(LOCKFILES, patch or {}), autopilot=autopilot,
                      files={"lockcheck.py": LOCKCHECK, **(files or {})})


def lock_at_ship(flow_repo, gh_alerts, patch: dict | None = None, autopilot: bool = False):
    """`lock_run` at `ship`, after a patch whose lockfile is current: what `finish` audits next."""
    run = lock_run(flow_repo, gh_alerts, patch=patch, autopilot=autopilot)
    pp.at_ship(run)
    flow_repo.script({vl.PATCH: [pp.patch_act(GOOD)]})
    assert vl._build(flow_repo, run) == "done"
    vl._verified_and_reviewed(run)
    return run


def results(flow_repo, run, name: str = ROOT_GATE) -> list[tuple[str, bool]]:
    return [(e["key"], e["passed"]) for e in flow_repo.events(run, "gate_result") if e["gate"] == name]


def lockfiles(flow_repo, run) -> list:
    return step_gates_lane.run_lockfiles(flow_repo.cfg, run, pp.worktree_of(run), vl.PATCH)


def test_only_a_changed_lockfile_runs_its_gate(flow_repo, gh_alerts):
    run = lock_run(flow_repo, gh_alerts, files={"api/package.json": pp.text(pp.MANIFEST), "api/package-lock.json": locked()},
                   patch={"gates": {API_GATE: gate("api")}, "gate_sets": {"lockfiles": [ROOT_GATE, API_GATE]}})
    assert lockfiles(flow_repo, run) == [] and flow_repo.events(run, "gate_result") == []  # nothing changed yet
    for name, body in GOOD.items():
        (pp.worktree_of(run) / name).write_text(body, encoding="utf-8")
    assert [(r.name, r.passed) for r in lockfiles(flow_repo, run)] == [(ROOT_GATE, True)]
    assert [e["gate"] for e in flow_repo.events(run, "gate_result")] == [ROOT_GATE]


def test_a_failure_after_patch_goes_to_the_fix_loop(flow_repo, gh_alerts):
    run = lock_run(flow_repo, gh_alerts)
    flow_repo.script({vl.PATCH: [pp.patch_act(STALE, "stale"), pp.patch_act({"package-lock.json": locked(PIN)}, "locked")]})
    assert vl._build(flow_repo, run) == "done"
    [fix] = flow_repo.events(run, "fix_attempt")
    assert fix["gates"] == [ROOT_GATE]
    assert "lockfile out of date in ." in vl._patch_calls(flow_repo)[1]["argv"][-1]
    assert results(flow_repo, run) == [(vl.PATCH, False), (vl.PATCH, True)]


def test_a_refused_pin_and_a_stale_lockfile_reach_the_fix_loop_together(flow_repo, gh_alerts):
    run = lock_run(flow_repo, gh_alerts)
    unpinned = {"package-lock.json": locked(PIN)}  # the manifest has no pin, the lockfile says it has
    flow_repo.script({vl.PATCH: [pp.patch_act(unpinned), pp.patch_act({"package.json": pp.pinned()}, "pinned")]})
    assert vl._build(flow_repo, run) == "done"
    [fix] = flow_repo.events(run, "fix_attempt")
    assert fix["gates"] == ["transitive_pinned", ROOT_GATE]


def test_a_failure_at_advisory_green_stops_for_a_person(flow_repo, gh_alerts):
    run = lock_run(flow_repo, gh_alerts)
    assert pp.green(flow_repo, run, STALE) == "stopped"
    stop = vl._stop(flow_repo, run)
    assert (stop["kind"], stop["key"], stop["human_only"]) == ("blocked", pp.GREEN_KEY, True)
    assert ROOT_GATE in stop["summary"]
    assert [e for e in flow_repo.events(run, "step_finished") if e["key"] == pp.GREEN_KEY] == []


@pytest.mark.parametrize("enforce", ["block", "report"])
def test_a_failure_in_the_audit_is_not_pushed(flow_repo, gh_alerts, enforce):
    run = lock_at_ship(flow_repo, gh_alerts, patch={"policy": {"enforce": enforce}})
    vl._review_fix(run, {"package-lock.json": locked()})
    assert pp.advance(flow_repo, run) == "waiting_human"
    stop = vl._stop(flow_repo, run)
    assert (stop["kind"], stop["key"]) == ("gate_failed", vl.FINISH) and ROOT_GATE in stop["summary"]
    assert not vl._pushed(flow_repo, run) and vl._created(gh_alerts) == []


def test_a_failure_after_a_ci_fix_is_not_pushed(flow_repo, gh_alerts, monkeypatch, tmp_path):
    vl._ci_checks(monkeypatch, tmp_path, vl.CI_FAIL, vl.CI_PASS)
    run = lock_at_ship(flow_repo, gh_alerts, patch={**vl.CI_PATCH, "policy": {"enforce": "report"}}, autopilot=True)
    flow_repo.script({vl.CI_FIX: [{"write": {"package-lock.json": locked()}, **vl._done("lost the lockfile's pin")}]})
    assert pp.advance(flow_repo, run) == "waiting_human"
    stop = vl._stop(flow_repo, run)
    assert (stop["kind"], stop["key"]) == ("gate_failed", "ship/ci") and ROOT_GATE in stop["summary"]
    assert vl._origin_head(flow_repo, run) != pp.run_git(pp.worktree_of(run), "rev-parse", "HEAD").strip()
    assert pp.run_git(flow_repo.origin, "show", f"{run.state['branch']}:package-lock.json") == locked(PIN)
    assert not flow_repo.events(run, "pr_marked_ready")


def test_a_pass_is_reused_while_the_inputs_stay(flow_repo, gh_alerts):
    run = lock_at_ship(flow_repo, gh_alerts, patch={"policy": {"enforce": "block"}})
    vl._review_fix(run, {"notes.md": "a review fix\n"})  # a new tree, with the same inputs
    assert pp.advance(flow_repo, run) == "done"
    assert results(flow_repo, run) == [(vl.PATCH, True)]
    assert [e["key"] for e in flow_repo.events(run, "gates_reused") if ROOT_GATE in e["gates"]] == [vl.FINISH]


def test_a_feature_run_never_runs_it(flow_repo):
    flow_repo.configure(patch=LOCKFILES)
    run = flow_repo.new_run()
    (flow_repo.root / "package.json").write_text(pp.pinned(), encoding="utf-8")
    assert step_gates_lane.run_lockfiles(flow_repo.cfg, run, flow_repo.root, "build/x") == []
    assert flow_repo.events(run, "gate_result") == []


def test_it_runs_with_the_pin_check_off(flow_repo, gh_alerts):
    run = lock_run(flow_repo, gh_alerts, patch={"vuln": {"transitive_pin": "off"}})
    assert pp.green(flow_repo, run, STALE) == "stopped"
    assert ROOT_GATE in vl._stop(flow_repo, run)["summary"]
    assert flow_repo.events(run, "pin_checked") == []


def test_unreadable_changes_are_a_failure(flow_repo, gh_alerts, monkeypatch):
    run = lock_run(flow_repo, gh_alerts)

    def unreadable(*_args):
        raise subprocess.CalledProcessError(128, ["git", "diff-tree"])

    monkeypatch.setattr(step_gates_lane, "changed_paths", unreadable)
    assert [(r.name, r.passed, r.skipped) for r in lockfiles(flow_repo, run)] == [("lockfiles", False, False)]
    assert results(flow_repo, run, "lockfiles") == [(vl.PATCH, False)]


def test_no_obligation_is_added(flow_repo, gh_alerts):
    run = pp.npm_at_ship(flow_repo, gh_alerts, patch={"policy": {"enforce": "block"}})
    assert pipeline.advance(run, flow_repo.cfg, pipeline.RunOptions()) == "done"
    assert vl._pushed(flow_repo, run)
    assert {e["gate"] for e in flow_repo.events(run, "gate_result")}.isdisjoint({"lockfiles", ROOT_GATE})
    assert not any("lock" in name for name in vl._audit(flow_repo, run))

"""The runner-only `advisory_green` gate step of a vuln build (`expect: advisory_cleared` on a gate step with no agent)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import test_vuln_lane as vl
from test_vuln_lane import AUDIT, FIXED, GHSA, _stop, _vuln_run

from agentflow import hitl

GREEN_KEY = "build/advisory_green"
FAILING_PROBE = "import sys; sys.exit(127)\n"


def _green(flow_repo, run, requirements: str) -> str:
    """Write `requirements.txt` in the run's worktree, then run the `advisory_green` gate step as the build phase
    reaches it (the step is made from `advisory_red`, so it needs no pack edit)."""
    (Path(run.state["worktree"]) / "requirements.txt").write_text(requirements, encoding="utf-8")
    phase = flow_repo.cfg.phases["build"]
    red = next(s for s in phase.steps if s.id == "advisory_red")
    step = replace(red, id="advisory_green", expect="advisory_cleared", gates=[])
    return flow_repo.executor(run).run_steps(phase, [step], "build")[0]


def _green_calls(flow_repo) -> list[dict]:
    return [c for c in flow_repo.calls() if c["step"] == GREEN_KEY]


def test_advisory_green_passes_when_the_probe_names_no_id(flow_repo, gh_alerts):
    run = _vuln_run(flow_repo)
    assert _green(flow_repo, run, FIXED) == "done"
    [finished] = [e for e in flow_repo.events(run, "step_finished") if e["key"] == GREEN_KEY]
    assert (finished["status"], finished["summary"]) == ("done", f"advisory cleared: {GHSA}, CVE-2024-1234")  # alert 42's ids
    checked = flow_repo.events(run, "expectation_checked")[-1]
    assert (checked["key"], checked["expect"], checked["ok"]) == (GREEN_KEY, "advisory_cleared", True)
    assert _green_calls(flow_repo) == []


def test_advisory_green_still_named_is_gate_failed(flow_repo, gh_alerts):
    run = _vuln_run(flow_repo)
    assert _green(flow_repo, run, "requests==2.31.0\n") == "stopped"
    stop = _stop(flow_repo, run)
    assert (stop["kind"], stop["key"]) == ("gate_failed", GREEN_KEY)
    assert GHSA in stop["summary"] + stop["extra"]
    checked = flow_repo.events(run, "expectation_checked")[-1]
    assert (checked["expect"], checked["ok"], checked["matched"]) == ("advisory_cleared", False, [GHSA])
    assert _green_calls(flow_repo) == []
    assert not flow_repo.events(run, "fix_attempt")  # no fix loop: the step has no agent
    assert [e for e in flow_repo.events(run, "step_finished") if e["key"] == GREEN_KEY] == []


def test_advisory_green_probe_failed(flow_repo, gh_alerts):
    run = _vuln_run(flow_repo, audit=FAILING_PROBE)
    assert _green(flow_repo, run, FIXED) == "stopped"
    stop = _stop(flow_repo, run)
    assert (stop["kind"], stop["key"]) == ("probe_failed", GREEN_KEY)
    assert vl.FAILED_PROBES["import sys; sys.exit(127)"] in stop["extra"]
    assert _green_calls(flow_repo) == []


def test_advisory_green_probe_writing_an_ignore_file_is_a_guard_violation(flow_repo, gh_alerts):
    run = _vuln_run(flow_repo, audit="open('.nsprc', 'w').write('{}')\n" + AUDIT)
    assert _green(flow_repo, run, FIXED) == "stopped"
    stop = _stop(flow_repo, run)
    assert (stop["kind"], stop["key"]) == ("guard_violation", GREEN_KEY)
    assert ".nsprc" in stop["summary"] and "probe" in stop["summary"]
    checked = flow_repo.events(run, "expectation_checked")[-1]
    assert checked["verdict"] == "absent" and checked["ok"] is False  # it read clean, but the guard decides


def test_advisory_green_waits_while_the_run_waits(flow_repo, gh_alerts):
    run = _vuln_run(flow_repo)
    hitl.raise_hitl(flow_repo.cfg, run, "blocked", GREEN_KEY, "x")
    before = len(flow_repo.events(run, "expectation_checked"))
    assert _green(flow_repo, run, FIXED) == "stopped"
    assert len(flow_repo.events(run, "expectation_checked")) == before
    assert _green_calls(flow_repo) == []

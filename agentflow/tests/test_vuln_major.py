"""The runner-only `advisory_green` gate step of a vuln build (`expect: advisory_cleared` on a gate step with no agent)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import test_vuln_lane as vl
import yaml
from conftest import add_vuln_lane, vuln_steps
from test_vuln_lane import AUDIT, FIXED, GHSA, _stop, _vuln_run

from agentflow import conditions, hitl
from agentflow.config import load_config
from agentflow.config_validate import validate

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


# ----------------------------------------------------------------------------- the engine defaults' major-bump steps

NEW_PLAN_IDS = ["vuln_plan", "vuln_plan_reconcile", "vuln_plan_review"]


def _defaults_phase_steps(phase: str) -> list[dict]:
    from agentflow import layers

    defaults = yaml.safe_load(layers.ENGINE_DEFAULTS.read_text(encoding="utf-8"))
    return defaults["phases"][phase]["steps"]


def _by_id(steps: list[dict]) -> dict[str, dict]:
    return {s["id"]: s for s in steps}


def test_major_steps_in_the_defaults():
    steps = vuln_steps()
    assert [s["id"] for s in steps["plan"]] == NEW_PLAN_IDS
    build = _by_id(_defaults_phase_steps("build"))["build"]
    patch = _by_id(steps["build"])["patch"]
    vuln_build = _by_id(steps["build"])["vuln_build"]
    green = _by_id(steps["build"])["advisory_green"]
    assert [s["id"] for s in steps["build"]] == ["setup", "advisory_red", "patch", "vuln_build", "advisory_green"]
    new = [*steps["plan"], vuln_build, green, _by_id(steps["review"])["vuln_branch_review"]]
    assert all(s["when"] == "major_bump" and s["lanes"] == ["vuln"] for s in new)
    assert patch["unless"] == "major_bump" and "when" not in patch
    for key in ("foreach", "prompt", "gates", "fix_loop", "commit", "batch", "small_plan"):
        assert vuln_build[key] == build[key], key
    assert vuln_build["review"] == {**build["review"], "id": "vuln_task_review"}  # step ids are unique per phase
    assert (green["type"], green["gates"], green["expect"]) == ("gate", [], "advisory_cleared")
    assert [s["id"] for s in steps["review"]][-2:] == ["vuln_branch_review", "vuln_review"]
    plan = _by_id(steps["plan"])
    assert plan["vuln_plan"]["message"] == "Plan the {slug} upgrade"
    assert plan["vuln_plan_reconcile"]["reconciles"] is True and plan["vuln_plan_reconcile"]["prompt"] == "reconcile.md"
    assert plan["vuln_plan_review"]["blocks_on_findings"] is True
    assert all(s["output"] == "{plan_target}" for s in (plan["vuln_plan"], plan["vuln_plan_reconcile"]))
    branch = _by_id(steps["review"])["vuln_branch_review"]
    assert (branch["prompt"], branch["blocks_on_findings"]) == ("branch_review.md", True)


def test_feature_steps_are_unchanged():
    build = _by_id(_defaults_phase_steps("build"))["build"]
    vuln_build = _by_id(vuln_steps()["build"])["vuln_build"]
    review = {**build["review"], "id": "vuln_task_review"}
    assert {**build, "id": "vuln_build", "lanes": ["vuln"], "when": "major_bump", "review": review} == vuln_build
    assert build["lanes"] == ["feature"]
    plan = _by_id(_defaults_phase_steps("plan"))
    for key in ("plan", "plan_reconcile", "plan_review"):
        assert plan[key]["lanes"] == ["feature"] and "when" not in plan[key]
    assert _by_id(_defaults_phase_steps("review"))["branch_review"]["lanes"] == ["feature", "bug"]


def test_major_obligations_in_the_defaults(flow_repo):
    obligations = flow_repo.cfg.policy.obligations
    for name, need in (("vuln_plan_approved", ["approval:plan"]), ("vuln_branch_reviewed", ["step:vuln_branch_review"])):
        entry = obligations[name]
        assert (entry.lanes, entry.when, [f"{e.kind}:{e.arg}" for e in entry.require]) == (("vuln",), "major_bump", need)


def test_explain_vuln_lists_the_major_steps_as_skipped(sparse_repo):
    cfg = vl._sparse_with_probe(sparse_repo)
    ctx = conditions.make_ctx(cfg, sparse_repo, "vuln", {"alert": "42"})
    lines = {line.key: line for line in conditions.explain(cfg, "vuln", ctx)}
    for key in ("plan/vuln_plan", "plan/vuln_plan_reconcile", "plan/vuln_plan_review", "build/vuln_build",
                "build/advisory_green", "review/vuln_branch_review"):
        assert key in lines and lines[key].verdict != "run", key
    assert lines["build/patch"].verdict == "run"  # a bump that is not major keeps the one-session patch
    running = [k for k, line in lines.items() if line.key != line.phase and not k.endswith("_approved")
               and line.verdict == "run"]
    assert running == ["define/triage", "build/setup", "build/advisory_red", "build/patch", "verify/setup",
                       "verify/verify", "review/vuln_review", "ship/finish", "ship/ci"]


def test_validate_is_clean_with_the_major_steps(tmp_cfg):
    base = tmp_cfg(None)
    before = validate(load_config(base), base.parent.parent)
    path = tmp_cfg(add_vuln_lane)
    assert validate(load_config(path), path.parent.parent) == before


def test_vuln_plan_prompts():
    plan = (vl.PROMPTS / "vuln_plan.md").read_text(encoding="utf-8")
    for text in ("{plan_target}", "{run_dir}/triage.md", "{run_dir}/alert.md", "**Depends on:**", "untrusted",
                 "never edit a lockfile by hand"):
        assert text in plan, text
    review = (vl.PROMPTS / "vuln_plan_review.md").read_text(encoding="utf-8")
    for text in ("{run_dir}/triage.md", "smallest upgrade", "breaking change"):
        assert text in review, text
    for text in (plan, review):
        assert "{module}" not in text and "{spec}" not in text


def test_a_vuln_pack_without_the_major_bump_condition_is_refused(tmp_cfg):
    def without_condition(data):
        add_vuln_lane(data)
        del data["conditions"]["major_bump"]

    path = tmp_cfg(without_condition)
    errors = [i for i in validate(load_config(path), path.parent.parent) if i.level == "error"]
    assert "policy.obligations.vuln_plan_approved.when" in {i.path for i in errors}
    assert all("undefined condition 'major_bump'" in i.message for i in errors if i.path.endswith(".when"))

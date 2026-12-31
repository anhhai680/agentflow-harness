"""The major-bump vuln workflow (`docs/specs/agentflow-issue-191.md`): the runner-only `advisory_green` gate step
(`expect: advisory_cleared` on a gate step with no agent), the engine defaults' major-bump steps, and vuln runs walked
end to end by the fake agent (a major bump takes the full workflow, a minor bump keeps today's path)."""

from __future__ import annotations

import copy
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
import test_vuln_lane as vl
import yaml
from conftest import VULN_ALERT, add_vuln_lane, deep_merge, run_git, vuln_steps
from test_auto_merge import _fail_conformance, skips
from test_vuln_batch_triage import FLASK, OF_FLASK, OF_REQUESTS, REQUESTS, _blocks, _entry, _target, _text
from test_vuln_batch_triage import _triaged as _batch_triaged
from test_vuln_lane import AUDIT, FIXED, GHSA, TRIAGE_FACTS, _stop, _vuln_run

from agentflow import conditions, hitl, pipeline
from agentflow.config import load_config
from agentflow.config_validate import validate
from agentflow.pipeline import RunOptions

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
                       "verify/verify", "review/vuln_review", "ship/finish", "ship/finish/review", "ship/ci",
                       "ship/ci/review"]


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


# ----------------------------------------------------------------------------- vuln runs walked end to end

SLUG = "requests-ghsa-cfgh-2345-vwxj"
TRIAGE, PLAN, PLAN_REVIEW = "define/triage", "plan/vuln_plan", "plan/vuln_plan_review"
RED, VERIFY = "build/advisory_red", "verify/verify"
BRANCH_REVIEW, VULN_REVIEW = "review/vuln_branch_review", "review/vuln_review"
IMPLEMENT = "build/vuln_build/task-{n}/implement"
TASK_REVIEW = "build/vuln_build/task-{n}/review"
PLAN_TEXT = (
    "# Plan: upgrade requests\n\n"
    "### Task 1: Bump the package\n\n**Depends on:** none\n\n- Modify: `requirements.txt`\n\n"
    "- [ ] **Step 1: Pin it**\n\n"
    "### Task 2: Adapt the caller\n\n**Depends on:** Task 1\n\n- Modify: `app.py`\n\n"
    "- [ ] **Step 1: Call the new API**\n")
# `plan_is_small: max 0` and no `batch` give each task its own session and review; every phase after `plan` goes on
# by itself.
MAJOR = {"gate_sets": {"setup": []}, "conditions": {"plan_is_small": {"max": 0}},
         "phases": {"build": {"needs_approval": False}, "verify": {"needs_approval": False},
                    "review": {"needs_approval": False}}}


def _unbatched(data: dict) -> None:
    """`add_vuln_lane` copies the engine's `vuln_build` with its `batch`: drop it, so each task has a session."""
    add_vuln_lane(data)
    for step in data["phases"]["build"]["steps"]:
        step.pop("batch", None)


def _triage(bump: str) -> dict:
    facts = dict(vl.TRIAGE_RESULT["signals"]["triage"], bump=bump)
    return {"result": {**vl.TRIAGE_RESULT, "signals": {"triage": facts}}}


def _plan_path(flow_repo) -> str:
    return f"{flow_repo.cfg.project.docs['plans']}/{date.today().isoformat()}-vuln-{SLUG}.md"


def _script(flow_repo, bump: str = "major", **extra) -> None:
    flow_repo.script({
        TRIAGE: [_triage(bump)],
        PLAN: [{"write": {_plan_path(flow_repo): PLAN_TEXT}, **vl._done("planned the upgrade")}],
        PLAN_REVIEW: [vl._done("no findings")],
        IMPLEMENT.format(n=1): [{"write": {"requirements.txt": FIXED}, **vl._done("bumped")}],
        TASK_REVIEW.format(n=1): [vl._done("fine")],
        IMPLEMENT.format(n=2): [{"write": {"app.py": "import requests\n"}, **vl._done("adapted")}],
        TASK_REVIEW.format(n=2): [vl._done("fine")],
        VERIFY: [vl._done("verified")],
        BRANCH_REVIEW: [vl._done("fine")],
        VULN_REVIEW: [vl._done("fine")],
        **extra})


def _major_run(flow_repo, gh_alerts, bump: str = "major", settings: dict | None = None, **extra):
    """A vuln run from alert 42 whose triage says `bump`, with `define` approved: the next `advance` plans (a major
    bump) or patches (any other)."""
    patch = deep_merge(MAJOR, settings or {})
    run = _vuln_run(flow_repo, patch=patch)
    flow_repo.configure(patch=deep_merge(vl.VULN_PATCH, patch), edit=_unbatched)
    _script(flow_repo, bump, **extra)
    assert pipeline.advance(run, flow_repo.cfg, RunOptions()) == "awaiting_approval"
    hitl.approve(run, "define", by="me")
    return run


def _go(flow_repo, run) -> str:
    return pipeline.advance(run, flow_repo.cfg, RunOptions())


def _finished(flow_repo, run) -> list[str]:
    return [e["key"] for e in flow_repo.events(run, "step_finished")]


def _agent_steps(flow_repo) -> list[str]:
    return [c["step"] for c in flow_repo.calls()]


def test_a_major_run_takes_the_full_workflow(flow_repo, gh_alerts):
    run = _major_run(flow_repo, gh_alerts)
    assert _go(flow_repo, run) == "awaiting_approval"
    assert [e["phase"] for e in flow_repo.events(run, "phase_approval_raised")][-1] == "plan"
    hitl.approve(run, "plan", by="me")
    assert _go(flow_repo, run) == "done"
    assert [k for k in _finished(flow_repo, run) if k.count("/") == 1 and not k.endswith(("/setup", "/finish"))] == [
        TRIAGE, PLAN, PLAN_REVIEW, RED, "build/vuln_build", GREEN_KEY, VERIFY, BRANCH_REVIEW, VULN_REVIEW]
    assert "ship/finish" in _finished(flow_repo, run)
    skipped = {e["key"]: e for e in flow_repo.events(run, "step_skipped")}
    assert "major_bump" in skipped["build/patch"]["reason"]
    assert _agent_steps(flow_repo) == [
        TRIAGE, PLAN, PLAN_REVIEW, IMPLEMENT.format(n=1), TASK_REVIEW.format(n=1), IMPLEMENT.format(n=2),
        TASK_REVIEW.format(n=2), VERIFY, BRANCH_REVIEW, VULN_REVIEW]
    worktree = Path(run.state["worktree"])
    assert (worktree / _plan_path(flow_repo)).read_text(encoding="utf-8").startswith("# Plan: upgrade requests")
    [committed] = [e for e in flow_repo.events(run, "step_committed") if e["key"] == PLAN]
    assert run_git(worktree, "log", "-1", "--format=%s", committed["sha"]).strip() == f"Plan the {SLUG} upgrade"
    probes = [(e["key"], e["expect"], e["ok"]) for e in flow_repo.events(run, "expectation_checked")]
    assert probes[:2] == [(RED, "advisory_present", True), (GREEN_KEY, "advisory_cleared", True)]


def test_a_major_run_resumed_after_plan_approval_finds_its_plan(flow_repo, gh_alerts):
    run = _major_run(flow_repo, gh_alerts)
    assert _go(flow_repo, run) == "awaiting_approval"
    hitl.approve(run, "plan", by="me")
    plan = _plan_path(flow_repo)
    ctx = conditions.make_ctx(flow_repo.cfg, Path(run.state["worktree"]), "vuln", run.state["params"], run)
    assert ctx.values["plan"] == plan and ctx.values["plan_target"] == plan
    assert _agent_steps(flow_repo) == [TRIAGE, PLAN, PLAN_REVIEW]  # nothing of the build ran yet
    assert _go(flow_repo, run) == "done"  # a later turn, as `resume` runs it
    assert [s for s in _agent_steps(flow_repo) if "/vuln_build/" in s] == [
        IMPLEMENT.format(n=1), TASK_REVIEW.format(n=1), IMPLEMENT.format(n=2), TASK_REVIEW.format(n=2)]
    assert [e["key"] for e in flow_repo.events(run, "step_started")].count(PLAN) == 1


def test_a_resumed_major_build_redoes_nothing(flow_repo, gh_alerts):
    blocked = {"result": {"status": "blocked", "summary": "stuck"}}
    adapted = {"write": {"app.py": "import requests\n"}, **vl._done("adapted")}
    run = _major_run(flow_repo, gh_alerts, **{IMPLEMENT.format(n=2): [blocked, adapted]})
    assert _go(flow_repo, run) == "awaiting_approval"
    hitl.approve(run, "plan", by="me")
    assert _go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["key"] == IMPLEMENT.format(n=2)
    hitl.approve(run, IMPLEMENT.format(n=2), by="me")
    assert _go(flow_repo, run) == "done"
    red = [e for e in flow_repo.events(run, "expectation_checked") if e["key"] == RED]
    assert len(red) == 1
    assert _agent_steps(flow_repo).count(IMPLEMENT.format(n=1)) == 1
    assert _agent_steps(flow_repo).count(TASK_REVIEW.format(n=1)) == 1


def test_a_minor_run_keeps_todays_path(flow_repo, gh_alerts):
    patch = {"write": {"requirements.txt": FIXED}, **vl._done("bumped requests")}
    run = _major_run(flow_repo, gh_alerts, "minor", **{"build/patch": [patch]})
    assert _go(flow_repo, run) == "done"
    assert not [s for s in _agent_steps(flow_repo) if s.startswith("plan/")]
    assert "plan" not in [e["phase"] for e in flow_repo.events(run, "phase_approval_raised")]
    assert _agent_steps(flow_repo) == [TRIAGE, "build/patch", VERIFY, VULN_REVIEW]
    skipped = {e["key"] for e in flow_repo.events(run, "step_skipped")}
    assert {GREEN_KEY, BRANCH_REVIEW, "build/vuln_build", PLAN, PLAN_REVIEW} <= skipped
    assert [e["expect"] for e in flow_repo.events(run, "expectation_checked")][:2] == [
        "advisory_present", "advisory_cleared"]


@pytest.mark.parametrize("bump,status", [("major", "missing"), ("minor", "not_applicable")])
def test_conformance_reports_a_major_run_missing_its_plan_approval_and_branch_review(flow_repo, gh_alerts, bump,
                                                                                      status):
    run = vl._at_ship(flow_repo, patch={"policy": {"enforce": "report"}})
    run.emit("triage_rendered", key=TRIAGE, path="x", facts={**TRIAGE_FACTS, "bump": bump})
    assert _go(flow_repo, run) == "done"
    [checked] = flow_repo.events(run, "conformance_checked")
    found = {o["id"]: o["status"] for o in checked["obligations"]}
    assert (found["vuln_plan_approved"], found["vuln_branch_reviewed"]) == (status, status)
    assert checked["passed"] is (bump == "minor") and checked["enforce"] == "report"


def test_a_listed_vuln_lane_skips_the_merge_of_a_major_run(flow_repo, gh_alerts, monkeypatch, tmp_path):
    vl._ci_checks(monkeypatch, tmp_path, vl.CI_PASS)
    _fail_conformance(monkeypatch, passed=True)  # so that the major-bump door, not conformance, stops the merge
    patch = {**vl.CI_PATCH, "ci": {**vl.CI_PATCH["ci"], "auto_merge": ["vuln"]}}
    run = vl._at_ship(flow_repo, patch=patch, autopilot=True)  # a manifest-only patch
    run.emit("triage_rendered", key=TRIAGE, path="x", facts={**TRIAGE_FACTS, "bump": "major"})
    assert _go(flow_repo, run) == "done"
    [skip] = skips(flow_repo, run)
    assert skip["reason"] == "vuln_major_bump"
    assert not [c for c in vl._gh_calls(gh_alerts) if c[:2] == ["pr", "merge"]]


# ----------------------------------------------------------------------------- the path follows the risk

SHORT_LINE = "Path: short (major bump of a development, transitive package)"
RUNTIME_LINE = "Path: full (major bump: scope 'runtime', relationship 'transitive')"
PATCHED = {"write": {"requirements.txt": FIXED}, **vl._done("bumped requests")}


def _alert_of(gh_alerts, scope: str) -> None:
    """Alert 42 as GitHub gives it for a transitive dependency of `scope`."""
    alert = copy.deepcopy(VULN_ALERT)
    alert["dependency"].update(scope=scope, relationship="transitive")
    gh_alerts.write([alert])


def test_a_development_transitive_major_takes_the_short_path(flow_repo, gh_alerts):
    _alert_of(gh_alerts, "development")
    run = _major_run(flow_repo, gh_alerts, **{"build/patch": [PATCHED]})
    assert _go(flow_repo, run) == "done"
    assert _agent_steps(flow_repo) == [TRIAGE, "build/patch", VERIFY, VULN_REVIEW]
    assert "plan" not in [e["phase"] for e in flow_repo.events(run, "phase_approval_raised")]
    assert not [k for k in _finished(flow_repo, run) if k.startswith("plan/")]
    assert not (Path(run.state["worktree"]) / _plan_path(flow_repo)).exists()
    assert {PLAN, PLAN_REVIEW, "build/vuln_build", BRANCH_REVIEW} <= {
        e["key"] for e in flow_repo.events(run, "step_skipped")}


def test_major_path_full_keeps_todays_path(flow_repo, gh_alerts):
    _alert_of(gh_alerts, "development")
    run = _major_run(flow_repo, gh_alerts, settings={"vuln": {"major_path": "full"}})
    assert _go(flow_repo, run) == "awaiting_approval"
    assert [e["phase"] for e in flow_repo.events(run, "phase_approval_raised")][-1] == "plan"
    assert _agent_steps(flow_repo) == [TRIAGE, PLAN, PLAN_REVIEW]


def test_auto_merge_still_refuses_a_short_path_major(flow_repo, gh_alerts, monkeypatch, tmp_path):
    vl._ci_checks(monkeypatch, tmp_path, vl.CI_PASS)
    _fail_conformance(monkeypatch, passed=True)
    patch = {**vl.CI_PATCH, "ci": {**vl.CI_PATCH["ci"], "auto_merge": ["vuln"]}}
    run = vl._at_ship(flow_repo, patch=patch, autopilot=True)
    target = {"ecosystem": "pip", "package": "requests", "manifest": "requirements.txt", "scope": "development",
              "relationship": "transitive", "skip": "", "facts": {**TRIAGE_FACTS, "bump": "major"}}
    run.emit("triage_rendered", key=TRIAGE, path="x", facts=target["facts"], targets=[target])
    ctx = conditions.make_ctx(flow_repo.cfg, Path(run.state["worktree"]), "vuln", run.state["params"], run)
    assert conditions.evaluate(flow_repo.cfg, "major_bump", ctx).value is False  # the short path
    assert _go(flow_repo, run) == "done"
    [skip] = skips(flow_repo, run)
    assert skip["reason"] == "vuln_major_bump"
    assert not [c for c in vl._gh_calls(gh_alerts) if c[:2] == ["pr", "merge"]]


@pytest.mark.parametrize("scope, line", [("development", SHORT_LINE), ("runtime", RUNTIME_LINE)])
def test_triage_md_names_the_path_and_its_reason(flow_repo, gh_alerts, scope, line):
    _alert_of(gh_alerts, scope)
    run = _major_run(flow_repo, gh_alerts)
    for text in (_text(run), pipeline.approval_text(flow_repo.cfg, run, "define")):
        assert [ln for ln in text.splitlines() if ln.startswith("Path:")] == [line]


def _transitive(target, scope: str):
    return replace(target, scope=scope, relationship="transitive")


def test_a_batch_has_a_path_line_under_each_major_target_and_one_for_the_run(flow_repo):
    django = _target("django", "requirements.txt", 60, GHSA)
    targets = (_transitive(REQUESTS, "development"), _transitive(FLASK, "runtime"), django)
    run = _batch_triaged(flow_repo, [{**OF_REQUESTS, "target_version": "3.0.0", "bump": "major"}, OF_FLASK,
                                     _entry("django", "requirements.txt")], targets)
    blocks = {name.split()[0]: [ln for ln in rows.splitlines() if ln.startswith("Path:")]
              for name, rows in _blocks(run).items()}
    assert blocks == {"requests": [SHORT_LINE], "flask": [RUNTIME_LINE], "django": []}
    before = _text(run).split("\n### ")[0]
    assert [ln for ln in before.splitlines() if ln.startswith("Path:")] == [RUNTIME_LINE]


def test_the_run_line_is_the_path_after_the_approval(flow_repo):
    targets = (_transitive(REQUESTS, "development"), _transitive(FLASK, "runtime"))
    run = _batch_triaged(flow_repo, [{**OF_REQUESTS, "target_version": "3.0.0", "bump": "major"},
                                     {**OF_FLASK, "skip": "no safe path"}], targets)
    before = _text(run).split("\n### ")[0]
    assert [ln for ln in before.splitlines() if ln.startswith("Path:")] == [SHORT_LINE]
    assert RUNTIME_LINE in _blocks(run)["flask (pip) in web/requirements.txt"].splitlines()

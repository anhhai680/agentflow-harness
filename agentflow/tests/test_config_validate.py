"""Issue #182: the config validator lives in `config_validate*.py`, not in `config.py`."""
from __future__ import annotations

import ast
import copy
import subprocess
import sys
import types
from pathlib import Path

import pytest
import yaml
from conftest import add_vuln_lane, run_git, user_config_file

import agentflow.config
from agentflow import config_validate_rules, integrations_run, layers, vuln_policy
from agentflow.config import Issue, load_config
from agentflow.config_validate import WORK_SOURCE_DEPRECATED, _Validator, validate, validate_usage
from agentflow.config_validate_hosts import _HostChecks
from agentflow.config_validate_lanes import _LaneChecks
from agentflow.config_validate_steps import _StepChecks

ROOT = Path(__file__).resolve().parents[2]
FILES = sorted((ROOT / "agentflow").glob("config_validate*.py"))

METHODS = {  # _Validator's 95 methods at 7f5171a2, in config.py order, plus the checks added since
    "gate_needs", "lockfiles_set",  # issue #306: `gates.<name>.needs` and `gate_sets.lockfiles`
    "__init__", "add", "error", "condition", "conditions", "skill", "prompt", "steps", "unique_ids", "_walk",
    "templates", "brief_overrides", "prompt_drift", "brief", "step", "repeat", "branch", "gates", "small_plan", "batch",
    "project", "agent_rules", "paths", "work_source", "specs_source", "backlog_source", "_backlog_path",
    "backlog_policy", "skills_map", "removed_defaults", "env_inherit", "budgets", "agents", "caps", "read_only_roles",
    "claude_session", "gate_definitions", "affected", "bug_lane", "vuln_lane", "phases", "reconcile_placement",
    "reconcile_steps", "reconcile_order", "lanes", "approval_note", "phase_model", "effort", "context", "memory",
    "graph", "verify", "feature_map", "step_head_context", "issue_policy", "preflight", "guardrails", "watchdog",
    "parallel", "slots", "usage", "vuln", "issue_sync", "policy", "route", "_route_skip", "lessons", "lesson_checks",
    "approval", "autonomy", "keep_mergeable", "auto_merge", "ramp", "hitl", "early_pr_after", "precedent_mode",
    "non_blocking_severities", "overlays", "dashboard", "power", "workspace", "personal_in_pack", "integrations", "host_keys",
    "boards_keys", "boards_finding_type", "claim_ref_on_azure_repos", "boards_sync_keys", "boards_sync_lanes",
    "user_connections", "connection_for_repo", "keychain_tool", "az_tool", "github_token", "pat_values", "backlog",
}

MOVED_NAMES = [
    "_Validator", "validate", "validate_usage", "deprecation_notes", "WORK_SOURCE_DEPRECATED", "_lane_step_ids",
    "_walk_steps", "_lane_finish_syncs", "_all_step_ids", "_condition_names", "_find_cycle", "_find_keys",
    "_graph_pattern_problem", "_label_problem", "_same_label", "_bad_source_path",
]


def _methods(cls: type) -> set[str]:
    return {name for name, value in cls.__dict__.items() if isinstance(value, types.FunctionType)}


def test_config_no_longer_has_the_validator():
    still_there = [name for name in MOVED_NAMES if hasattr(agentflow.config, name)]
    assert still_there == []


def test_every_validator_file_is_under_1000_lines():
    assert len(FILES) == 8
    too_long = {f.name: n for f in FILES if (n := len(f.read_text(encoding="utf-8").splitlines())) >= 1000}
    assert too_long == {}


def test_no_inline_imports():
    inline = []
    for f in FILES:
        tree = ast.parse(f.read_text(encoding="utf-8"))
        top = {id(node) for node in tree.body}
        inline += [f"{f.name}:{n.lineno}" for n in ast.walk(tree)
                   if isinstance(n, ast.Import | ast.ImportFrom) and id(n) not in top]
    assert inline == []


def test_mixin_methods_are_unique_and_validator_defines_three():
    sets = [_methods(c) for c in (_StepChecks, _LaneChecks, _HostChecks)]
    assert not (sets[0] & sets[1]) and not (sets[0] & sets[2]) and not (sets[1] & sets[2])
    assert _methods(_Validator) == {"__init__", "add", "error"}
    assert not any("__init__" in s for s in sets)


def test_no_method_was_dropped():
    assert len(METHODS) == 98
    union = _methods(_Validator) | _methods(_StepChecks) | _methods(_LaneChecks) | _methods(_HostChecks)
    assert union == METHODS


@pytest.mark.parametrize("first", [
    "agentflow.governor", "agentflow.module_queue", "agentflow.retro", "agentflow.reverts_run",
    "agentflow.config_edit", "agentflow.dashboard", "agentflow.flow", "agentflow.pipeline",
])
def test_import_orders_are_cycle_safe(first):
    def run(order: list[str]) -> subprocess.CompletedProcess:
        code = f"import sys; sys.path.insert(0, {str(ROOT)!r}); " + "; ".join(f"import {m}" for m in order)
        return subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=120)

    forward = run([first, "agentflow.config_validate"])
    assert forward.returncode == 0, forward.stderr
    reverse = run(["agentflow.config_validate", first])
    assert reverse.returncode == 0, reverse.stderr


def test_validate_accepts_a_str_repo(tmp_cfg):
    path = tmp_cfg({})
    assert validate(load_config(path), str(path.parent.parent)) == validate(load_config(path), path.parent.parent)


def test_results_are_config_issues(tmp_cfg):
    path = tmp_cfg({"workspace": {"roots": ["rel"]}})
    found = validate(load_config(path), path.parent.parent)
    assert found and all(isinstance(i, Issue) for i in found)
    assert any(i.level == "error" for i in found)


def test_validate_usage_reads_no_repo(tmp_cfg, tmp_path, monkeypatch):
    cfg = load_config(tmp_cfg({}))
    monkeypatch.chdir(tmp_path)  # not a git repo
    assert [i for i in validate_usage(cfg) if i.level == "error"] == []


def test_deprecation_template_has_one_kind_field():
    assert "specs" in WORK_SOURCE_DEPRECATED.format(kind="specs")


def _pin_issues(path: Path) -> tuple[object, list[Issue]]:
    cfg = load_config(path)
    return cfg, [i for i in validate(cfg, path.parent.parent) if i.path == "vuln.transitive_pin"]


@pytest.mark.parametrize("value,loads,level,text", [
    ("required", "required", None, ""), ("off", "off", None, ""), (None, "required", None, ""),
    (False, "off", "warning", '"off"'), ("never", "never", "error", 'must be `required` or `"off"`'),
    (True, "True", "error", 'must be `required` or `"off"`')])
def test_transitive_pin_values(tmp_cfg, value, loads, level, text):
    def edit(data):
        add_vuln_lane(data)
        data["vuln"] = {"transitive_pin": value}

    cfg, found = _pin_issues(tmp_cfg(edit))
    assert cfg.vuln.transitive_pin == loads
    assert [i.level for i in found] == ([level] if level else [])
    assert all(text in i.message for i in found)


def test_transitive_pin_without_the_vuln_lane_warns_only_when_set(tmp_cfg):
    cfg, found = _pin_issues(tmp_cfg({}))
    assert "vuln" not in cfg.lanes and found == []
    _, found = _pin_issues(tmp_cfg({"vuln": {"transitive_pin": "required"}}))
    assert [i.level for i in found] == ["warning"] and "`lanes`" in found[0].message


def _major_path_issues(path: Path) -> tuple[object, list[Issue]]:
    cfg = load_config(path)
    return cfg, [i for i in validate(cfg, path.parent.parent) if i.path == "vuln.major_path"]


@pytest.mark.parametrize("value, bad", [("by_risk", False), ("full", False), ("short", True), ("", True), (True, True)])
def test_major_path_values(tmp_cfg, value, bad):
    def edit(data):
        add_vuln_lane(data)
        data["vuln"] = {"major_path": value}

    cfg, found = _major_path_issues(tmp_cfg(edit))
    assert cfg.vuln.major_path == str(value)
    assert [(i.level, i.message) for i in found] == ([("error", "must be `by_risk` or `full`")] if bad else [])


def test_major_path_defaults_to_by_risk(tmp_cfg):
    def edit(data):
        add_vuln_lane(data)
        data.pop("vuln", None)

    cfg, found = _major_path_issues(tmp_cfg(edit))
    assert cfg.vuln.major_path == "by_risk" and found == []


def test_major_path_without_the_vuln_lane_warns_only_when_set(tmp_cfg):
    cfg, found = _major_path_issues(tmp_cfg({}))
    assert "vuln" not in cfg.lanes and found == []
    _, found = _major_path_issues(tmp_cfg({"vuln": {"major_path": "full"}}))
    assert [i.level for i in found] == ["warning"] and "`lanes`" in found[0].message


def test_dependency_files_cover_nuget_and_shrinkwrap(tmp_cfg):
    globs = load_config(tmp_cfg({})).vuln.dependency_files
    assert globs == vuln_policy.DEPENDENCY_FILES
    assert {"**/Directory.Packages.props", "**/Directory.Build.props", "**/*.csproj", "**/*.fsproj", "**/*.vbproj",
            "**/packages.lock.json", "**/npm-shrinkwrap.json"} <= set(globs)


def sparse(tmp_path: Path, **extra) -> Path:
    """A pack that writes no workflow of its own, so its steps are the engine's."""
    path = tmp_path / ".agentflow" / "config.yaml"
    path.parent.mkdir()
    pack = {"version": 2, "engine": ">=3,<4", "starter": "python-uv", "gates_confirmed": True, **extra}
    path.write_text(yaml.safe_dump(pack), encoding="utf-8")
    return path


def lane_errors(path: Path) -> list[str]:
    return [i.path for i in validate(load_config(path), path.parent.parent)
            if i.level == "error" and i.message.endswith("is not in `lanes`")]


def setup_step() -> dict:
    """The engine's `verify/setup` gate step, with `lanes: [feature, vuln]`."""
    step = copy.deepcopy(layers.base_layers(None)[0].data["phases"]["verify"]["steps"][0])
    return {**step, "lanes": ["feature", "vuln"]}


def record_step() -> dict:
    """The engine's `record_step`, with `lanes: [vuln]`."""
    return {**copy.deepcopy(layers.base_layers(None)[0].data["record_step"]), "lanes": ["vuln"]}


@pytest.mark.parametrize("host", ["plain", "gitlab"])
def test_inherited_steps_may_name_a_lane_the_pack_leaves_out(tmp_path, monkeypatch, host):
    run_git(tmp_path, "init", "-q", "-b", "main")
    if host == "gitlab":
        connection = {"path": "contoso", "token": "env:GL_PAT"}
        user_config_file().write_text(yaml.safe_dump({"gitlab": {"enabled": True, "connections": [connection]}}),
                                      encoding="utf-8")
        monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: "https://gitlab.com/contoso/web.git")
    path = sparse(tmp_path, lanes=["feature", "bug"])
    assert load_config(path).hosts.forge == ("gitlab" if host == "gitlab" else "github")
    assert lane_errors(path) == []


def test_a_packs_own_steps_are_still_checked(tmp_path):
    path = sparse(tmp_path, lanes=["feature", "bug"], phases={"verify": {"steps": [setup_step()]}})
    assert lane_errors(path) == ["phases.verify.steps[0].lanes"]


def test_an_inherited_lane_the_engine_does_not_name_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(config_validate_rules, "_engine_lanes", lambda: frozenset({"feature", "bug"}))
    assert lane_errors(sparse(tmp_path, lanes=["feature", "bug"]))


def test_a_step_outside_the_phases_is_still_checked(tmp_path):
    path = sparse(tmp_path, lanes=["feature", "bug"], record_step=record_step())
    assert lane_errors(path) == ["record_step.lanes"]


# --------------------------------------------------------------------------- the late review's entries in `ship`


def test_the_defaults_carry_the_two_entries(tmp_path):
    run_git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / ".claude").mkdir()  # the bug lane's test command needs an allow rule, or that warns instead
    (tmp_path / ".claude" / "settings.json").write_text('{"permissions": {"allow": ["Bash(uv *)"]}}', encoding="utf-8")
    cfg = load_config(sparse(tmp_path))  # no `phases:` of its own
    steps = {step.type: step for step in cfg.phases["ship"].steps}
    for kind, step_id in (("finish", "late_review"), ("ci", "ci_late_review")):
        review = steps[kind].review
        assert (review.id, review.role, review.prompt) == (step_id, "review", "late_review.md")
    assert [issue for issue in validate(cfg, tmp_path) if issue.level == "warning"] == []


def test_a_pack_without_the_entries_gets_no_warning(pack_repo_python):
    cfg = load_config(pack_repo_python / ".agentflow" / "config.yaml")  # its own `phases:`, no `review:` under `ship`
    steps = {step.id: step for step in cfg.phases["ship"].steps}
    assert (steps["finish"].review, steps["ci"].review) == (None, None)
    assert [issue for issue in validate(cfg, pack_repo_python) if issue.level == "warning"] == []


def test_the_same_id_twice_is_refused(tmp_cfg):
    def both(data: dict) -> None:
        for step in data["phases"]["ship"]["steps"]:
            step["review"] = {"id": "late_review", "skill": "requesting-code-review", "role": "review",
                              "prompt": "late_review.md"}

    path = tmp_cfg(both)
    errors = [issue.message for issue in validate(load_config(path), path.parent.parent) if issue.level == "error"]
    assert "duplicate step id 'late_review'" in errors

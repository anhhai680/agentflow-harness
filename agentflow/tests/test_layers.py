"""`layers`: the merge of the config layers, `null` deletion, phase knobs, and the user file's personal-only rule."""

from __future__ import annotations

import copy
import time
from pathlib import Path

import pytest
import yaml

from agentflow import layers
from agentflow.layers import (
    Layer, LayerError, WorkspaceSettings, check_user, load_user_settings, merge, origin_of, owns_workflow,
    workspace_settings,
)

USER_FILE = Path("/home/dev/.config/agentflow/config.yaml")


def L(name: str, data: dict) -> Layer:
    return Layer(name, data, None)


def workflow() -> dict:
    return {
        "lanes": {"feature": {"phases": ["build", "verify"]}},
        "phases": {"build": {"steps": [{"skill": "x"}], "model": "m"}, "verify": {"steps": [{"gate": "g"}]}},
    }


def pack_with_agents() -> dict:
    return {"agents": {"claude": {"command": ["claude"], "models": {"build": "opus"}}}}


def test_mappings_merge_and_lists_replace():
    low = L("engine", {"defaults": {"a": 1, "b": 2}, "list": [1, 2], "x": {"y": 1}, "t": 1})
    high = L("project", {"defaults": {"b": 3, "c": 4}, "list": [9], "x": 5, "t": {"k": 1}})
    merged, origins = merge([low, high])
    assert merged == {"defaults": {"a": 1, "b": 3, "c": 4}, "list": [9], "x": 5, "t": {"k": 1}}
    assert origins[("defaults", "a")] == "engine"
    assert origins[("defaults", "b")] == "project"
    assert origins[("defaults", "c")] == "project"
    assert origins[("list",)] == "project"
    assert origins[("x",)] == "project" and ("x", "y") not in origins  # the mismatched type replaced the mapping
    assert origins[("t", "k")] == "project" and ("t",) not in origins


def test_empty_containers_are_values_and_empty_mapping_is_a_leaf():
    low = L("engine", {"a": {"k": 1}, "b": [1], "c": 1})
    high = L("project", {"a": {}, "b": [], "c": {}, "d": {}})
    merged, origins = merge([low, high])
    assert merged == {"a": {"k": 1}, "b": [], "c": {}, "d": {}}  # merging {} into a mapping changes nothing
    assert origins[("a", "k")] == "engine"
    assert origins[("b",)] == "project" and origins[("c",)] == "project" and origins[("d",)] == "project"


def test_null_deletes_a_lower_key():
    low = L("engine", {"agents": {"claude": {"a": 1}, "codex": {"b": 2}}, "gates": {"g": {"run": "x"}}, "keep": 1})
    high = L("project", {"agents": {"codex": None}, "gates": None, "never": None})
    merged, origins = merge([low, high])
    assert merged == {"agents": {"claude": {"a": 1}}, "keep": 1}
    assert not any(k[0] == "gates" or k[:2] == ("agents", "codex") for k in origins)
    assert origins[("agents", "claude", "a")] == "engine"
    # a deleted key can be set again by a still higher layer
    merged, origins = merge([low, high, L("user", {"gates": {"g": {"run": "y"}}})])
    assert merged["gates"] == {"g": {"run": "y"}} and origins[("gates", "g")] == "user"


def test_merge_never_mutates_or_shares_its_inputs():
    low_data = {"a": {"list": [1, {"n": 1}], "m": {"deep": {"x": 1}}}, "gates": {"g": {"run": ["a"]}}}
    high_data = {"a": {"list2": [3], "m": {"deep": {"y": 2}}}, "gates": {"h": {"run": ["b"], "env": {"k": "v"}}},
                 "record_step": {"skill": "s", "args": [1]}, "e": {}}
    low, high = L("engine", low_data), L("project", high_data)
    low_before, high_before = copy.deepcopy(low_data), copy.deepcopy(high_data)
    merged, _ = merge([low, high])
    assert low_data == low_before and high_data == high_before
    assert merged["a"]["list"] is not low_data["a"]["list"]
    assert merged["a"]["list"][1] is not low_data["a"]["list"][1]
    assert merged["a"]["m"]["deep"] is not low_data["a"]["m"]["deep"]
    assert merged["a"]["list2"] is not high_data["a"]["list2"]
    assert merged["gates"]["g"] is not low_data["gates"]["g"]
    assert merged["gates"]["g"]["run"] is not low_data["gates"]["g"]["run"]
    assert merged["gates"]["h"]["env"] is not high_data["gates"]["h"]["env"]
    assert merged["record_step"] is not high_data["record_step"]
    assert merged["record_step"]["args"] is not high_data["record_step"]["args"]
    assert merged["e"] is not high_data["e"]
    merged["a"]["list"].append(99)  # changing the result later leaves the inputs alone
    merged["gates"]["g"]["run"].append("z")
    assert low_data == low_before and high_data == high_before
    # a single layer's data isn't shared either
    solo, _ = merge([low])
    assert solo == low_before and solo["a"] is not low_data["a"]


def test_a_named_condition_and_a_gate_are_replaced_whole():
    low = L("engine", {
        "conditions": {"c": {"all": ["a"], "extra": 1}, "keep": {"x": 1}},
        "gates": {"g": {"run": "old", "timeout": 5}, "keep": {"run": "k"}},
        "record_step": {"skill": "old", "model": "m"},
        "resolve_step": {"skill": "r", "model": "m"},
    })
    high = L("project", {
        "conditions": {"c": {"any": ["b"]}},
        "gates": {"g": {"run": "new"}},
        "record_step": {"skill": "new"},
        "resolve_step": {},
    })
    merged, origins = merge([low, high])
    assert merged["conditions"] == {"c": {"any": ["b"]}, "keep": {"x": 1}}
    assert merged["gates"] == {"g": {"run": "new"}, "keep": {"run": "k"}}
    assert merged["record_step"] == {"skill": "new"}
    assert merged["resolve_step"] == {}
    assert origins[("conditions", "c")] == "project" and ("conditions", "c", "all") not in origins
    assert origins[("gates", "g")] == "project" and ("gates", "g", "timeout") not in origins
    assert origins[("conditions", "keep")] == "engine"  # a whole entry is the leaf
    assert origins[("record_step",)] == "project" and origins[("resolve_step",)] == "project"


def test_a_layer_with_steps_drops_the_lower_workflow():
    low = L("engine", {**workflow(), "ci": {"wait": True}, "skills": {"map": {"a": "b"}}, "autonomy": {"x": 1},
                       "conditions": {"c": {"all": []}}, "record_step": {"skill": "r"}, "defaults": {"k": 1}})
    high = L("project", {
        "lanes": {"bug": {"phases": ["fix"]}},
        "phases": {"fix": {"steps": [{"skill": "f"}]}},
        "ci": {"timeout": 3},
    })
    merged, origins = merge([low, high])
    assert merged["lanes"] == {"bug": {"phases": ["fix"]}}
    assert merged["phases"] == {"fix": {"steps": [{"skill": "f"}]}}
    assert merged["ci"] == {"timeout": 3}  # the lower `ci` was dropped, not merged
    for gone in ("conditions", "record_step", "autonomy", "skills"):
        assert gone not in merged and not any(k[0] == gone for k in origins)
    assert merged["defaults"] == {"k": 1} and origins[("defaults", "k")] == "engine"  # not a workflow key
    assert origins[("lanes", "bug", "phases")] == "project"
    assert not any(k[:2] == ("phases", "build") for k in origins)


def test_a_layer_with_steps_and_no_lanes_is_an_error():
    low = L("engine", workflow())
    with pytest.raises(LayerError) as err:
        merge([low, L("project", {"phases": {"fix": {"steps": []}}})])
    assert err.value.path == "lanes"
    assert "also writes `lanes`" in err.value.message
    assert owns_workflow({"phases": {"fix": {"steps": []}}})
    assert not owns_workflow({"phases": {"build": {"model": "x"}}})
    assert not owns_workflow({"phases": "x"}) and not owns_workflow({"phases": {"a": None}}) and not owns_workflow({})


def test_a_phase_knob_merges_into_the_lower_workflow():
    merged, origins = merge([L("engine", workflow()), L("project", {"phases": {"build": {"needs_approval": True}}})])
    assert merged["phases"]["build"] == {"steps": [{"skill": "x"}], "model": "m", "needs_approval": True}
    assert origins[("phases", "build", "needs_approval")] == "project"
    assert origins[("phases", "build", "model")] == "engine"
    # a knob can be removed with null, and an empty `phases` changes nothing
    merged, _ = merge([L("engine", workflow()), L("project", {"phases": {"build": {"model": None}}})])
    assert "model" not in merged["phases"]["build"]
    merged, _ = merge([L("engine", workflow()), L("project", {"phases": {}})])
    assert merged["phases"] == workflow()["phases"]


@pytest.mark.parametrize("phases", [None, [], "x", {"build": None}, {"build": 3}, {"deploy": {"model": "x"}},
                                    {"build": {"skip_if": "x"}}])
def test_a_phase_adjustment_that_is_not_a_knob_is_an_error(phases):
    with pytest.raises(LayerError) as err:
        merge([L("engine", workflow()), L("project", {"phases": phases})])
    expected = {
        "phases": "phases", "x": "phases", "deploy": "phases.deploy", "skip_if": "phases.build.skip_if",
    }
    if phases is None or isinstance(phases, (list, str)):
        assert err.value.path == "phases"
    elif "deploy" in phases:
        assert err.value.path == "phases.deploy"
    elif phases["build"] is None or phases["build"] == 3:
        assert err.value.path == "phases.build"
    else:
        assert err.value.path == expected["skip_if"]
    assert "whole workflow" in err.value.message


def test_a_phase_adjustment_with_no_workflow_below_is_an_error():
    with pytest.raises(LayerError) as err:
        merge([L("project", {"phases": {"build": {"model": "x"}}})])
    assert err.value.path == "phases.build"


def test_the_user_layer_overrides_the_pack_for_personal_keys():
    lower = {**pack_with_agents(), "defaults": {"run_budget_usd": 5, "task_budget_usd": 1},
             "hitl": {"notify": "x", "remind_after_h": 2}, "dashboard": {"port": 1, "host": "127.0.0.1"}}
    user = {"agents": {"claude": {"models": {"build": "sonnet"}}}, "defaults": {"run_budget_usd": 9},
            "hitl": {"notify": "y", "remind_after_h": 4}, "dashboard": {"port": 8000}}
    check_user(user, lower, USER_FILE)
    merged, origins = merge([L("project", lower), L("user", user)])
    assert merged["agents"]["claude"]["models"] == {"build": "sonnet"}
    assert merged["agents"]["claude"]["command"] == ["claude"]
    assert merged["defaults"] == {"run_budget_usd": 9, "task_budget_usd": 1}
    assert merged["dashboard"] == {"port": 8000, "host": "127.0.0.1"}
    assert origins[("dashboard", "port")] == "user" and origins[("dashboard", "host")] == "project"
    assert origins[("agents", "claude", "command")] == "project"
    check_user({}, lower, USER_FILE)  # an empty file is fine


def test_the_usage_window_keys_are_personal_settings():
    assert "usage.*" in layers.USER_KEYS
    engine = yaml.safe_load(layers.ENGINE_DEFAULTS.read_text(encoding="utf-8"))
    pack = {"usage": {"five_hour_hard": 0.9}}
    user = {"usage": {"five_hour_soft": 0.6, "governor": "observe"}}
    lower, _ = merge([L("engine", {"usage": engine["usage"]}), L("project", pack)])
    check_user(user, lower, USER_FILE)
    with pytest.raises(LayerError):
        check_user({"usage": {"soft": 0.6}}, lower, USER_FILE)  # a typo is refused, not carried
    merged, origins = merge([L("engine", {"usage": engine["usage"]}), L("project", pack), L("user", user)])
    assert merged["usage"] == {"governor": "observe", "five_hour_soft": 0.6, "five_hour_hard": 0.9,
                               "seven_day_soft": 0.85, "finish_first": True}
    assert origins[("usage", "five_hour_soft")] == "user" and origins[("usage", "governor")] == "user"
    assert origins[("usage", "five_hour_hard")] == "project" and origins[("usage", "finish_first")] == "engine"


def test_the_hard_budget_is_a_personal_setting():
    assert "defaults.run_budget_hard_usd" in layers.USER_KEYS
    user = {"defaults": {"run_budget_hard_usd": 40}}
    check_user(user, {"defaults": {"run_budget_usd": 5}}, USER_FILE)
    merged, origins = merge([L("project", {"defaults": {"run_budget_usd": 5}}), L("user", user)])
    assert merged["defaults"] == {"run_budget_usd": 5, "run_budget_hard_usd": 40}
    assert origins[("defaults", "run_budget_hard_usd")] == "user"


def test_a_user_model_for_one_role_is_personal():
    check_user({"agents": {"claude": {"models": {"build": "sonnet"}}}}, pack_with_agents(), USER_FILE)
    merged, origins = merge([L("project", pack_with_agents()),
                             L("user", {"agents": {"claude": {"models": {"build": "sonnet"}}}})])
    assert merged["agents"]["claude"]["models"] == {"build": "sonnet"}
    assert origins[("agents", "claude", "models", "build")] == "user"


def nested(dotted: str, value="x") -> dict:
    out: dict = {}
    node = out
    parts = dotted.split(".")
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value
    return out


@pytest.mark.parametrize("key", ["gates.x.run", "agents.claude.command", "guardrails.forbidden_paths",
                                 "phases.build.needs_approval", "dashboard", "policy.enforce",
                                 "policy.obligations.verified"])
def test_the_user_layer_refuses_anything_not_personal(key):
    lower = {**pack_with_agents(), "dashboard": {"port": 1}}
    with pytest.raises(LayerError) as err:
        check_user(nested(key), lower, USER_FILE)
    assert err.value.path == f"{USER_FILE}: {key}"
    assert err.value.message == "not a personal setting; set it in the pack"
    assert str(USER_FILE) in str(err.value) and key in str(err.value)


def test_the_user_layer_refuses_a_command_alongside_a_personal_key():
    user = {"agents": {"claude": {"models": {"build": "x"}, "command": ["evil"]}}}
    with pytest.raises(LayerError) as err:
        check_user(user, pack_with_agents(), USER_FILE)
    assert err.value.path.endswith("agents.claude.command")
    with pytest.raises(LayerError):
        check_user({"gates": None}, pack_with_agents(), USER_FILE)  # a null is a key too
    with pytest.raises(LayerError):
        check_user({"dashboard": {}}, {"dashboard": {"port": 1}}, USER_FILE)  # an empty mapping is not `dashboard.port`


def test_the_user_layer_cannot_create_an_agent():
    with pytest.raises(LayerError) as err:
        check_user({"agents": {"codex": {"models": {"build": "x"}}}}, pack_with_agents(), USER_FILE)
    assert err.value.path == f"{USER_FILE}: agents.codex.models.build"
    assert err.value.message == "no agent `codex` in the pack"
    with pytest.raises(LayerError):
        check_user({"agents": {"claude": {"models": {}}}}, {}, USER_FILE)  # no `agents` at all below


def test_origin_of_finds_the_layer_for_a_dotted_error_path():
    origins = {("gates", "g"): "project", ("defaults", "a"): "engine", ("phases", "build", "model"): "user",
               ("phases",): "starter:go"}
    assert origin_of(origins, "gates.g") == "project"
    assert origin_of(origins, "gates.g.run") == "project"  # below a whole entry
    assert origin_of(origins, "defaults.a") == "engine"
    assert origin_of(origins, "phases.build.model.x") == "user"  # the longest leaf wins over `phases`
    assert origin_of(origins, "phases.verify") == "starter:go"
    assert origin_of(origins, "gates") is None and origin_of(origins, "nope.x") is None
    assert origin_of({}, "a") is None
    assert origin_of(origins, "gatesx") is None  # segments, not characters


def test_user_config_path_follows_xdg_config_home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    assert layers.user_config_path() == tmp_path / "cfg" / "agentflow" / "config.yaml"
    for bad in ("relative/dir", ""):  # a relative or empty value falls back
        monkeypatch.setenv("XDG_CONFIG_HOME", bad)
        assert layers.user_config_path() == tmp_path / "home" / ".config" / "agentflow" / "config.yaml"
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert layers.user_config_path() == tmp_path / "home" / ".config" / "agentflow" / "config.yaml"


def test_the_conftest_keeps_the_user_file_inside_the_test_tmp_dir(tmp_path):
    assert layers.user_config_path().is_relative_to(tmp_path)


def test_engine_defaults_path_and_the_exported_keys():
    assert layers.ENGINE_DEFAULTS.parts[-3:] == ("agentflow", "defaults", "config.yaml")
    assert layers.PHASE_FREE_KEYS == ("needs_approval", "resolve", "model", "agent")
    assert "phases" in layers.WORKFLOW_KEYS and "gates" not in layers.WORKFLOW_KEYS
    from agentflow import config_edit
    assert config_edit.PHASE_FREE_KEYS is layers.PHASE_FREE_KEYS


@pytest.mark.parametrize("user", [
    {"agents": {1: {"models": {"build": "x"}}}},          # merge would use the int key itself
    {"agents": {"claude": {"models": {True: "x"}}}},      # YAML 1.1 reads `on:`/`yes:` as a bool
    {None: {"port": 1}},
])
def test_the_user_layer_refuses_a_key_that_is_not_text(user):
    lower = {"agents": {"1": {"command": ["x"]}, "claude": {"command": ["claude"]}}}
    with pytest.raises(LayerError) as err:
        check_user(user, lower, USER_FILE)
    assert err.value.path.startswith(f"{USER_FILE}") and "text" in err.value.message


@pytest.mark.parametrize("data", [["dashboard"], "port: 1", 7])
def test_the_user_layer_refuses_a_file_that_is_not_a_mapping(data):
    with pytest.raises(LayerError) as err:
        check_user(data, pack_with_agents(), USER_FILE)
    assert err.value.path == str(USER_FILE) and "mapping of personal settings" in err.value.message


def test_rows_list_every_leaf_with_its_layer():
    engine = yaml.safe_load(layers.ENGINE_DEFAULTS.read_text(encoding="utf-8"))
    project = {"gates": {"unit": {"run": "true"}}, "hitl": {"remind_after_h": 2},
               "agents": {"claude": {"models": {"build": "opus"}}}}
    user = {"defaults": {"run_budget_usd": 9}}
    merged, origins = merge([L("engine", engine), L("project", project), L("user", user)])
    rows = layers.rows(merged, origins)
    assert ("defaults.step_timeout_min", 45, "engine") in rows
    assert ("defaults.run_budget_usd", 9, "user") in rows
    assert ("gates.unit", {"run": "true"}, "project") in rows                 # a whole entry is one row
    assert ("agents.claude.models.build", "opus", "project") in rows
    assert ("agents.claude.models.plan", "sonnet", "engine") in rows
    assert ("hitl.remind_after_h", 2, "project") in rows                      # below an engine `{}`
    assert ("record_step", merged["record_step"], "engine") in rows
    assert ("guardrails.forbidden_paths", [], "engine") in rows               # an empty list is a leaf
    keys = [key for key, _, _ in rows]
    assert len(keys) == len(set(keys)) == len(layers.leaf_keys(merged))
    assert keys.index("project.base_branch") < keys.index("gates.unit") < keys.index("defaults.agent")  # merged order
    assert layers.rows({}, {}) == []


# --------------------------------------------------------------------------- starters

STARTER_NAMES = ["docs-only", "go", "node-pnpm", "python-uv"]


def test_starter_names_are_the_sorted_directories_of_the_starters_folder():
    assert layers.STARTERS == Path(layers.__file__).resolve().parent / "starters"
    assert layers.starter_names() == STARTER_NAMES
    for name in STARTER_NAMES:
        assert (layers.STARTERS / name / "config.yaml").is_file()


def test_base_layers_is_the_engine_alone_without_a_starter():
    for absent in (None,):
        stack = layers.base_layers(absent)
        assert [layer.name for layer in stack] == ["engine"] and stack[0].path == layers.ENGINE_DEFAULTS


def test_base_layers_puts_the_named_starter_over_the_engine():
    stack = layers.base_layers("go")
    assert [layer.name for layer in stack] == ["engine", "starter:go"]
    assert stack[1].path == layers.STARTERS / "go" / "config.yaml"
    assert stack[1].data["gates"]["vet"] == {"run": "go vet ./..."}


@pytest.mark.parametrize("value", ["nope", "", "../defaults", "/etc", "go/..", ".", "GO", "go ", 3, True, ["go"], {"go": 1}])
def test_base_layers_refuses_anything_that_is_not_a_listed_name(value):
    with pytest.raises(LayerError) as err:
        layers.base_layers(value)
    assert err.value.path == "starter"
    assert all(name in err.value.message for name in STARTER_NAMES)


def test_base_layers_builds_its_path_from_the_listed_entry_only(monkeypatch, tmp_path):
    (tmp_path / "ok").mkdir()
    (tmp_path / "ok" / "config.yaml").write_text("gates: {}\n", encoding="utf-8")
    (tmp_path / "secret.yaml").write_text("gates: {x: {run: evil}}\n", encoding="utf-8")
    monkeypatch.setattr(layers, "STARTERS", tmp_path)
    assert layers.starter_names() == ["ok"]  # a file in the folder is not a starter
    for sneaky in ("../" + tmp_path.name, "ok/..", "secret.yaml", str(tmp_path / "ok")):
        with pytest.raises(LayerError):
            layers.base_layers(sneaky)
    assert layers.base_layers("ok")[1].path == tmp_path / "ok" / "config.yaml"


def test_starter_names_skip_hidden_and_symlinked_directories(monkeypatch, tmp_path):
    starters, outside = tmp_path / "starters", tmp_path / "outside"
    for folder in (starters / "ok", starters / ".hidden", outside):
        folder.mkdir(parents=True)
        (folder / "config.yaml").write_text("gates: {}\n", encoding="utf-8")
    (starters / "linked").symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(layers, "STARTERS", starters)
    assert layers.starter_names() == ["ok"]
    for name in (".hidden", "linked"):
        with pytest.raises(LayerError):
            layers.base_layers(name)


def _docs_gate() -> str:
    data = yaml.safe_load((layers.STARTERS / "docs-only" / "config.yaml").read_text(encoding="utf-8"))
    return data["gates"]["whitespace"]["run"]


def _gate(repo: Path):
    import subprocess

    return subprocess.run(_docs_gate(), shell=True, cwd=repo, capture_output=True, text=True)


def test_the_docs_only_gate_passes_on_an_unborn_repo_and_a_markdown_line_break(tmp_path):
    import subprocess

    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=tmp_path,
                       check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    assert _gate(tmp_path).returncode == 0                                   # an unborn HEAD, nothing tracked
    (tmp_path / "a.md").write_text("line one  \nline two\n", encoding="utf-8")  # a Markdown line break
    git("add", "a.md")
    assert _gate(tmp_path).returncode == 0                                   # still unborn, one staged file
    git("commit", "-q", "-m", "docs")
    assert _gate(tmp_path).returncode == 0                                   # a committed tree
    (tmp_path / "b.md").write_text("x\n<<<<<<< HEAD\ny\n=======\nz\n>>>>>>> other\n", encoding="utf-8")
    git("add", "b.md")
    git("commit", "-q", "-m", "broken")
    proc = _gate(tmp_path)
    assert proc.returncode != 0 and "conflict marker" in proc.stdout + proc.stderr


def test_policy_obligations_merge_by_id():
    engine = L("engine", {"policy": {"enforce": "report", "obligations": {
        "a": {"lanes": ["feature"], "require": ["step:verify"]},
        "b": {"lanes": ["bug"], "when": "security_path", "require": ["step:verify"]}}}})
    pack = L("project", {"policy": {"obligations": {
        "b": {"require": ["step:x"]},
        "c": {"require": ["gates:verify"]}}}})
    merged, origins = merge([engine, pack])
    obligations = merged["policy"]["obligations"]
    assert obligations["a"] == {"lanes": ["feature"], "require": ["step:verify"]}
    assert obligations["b"] == {"require": ["step:x"]}  # whole: nothing left of the engine's `b`
    assert obligations["c"] == {"require": ["gates:verify"]}
    assert merged["policy"]["enforce"] == "report"
    assert origins[("policy", "obligations", "a")] == "engine"
    assert origins[("policy", "obligations", "b")] == "project"
    assert origins[("policy", "enforce")] == "engine"


def test_a_null_obligation_switches_a_default_off():
    engine = L("engine", {"policy": {"obligations": {"a": {"require": ["step:verify"]}}}})
    merged, _ = merge([engine, L("project", {"policy": {"obligations": {"a": None}}})])
    assert merged["policy"]["obligations"] == {}


def test_a_pack_that_writes_phases_drops_the_default_route():
    low = L("engine", {**workflow(), "route": {"mode": "off", "profiles": {"S": {"per_task_review": False}}}})
    high = L("project", {"lanes": {"bug": {"phases": ["fix"]}}, "phases": {"fix": {"steps": [{"skill": "f"}]}}})
    merged, origins = merge([low, high])
    assert "route" not in merged and not any(k[0] == "route" for k in origins)
    assert "route" in layers.WORKFLOW_KEYS
    own = L("project", {**high.data, "route": {"mode": "observe"}})
    merged, _ = merge([low, own])
    assert merged["route"] == {"mode": "observe"}  # the pack's own, with none of the default grid


def test_the_user_file_may_set_claude_user_settings_only():
    lower = pack_with_agents()
    user = {"agents": {"claude": {"user_settings": True}}}
    check_user(user, lower, USER_FILE)
    merged, origins = merge([L("project", lower), L("user", user)])
    assert merged["agents"]["claude"]["user_settings"] is True
    assert origins[("agents", "claude", "user_settings")] == "user"
    for key in ("agents.claude.cache_ttl", "agents.claude.lean", "agents.codex.user_settings"):
        with pytest.raises(LayerError) as err:
            check_user(nested(key), lower, USER_FILE)
        assert err.value.path == f"{USER_FILE}: {key}"
        assert err.value.message == "not a personal setting; set it in the pack"


def _starter(name: str) -> dict:
    return layers.merge(layers.base_layers(name))[0]


def test_starter_python_uv_sets_the_probe():
    merged = _starter("python-uv")
    assert merged["vuln"]["probe"] == "audit"
    assert merged["gates"]["audit"] == {
        "run": "uv run --frozen --with pip-audit==2.9.0 pip-audit --progress-spinner off --aliases on",
        "ok_exit": [0], "found_exit": [1]}
    assert all("audit" not in members for members in merged["gate_sets"].values())  # in no gate set: no other lane slows


def test_python_uv_starter_ships_affected_and_report():
    junit = "--junitxml=.pytest_cache/agentflow-junit.xml"
    tests = _starter("python-uv")["gates"]["tests"]
    assert tests == {
        "run": f"uv run pytest -q {junit}",
        "affected": {"run": f"uv run pytest -q {junit} {{paths}}", "paths": ["**/test_*.py", "**/*_test.py"]},
        "report": ".pytest_cache/agentflow-junit.xml"}


@pytest.mark.parametrize("name", ["node-pnpm", "go", "docs-only"])
def test_node_and_go_starters_ship_no_affected(name):
    for gate in _starter(name)["gates"].values():
        assert "affected" not in gate and "report" not in gate


def test_starter_node_pnpm_sets_the_probe():
    merged = _starter("node-pnpm")
    assert merged["vuln"]["probe"] == "audit"
    assert merged["gates"]["audit"] == {"run": "pnpm audit", "ok_exit": [0], "found_exit": [1]}
    assert all("audit" not in members for members in merged["gate_sets"].values())


def test_starter_go_audit_exits_zero_either_way():
    merged = _starter("go")
    assert merged["vuln"]["probe"] == "audit"
    assert merged["gates"]["audit"] == {
        "run": "go run golang.org/x/vuln/cmd/govulncheck@v1.1.4 -format json ./...", "ok_exit": [0], "found_exit": []}
    assert all("audit" not in members for members in merged["gate_sets"].values())


def test_starter_docs_only_has_no_alert_source_and_no_probe():
    merged = _starter("docs-only")
    assert merged["vuln"]["source"] == ""
    assert merged["vuln"]["probe"] == ""
    assert "audit" not in merged["gates"]


def test_the_workspace_and_dashboard_keys_are_personal_settings():
    user = {"workspace": {"roots": ["/a"], "repos": ["~/b"], "exclude": ["x"]},
            "dashboard": {"board_refresh_s": 5, "done_shown": 20}}
    check_user(user, {}, USER_FILE)
    check_user({"workspace": {"max_active_runs": 3, "digest": True}}, {}, USER_FILE)
    with pytest.raises(LayerError, match="not a personal setting"):
        check_user({"workspace": {"nope": []}}, {}, USER_FILE)


def test_workspace_settings_reads_the_cap_and_the_digest():
    got = workspace_settings({"max_active_runs": 3, "digest": True})
    assert (got.max_active_runs, got.digest, got.roots) == (3, True, ())
    assert workspace_settings(None) == WorkspaceSettings((), (), (), None, False)
    assert workspace_settings({"max_active_runs": None, "digest": None}) == WorkspaceSettings((), (), (), None, False)
    assert workspace_settings({"max_active_runs": 64}).max_active_runs == 64
    assert workspace_settings({"max_active_runs": 1}).max_active_runs == 1


@pytest.mark.parametrize("block, path", [
    ({"max_active_runs": 0}, "workspace.max_active_runs"), ({"max_active_runs": 65}, "workspace.max_active_runs"),
    ({"max_active_runs": -1}, "workspace.max_active_runs"), ({"max_active_runs": True}, "workspace.max_active_runs"),
    ({"max_active_runs": False}, "workspace.max_active_runs"), ({"max_active_runs": "3"}, "workspace.max_active_runs"),
    ({"max_active_runs": 2.0}, "workspace.max_active_runs"), ({"max_active_runs": [3]}, "workspace.max_active_runs"),
    ({"depth": 0}, "workspace.depth"), ({"depth": 5}, "workspace.depth"), ({"depth": True}, "workspace.depth"),
    ({"depth": "2"}, "workspace.depth"), ({"depth": 2.0}, "workspace.depth"),
    ({"digest": "yes"}, "workspace.digest"), ({"digest": 1}, "workspace.digest"), ({"digest": []}, "workspace.digest")])
def test_workspace_settings_refuses_a_bad_cap_or_digest(block, path):
    with pytest.raises(LayerError) as err:
        workspace_settings(block)
    assert err.value.path == path


def test_workspace_graph_refresh_is_personal_and_defaults_to_auto(tmp_path):
    user = tmp_path / "u.yaml"
    user.write_text("workspace:\n  graph_refresh: off\n", encoding="utf-8")
    assert load_user_settings(user).workspace.graph_refresh == "off"
    assert load_user_settings(tmp_path / "none.yaml").workspace.graph_refresh == "auto"
    assert workspace_settings(None).graph_refresh == "auto"
    assert workspace_settings({"graph_refresh": None}).graph_refresh == "auto"
    assert layers.REFRESH_VALUES == ("auto", "off")


def test_an_unquoted_off_in_yaml_reads_as_off(tmp_path):
    user = tmp_path / "u.yaml"
    user.write_text("workspace:\n  graph_refresh: false\n", encoding="utf-8")
    assert load_user_settings(user).workspace.graph_refresh == "off"


@pytest.mark.parametrize("value", ["on", True, 1, 0, [], "AUTO", ""])
def test_workspace_graph_refresh_must_be_auto_or_off(tmp_path, value):
    user = tmp_path / "u.yaml"
    user.write_text(yaml.safe_dump({"workspace": {"graph_refresh": value}}), encoding="utf-8")
    with pytest.raises(LayerError) as err:
        load_user_settings(user)
    assert "workspace.graph_refresh" in str(err.value) and "auto or off" in str(err.value)
    with pytest.raises(LayerError) as err:
        workspace_settings({"graph_refresh": value})
    assert err.value.path == "workspace.graph_refresh"


def test_workspace_settings_reads_the_default():
    assert workspace_settings(None).default is None and workspace_settings({"default": None}).default is None
    assert workspace_settings({"default": "~/code/app"}).default == "~/code/app"
    assert workspace_settings({"default": "/srv/app"}).default == "/srv/app"
    check_user({"workspace": {"roots": ["/a"], "default": "/a/app"}}, {}, USER_FILE)
    for bad in ("", "code/app", "~bob/app", "/a\napp", 3, True, ["/a"]):
        with pytest.raises(LayerError) as err:
            workspace_settings({"default": bad})
        assert err.value.path == "workspace.default"


def test_workspace_settings_reads_the_depth():
    assert workspace_settings(None).depth == 3 == layers.DEFAULT_WORKSPACE_DEPTH
    assert workspace_settings({"depth": None}).depth == 3 and workspace_settings({"depth": 1}).depth == 1
    assert workspace_settings({"depth": 3}).depth == 3
    assert workspace_settings({"depth": layers.MAX_WORKSPACE_DEPTH}).depth == layers.MAX_WORKSPACE_DEPTH == 4
    check_user({"workspace": {"roots": ["/a"], "depth": 2}}, {}, USER_FILE)


def test_workspace_settings_reads_three_lists():
    got = workspace_settings({"roots": ["/a", "~/b"], "repos": ["~"], "exclude": ["tmp", "/c"]})
    assert got == WorkspaceSettings(("/a", "~/b"), ("~",), ("tmp", "/c"))
    assert workspace_settings(None) == WorkspaceSettings((), (), ())
    assert workspace_settings({"exclude": ["bare-name"]}).exclude == ("bare-name",)


@pytest.mark.parametrize("block", [
    {"roots": "/a"}, {"roots": [1]}, {"roots": [""]}, {"roots": ["rel/path"]}, {"roots": ["~otheruser/x"]},
    {"repos": ["./x"]}, {"exclude": [""]}, {"exclude": ["~other"]}, {"exclude": ["rel/path"]},
    {"roots": ["/a\x00b"]}, {"repos": ["/a\nb"]}, {"exclude": ["x\ny"]}, {"roots": ["/a\x1b[2Jb"]},
    {"roots": ["/a"] * (layers.MAX_WORKSPACE_ENTRIES + 1)}, {"unknown": []}, ["/a"],
])
def test_workspace_settings_refuses_a_bad_shape(block):
    with pytest.raises(LayerError) as err:
        workspace_settings(block)
    assert err.value.path.startswith("workspace")


def write_user_file(text: str) -> Path:
    target = layers.user_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def test_load_user_settings_reads_the_user_file_and_not_a_pack():
    nothing = load_user_settings()
    assert nothing.workspace == WorkspaceSettings((), (), ()) and nothing.path is None
    assert nothing.dashboard["port"] == 7788
    target = write_user_file("workspace:\n  roots: [/a, ~/b]\ndashboard:\n  board_refresh_s: 5\n")
    got = load_user_settings()
    assert got.workspace.roots == ("/a", "~/b") and got.workspace.repos == ()
    assert got.dashboard["port"] == 7788 and got.dashboard["board_refresh_s"] == 5
    assert got.path == target
    write_user_file("")
    assert load_user_settings().workspace == WorkspaceSettings((), (), ())


def test_load_user_settings_refuses_what_check_user_refuses():
    target = write_user_file("gates:\n  unit: {run: x}\n")
    with pytest.raises(LayerError, match="not a personal setting") as err:
        load_user_settings()
    assert str(target) in str(err.value)
    write_user_file("- a\n- b\n")
    with pytest.raises(LayerError):
        load_user_settings()
    target = write_user_file("workspace:\n  roots: [rel]\n")
    with pytest.raises(LayerError) as err:
        load_user_settings()
    assert str(target) in str(err.value) and "workspace.roots" in str(err.value)


@pytest.mark.parametrize("text", [
    "workspace: &w {roots: [/a], x: *w}\n",
    "&t {workspace: {roots: [/a]}, dashboard: *t}\n",
    "usage: " + "[" * 5000 + "]" * 5000 + "\n",
    "usage: " + "[" * 100 + "]" * 100 + "\n",
])
def test_load_user_settings_refuses_a_hostile_yaml_file(text):
    target = write_user_file(text)
    with pytest.raises(LayerError) as err:
        load_user_settings()
    assert str(target) in str(err.value)


def test_load_user_settings_says_when_the_user_file_cannot_be_read(monkeypatch):
    target = write_user_file("")
    real = Path.exists

    def boom(self, *args, **kwargs):
        if self == target:
            raise PermissionError("denied")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "exists", boom)
    with pytest.raises(LayerError, match="cannot read") as err:
        load_user_settings()
    assert str(target) in str(err.value)


def test_load_user_settings_without_a_home_directory_has_no_user_file(monkeypatch):
    def nohome():
        raise RuntimeError("no home")

    monkeypatch.setattr(layers, "user_config_path", nohome)
    got = load_user_settings()
    assert got.path is None and got.workspace == WorkspaceSettings((), (), ())


def test_an_agent_only_a_pack_defines_is_fine_for_the_user_level_loader():
    target = write_user_file("agents:\n  mypackagent:\n    models: {build: x}\n")
    assert load_user_settings().path == target
    data = yaml.safe_load(target.read_text(encoding="utf-8"))
    with pytest.raises(LayerError, match="no agent `mypackagent`"):
        check_user(data, {}, target)
    check_user(data, {}, target, any_agent=True)


def nested_alias_bomb(levels: int = 9, width: int = 9) -> str:
    """`levels` anchored lists, each holding `width` references to the one before: `width ** levels` values once
    every alias is copied out, a few hundred bytes on disk."""
    lines = [f"a0: &a0 [{', '.join(['x'] * width)}]"]
    for i in range(1, levels):
        lines.append(f"a{i}: &a{i} [{', '.join([f'*a{i - 1}'] * width)}]")
    return "\n".join(lines) + "\n"


def test_a_pack_of_nested_aliases_is_refused_quickly(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(nested_alias_bomb(), encoding="utf-8")
    started = time.monotonic()
    with pytest.raises(LayerError) as err:
        layers._read(path)
    assert time.monotonic() - started < 2
    assert str(path) in str(err.value) and "nested aliases" in str(err.value)


def test_expanded_size_counts_each_use_of_a_shared_node():
    assert layers.expanded_size("x") == 1
    assert layers.expanded_size(None) == 1
    assert layers.expanded_size({"a": [1, 2], "b": [1, 2]}) == 7  # the mapping, two lists, four scalars
    shared = list(range(10))
    assert layers.expanded_size({"a": shared, "b": shared, "c": shared}) == 1 + 3 * (1 + 10)
    loaded = yaml.safe_load(nested_alias_bomb(levels=3, width=3))
    assert loaded["a2"][0] is loaded["a1"]  # one shared node, used three times
    # a0: 1+3; a1: 1+3*4 = 13; a2: 1+3*13 = 40; the top mapping: 1+4+13+40
    assert layers.expanded_size(loaded) == 58


def test_the_budget_boundary(tmp_path):
    """An anchored list of 999 scalars (1000 values) used 98 times, plus `m` scalars: 1 (the top mapping) + 1000 (`a`)
    + 1 (`k`) + 98 * 1000 + m values, so m = 998 is exactly the budget."""
    def doc(m: int) -> str:
        return (f"a: &a [{', '.join(['x'] * 999)}]\n"
                f"k: [{', '.join(['*a'] * 98 + ['x'] * m)}]\n")

    assert layers.MAX_EXPANDED_NODES == 100_000
    path = tmp_path / "config.yaml"
    path.write_text(doc(998), encoding="utf-8")
    assert len(layers._read(path)["k"]) == 98 + 998
    path.write_text(doc(999), encoding="utf-8")
    with pytest.raises(LayerError, match="nested aliases"):
        layers._read(path)
    assert layers.expanded_size({"k" * 10_000: 1, "j" * 10_000: 2}) == 3  # keys are not counted


def test_an_ordinary_anchored_pack_still_loads(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        "gates: &g {unit: {run: pytest}, lint: {run: ruff}}\n"
        "gate_sets: {build: *g, verify: *g, review: *g, ship: *g}\n",
        encoding="utf-8",
    )
    assert layers._read(path)["gate_sets"]["ship"]["unit"] == {"run": "pytest"}
    assert layers.base_layers(None)[0].data
    for name in layers.starter_names():
        assert layers.base_layers(name)[1].data is not None


def test_a_user_file_of_nested_aliases_is_refused_by_load_user_settings():
    target = layers.user_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(nested_alias_bomb(), encoding="utf-8")
    with pytest.raises(LayerError) as err:
        load_user_settings()
    assert str(target) in str(err.value) and "nested aliases" in str(err.value)


def _write(tmp_path, text: str):
    path = tmp_path / "config.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_an_anchor_that_refers_to_itself_and_deep_nesting_keep_their_messages(tmp_path):
    with pytest.raises(LayerError, match="refers to itself"):
        layers._read(_write(tmp_path, "a: &a {b: *a}\n"))
    with pytest.raises(LayerError, match=f"nested more than {layers.MAX_DEPTH} levels deep"):
        layers._read(_write(tmp_path, "a: " + "[" * 70 + "x" + "]" * 70 + "\n"))
    assert layers._read(_write(tmp_path, "a: " + "[" * 60 + "x" + "]" * 60 + "\n"))


def test_shared_anchors_are_measured_at_the_depth_they_reach(tmp_path):
    """Two 40-deep anchored lists, the second ending in an alias of the first: 80 levels once the alias is followed,
    though each anchor alone is shallow (the walk used to skip a node it had already seen)."""
    text = "a0: &a0 " + "[" * 40 + "x" + "]" * 40 + "\n" + "a1: &a1 " + "[" * 40 + "*a0" + "]" * 40 + "\n"
    with pytest.raises(LayerError, match=f"nested more than {layers.MAX_DEPTH} levels deep"):
        layers._read(_write(tmp_path, text))


def test_a_file_over_the_byte_cap_is_refused_before_it_is_parsed(tmp_path):
    body = "k: v\n"
    pad = layers.MAX_CONFIG_BYTES - len(body)
    path = _write(tmp_path, "#" * (pad - 1) + "\n" + body)
    assert layers._read(path) == {"k": "v"}  # exactly the cap
    path = _write(tmp_path, "#" * pad + "\n" + body)
    with pytest.raises(LayerError, match=f"larger than {layers.MAX_CONFIG_BYTES} bytes"):
        layers._read(path)


def test_a_file_that_is_not_utf8_is_a_layer_error_naming_it(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_bytes(b"\xff")
    with pytest.raises(LayerError, match="not valid UTF-8 text") as err:
        layers._read(path)
    assert str(path) in str(err.value)
    target = write_user_file("")
    target.write_bytes(b"\xff")
    with pytest.raises(LayerError, match="not valid UTF-8 text") as err:
        load_user_settings()
    assert str(target) in str(err.value)


def merge_chain(budget: int = layers.MAX_CONFIG_BYTES) -> str:
    """A chain of anchored mappings, each merging (`<<`) the one before and adding a key, as long as fits in `budget`
    bytes: building mapping n copies n entries, so the whole file costs the square of its length to construct."""
    lines, n = [], 0
    while sum(len(line) + 1 for line in lines) < budget - 64:
        lines.append(f"a{n}: &a{n} {{<<: *a{n - 1}, k{n}: x}}" if n else "a0: &a0 {k0: x}")
        n += 1
    return "\n".join(lines[:-1]) + "\n"


def test_a_merge_key_chain_is_refused_before_it_is_built(tmp_path):
    """The file is under the byte cap; its merges would build millions of entries. It is refused from the composed
    node graph, which costs one pass, before PyYAML's constructor flattens a single merge."""
    path = _write(tmp_path, merge_chain())
    started = time.monotonic()
    with pytest.raises(LayerError, match="merge keys"):
        layers._read(path)
    assert time.monotonic() - started < 2


def test_a_merge_key_that_merges_itself_is_refused(tmp_path):
    with pytest.raises(LayerError, match="merges itself"):
        layers._read(_write(tmp_path, "a: &a {<<: *a, k: x}\n"))
    with pytest.raises(LayerError, match="merges itself"):
        layers._read(_write(tmp_path, "b: &b {k: y}\na: &a {<<: [*b, *a], k: x}\n"))  # through a merge list


def test_ordinary_merge_keys_still_load(tmp_path):
    loaded = layers._read(_write(tmp_path,
        "base: &base {run: pytest, timeout: 5}\n"
        "gates:\n  unit: {<<: *base, name: unit}\n  lint: {<<: [*base], run: ruff}\n"))
    assert loaded["gates"]["unit"] == {"run": "pytest", "timeout": 5, "name": "unit"}
    assert loaded["gates"]["lint"] == {"run": "ruff", "timeout": 5}
    assert layers.parse_config("") is None
    assert layers.parse_config("k: v\n") == {"k": "v"}


def test_load_user_settings_reads_the_file_it_is_given(tmp_path):
    write_user_file("workspace:\n  roots: [/elsewhere]\n")
    cand = tmp_path / "cand.yaml"
    cand.write_text(f"workspace:\n  roots: [{tmp_path}]\n", encoding="utf-8")
    got = load_user_settings(cand)
    assert got.workspace.roots == (str(tmp_path),) and got.path == cand
    assert load_user_settings().workspace.roots == ("/elsewhere",)  # the real user file is untouched
    missing = load_user_settings(tmp_path / "missing.yaml")
    assert missing.path is None and missing.workspace == WorkspaceSettings((), (), ())


def test_load_config_reads_the_user_file_it_is_given(sparse_repo, tmp_path):
    from agentflow import pack
    from agentflow.config import ConfigError, load_config

    path = pack.pack_config(sparse_repo)
    cand = tmp_path / "cand.yaml"
    cand.write_text("defaults: {run_budget_usd: 7}\n", encoding="utf-8")
    assert load_config(path, user_file=cand).defaults.run_budget_usd == 7
    assert load_config(path).defaults.run_budget_usd != 7  # the user file it is not given is not read
    assert load_config(path, user=False, user_file=cand).defaults.run_budget_usd != 7
    cand.write_text("gates: {}\n", encoding="utf-8")
    with pytest.raises(ConfigError) as err:
        load_config(path, user_file=cand)
    assert str(cand) in str(err.value)


def test_workspace_graph_is_a_personal_bool(tmp_path):
    user = tmp_path / "u.yaml"
    user.write_text("workspace:\n  graph: true\n")
    assert load_user_settings(user).workspace.graph is True
    assert load_user_settings(tmp_path / "none.yaml").workspace.graph is False


def test_workspace_graph_must_be_a_bool(tmp_path):
    user = tmp_path / "u.yaml"
    user.write_text("workspace:\n  graph: yes please\n")
    with pytest.raises(LayerError) as err:
        load_user_settings(user)
    assert "workspace.graph" in str(err.value) and "true or false" in str(err.value)


def test_workspace_calls_shape():
    s = workspace_settings({"calls": ["web -> api", " api->billing ", "web -> api"]})
    assert s.calls == (("web", "api"), ("api", "billing"))
    assert workspace_settings(None).calls == () and workspace_settings({"calls": None}).calls == ()
    for bad in (["web api"], ["web -> web"], ["we b -> api"], [3], "web -> api", ["a -> b"] * 257, ["a -> b -> c"],
                [" -> b"], ["a -> "], ["a" * 65 + " -> b"], ["a\n -> b"], [{"a": "b"}], {"a": "b"}, ["a => b"]):
        with pytest.raises(LayerError) as exc:
            workspace_settings({"calls": bad})
        assert exc.value.path == "workspace.calls", bad


def test_workspace_calls_is_a_personal_key_of_the_user_file(tmp_path):
    assert "workspace.calls" in layers.USER_KEYS and "calls" in layers.WORKSPACE_KEYS
    user = tmp_path / "u.yaml"
    user.write_text("workspace:\n  calls:\n    - web -> api\n")
    assert load_user_settings(user).workspace.calls == (("web", "api"),)
    user.write_text("workspace:\n  calls: web -> api\n")
    with pytest.raises(LayerError) as err:
        load_user_settings(user)
    assert "workspace.calls" in str(err.value) and str(user) in str(err.value)


def test_user_file_accepts_the_integration_keys(tmp_path):
    user = tmp_path / "u.yaml"
    user.write_text("github:\n  enabled: false\nazure_devops:\n  enabled: true\n"
                    "  connections:\n    - url: https://dev.azure.com/contoso\n")
    check_user({"github": {"enabled": False},
                "azure_devops": {"enabled": True, "connections": [{"url": "https://dev.azure.com/contoso"}]}},
               {}, USER_FILE)
    got = load_user_settings(user)
    assert got.github == {"enabled": False}
    assert got.azure_devops == {"enabled": True, "connections": [{"url": "https://dev.azure.com/contoso"}]}
    with pytest.raises(LayerError, match="not a personal setting"):
        check_user({"github": {"host": "x"}}, {}, USER_FILE)
    with pytest.raises(LayerError, match="not a personal setting"):
        check_user({"azure_devops": {"token": "x"}}, {}, USER_FILE)


def test_user_file_may_hold_github_token(tmp_path):
    user = tmp_path / "u.yaml"
    user.write_text("github:\n  token: gh\n")
    check_user({"github": {"token": "gh"}}, {}, USER_FILE)
    assert load_user_settings(user).github["token"] == "gh"


def test_user_settings_blocks_default_to_the_engine_values(tmp_path):
    got = load_user_settings(tmp_path / "none.yaml")
    assert got.github == {"enabled": True}
    assert got.azure_devops == {"enabled": False, "connections": []}
    assert got.github_enterprise == {"enabled": False, "connections": []}


def test_user_file_may_hold_a_github_enterprise_block(tmp_path):
    user = tmp_path / "u.yaml"
    block = {"enabled": True, "connections": [{"hostname": "ghe.contoso.com", "token": "env:MY_GHE_PAT"}]}
    user.write_text(yaml.safe_dump({"github_enterprise": block}))
    check_user({"github_enterprise": block}, {}, USER_FILE)
    assert load_user_settings(user).github_enterprise == block
    with pytest.raises(LayerError, match="not a personal setting"):
        check_user({"github_enterprise": {"foo": 1}}, {}, USER_FILE)


def test_switch_values_shape():
    assert layers.switch_values({}) == (True, False, False)
    assert layers.switch_values({"github": None, "azure_devops": None}) == (True, False, False)
    assert layers.switch_values({"github": {"enabled": False}, "azure_devops": {"enabled": True}}) == (False, True, False)
    assert layers.switch_values({"github": {}, "azure_devops": {"connections": []}}) == (True, False, False)
    assert layers.switch_values({"github_enterprise": {"enabled": True}}) == (True, False, True)
    assert layers.switch_values({"github_enterprise": {"connections": []}}) == (True, False, False)
    with pytest.raises(LayerError) as err:
        layers.switch_values({"github_enterprise": ["x"]})
    assert err.value.path == "github_enterprise"
    with pytest.raises(LayerError) as err:
        layers.switch_values({"github_enterprise": {"enabled": "yes"}})
    assert err.value.path == "github_enterprise.enabled"
    with pytest.raises(LayerError) as err:
        layers.switch_values({"github": {"enabled": "no"}})
    assert err.value.path == "github.enabled" and "true or false" in err.value.message
    with pytest.raises(LayerError) as err:
        layers.switch_values({"azure_devops": {"enabled": 1}})  # an int is not a bool
    assert err.value.path == "azure_devops.enabled"
    with pytest.raises(LayerError) as err:
        layers.switch_values({"github": ["enabled"]})
    assert err.value.path == "github"

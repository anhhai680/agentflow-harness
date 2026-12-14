from __future__ import annotations

import dataclasses
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from agentflow.agents import (
    AZ_RUNNER_ONLY_DENY,
    BASH_OUTPUT_ENV,
    EDIT_TOOLS,
    GRAPH_BARE,
    GRAPH_READ,
    GRAPH_SNAPSHOT_ENV,
    READ_ONLY_ALLOW,
    READ_ONLY_DENY,
    READ_ONLY_WRITES,
    REVIEW_TOOLS,
    AgentCall,
    RUNNER_ONLY_DENY,
    SUBAGENT_TOOLS,
    TTL_VARS,
    ClaudeAgent,
    CodexAgent,
    WATCHDOG_THREAD,
    StreamAccumulator,
    graph_allow,
    graph_cmd_ok,
    idle_limit,
    ignored_settings,
    make_agents,
    parse_claude_line,
    parse_codex_line,
    read_only_allow,
)
from agentflow import workspace
from agentflow.config import load_config
from agentflow.layers import user_config_path
from agentflow.pack import user_state_root
from agentflow.state import runs_root
from conftest import PYTHON_CONFIG
from test_graph_pin import graph_repo as graph_repo, graph_run as graph_run, python_run as python_run  # shared fixtures

FIXTURES = Path(__file__).resolve().parent / "fixtures"
STEP = "build/build/task-3/implement"


@pytest.fixture
def cfg():
    return load_config(PYTHON_CONFIG)


@pytest.fixture
def claude(cfg) -> ClaudeAgent:
    return ClaudeAgent(cfg.agents["claude"], cfg.context)


@pytest.fixture
def codex(cfg) -> CodexAgent:
    return CodexAgent(cfg.agents["codex"], cfg.context)


@pytest.fixture
def runs(tmp_path: Path) -> Path:
    path = runs_root(tmp_path / "main")
    path.mkdir(parents=True)
    return path


@pytest.fixture
def wt(tmp_path: Path) -> Path:
    path = tmp_path / "wt"
    path.mkdir()
    return path


@pytest.fixture
def call(runs: Path, wt: Path) -> AgentCall:
    return AgentCall(
        prompt="Implement task 3.",
        model="sonnet",
        effort="medium",
        cwd=wt,
        run_id="20261029-1000-feature-x",
        step_key=STEP,
        result_path=runs / "20261029-1000-feature-x" / "results" / "build__build__task-3__implement.json",
        transcript_path=runs / "20261029-1000-feature-x" / "transcripts" / "build__build__task-3__implement.jsonl",
        add_dirs=[runs],
        timeout_s=60,
    )


@pytest.fixture
def fake_claude(cfg, fake) -> ClaudeAgent:
    spec = dataclasses.replace(cfg.agents["claude"], command=fake.command)
    # the fake agent scripts `usage_pct` against a 200K window; the shipped default is checked on its own
    return ClaudeAgent(spec, dataclasses.replace(cfg.context, default_window_tokens=200000))


def claude_with(cfg, **spec_changes) -> ClaudeAgent:
    return ClaudeAgent(dataclasses.replace(cfg.agents["claude"], **spec_changes), cfg.context)


def pairs(argv: list[str]) -> set[tuple[str, str]]:
    return set(zip(argv, argv[1:]))


def parse_file(path: Path, parser=parse_claude_line, **acc_kwargs):
    acc = StreamAccumulator(default_window=200000, **acc_kwargs)
    events: list[tuple[str, dict]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        events.extend(parser(line, acc))
    return acc.to_outcome(exit_code=0), events


def collect():
    events: list[tuple[str, dict]] = []
    return events, lambda name, payload: events.append((name, payload))


# ----------------------------------------------------------------------------- argv and env


def test_claude_argv_fresh(claude, call, runs):
    a = claude.argv(call)
    assert a[:5] == ["claude", "-p", "--output-format", "stream-json", "--verbose"]
    assert pairs(a) >= {
        ("--model", "sonnet"),
        ("--effort", "medium"),
        ("--permission-mode", "bypassPermissions"),
        ("--permission-prompts", "none"),
        ("--max-turns", "80"),
        ("--add-dir", str(runs)),
    }
    assert "--resume" not in a and "--allowedTools" not in a and "--disallowedTools" not in a
    assert a[-1] == call.prompt


def test_claude_argv_denies_runner_only_commands(claude, call):
    # Deny rules hold in bypassPermissions: the runner alone runs `gh`, with or without forbidden paths.
    for c in (call, dataclasses.replace(call, forbidden_paths=[".claude/settings.json"])):
        a = claude.argv(c)
        deny = json.loads(a[a.index("--settings") + 1])["permissions"]["deny"]
        assert set(RUNNER_ONLY_DENY) <= set(deny)
        assert all(f"Edit(./{p})" in deny for p in c.forbidden_paths)


def test_deny_az_adds_the_six_rules_after_gh(claude, call, tmp_path):
    # An `az_cli` repository's run: Claude may not reach Azure DevOps or print a token through `az` (issue-163, C8).
    for base in (call, dataclasses.replace(call, read_only_role=True, add_dirs=[tmp_path / "ws"])):
        deny = deny_rules(claude.argv(dataclasses.replace(base, deny_az=True)))
        at = deny.index("Bash(gh *)")
        assert deny[at + 1:at + 1 + len(AZ_RUNNER_ONLY_DENY)] == list(AZ_RUNNER_ONLY_DENY)
    assert AZ_RUNNER_ONLY_DENY == ("Bash(az account get-access-token*)", "Bash(az rest*)", "Bash(az devops*)",
                                   "Bash(az repos*)", "Bash(az boards*)", "Bash(az pipelines*)")


def test_without_deny_az_the_argv_is_unchanged(claude, call):
    assert claude.argv(dataclasses.replace(call, deny_az=False)) == claude.argv(call)
    assert not [rule for rule in deny_rules(claude.argv(call)) if rule.startswith("Bash(az")]


def test_codex_argv_ignores_deny_az(codex, call):
    assert codex.argv(dataclasses.replace(call, deny_az=True)) == codex.argv(call)


def test_az_rules_name_no_value():
    assert all(re.fullmatch(r"Bash\(az [a-z -]+\*\)", rule) for rule in AZ_RUNNER_ONLY_DENY)


def claude_argv_for(repo: Path) -> list[str]:
    """The argv a run in `repo` gives `claude`: the call names the run's runs root, as the runner's does."""
    claude = ClaudeAgent(load_config(PYTHON_CONFIG).agents["claude"], load_config(PYTHON_CONFIG).context)
    root = runs_root(repo)
    return claude.argv(AgentCall(
        prompt="p", model="sonnet", effort="medium", cwd=repo, run_id="r", step_key=STEP,
        result_path=root / "r" / "result.json", transcript_path=root / "r" / "t.jsonl",
        add_dirs=[], timeout_s=60, runs_root=root,
    ))


def deny_rules(argv: list[str]) -> list[str]:
    return json.loads(argv[argv.index("--settings") + 1])["permissions"]["deny"]


def test_runner_denies_edits_to_the_runs_root(repo_root):
    assert f"Edit(/{runs_root(repo_root)}/**)" in deny_rules(claude_argv_for(repo_root))
    assert f"Edit(/{runs_root(repo_root)}/**)".startswith("Edit(//")  # `//` is an absolute path in a rule


def test_claude_argv_without_a_runs_root_adds_no_rule_for_it(claude, call):
    own = {f"Edit(/{user_config_path().parent}/**)", f"Edit(/{user_state_root()}/usage_window.*)"}
    assert not [rule for rule in deny_rules(claude.argv(call)) if rule.startswith("Edit(//") and rule not in own]


def test_runner_denies_edits_to_the_user_config_dir(claude, call, monkeypatch, tmp_path):
    # A live run reloads the user file (`config.layer_files`): an agent that wrote it would change its own run.
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    for c in (call, dataclasses.replace(call, runs_root=tmp_path / "runs")):
        assert f"Edit(/{tmp_path / 'cfg' / 'agentflow'}/**)" in deny_rules(claude.argv(c))
    monkeypatch.delenv("XDG_CONFIG_HOME")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    assert f"Edit(/{tmp_path / 'home' / '.config' / 'agentflow'}/**)" in deny_rules(claude.argv(call))


def test_runner_skips_the_user_config_dir_rule_without_a_home(claude, call, monkeypatch):
    monkeypatch.delenv("XDG_CONFIG_HOME")

    def no_home(cls):
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(Path, "home", classmethod(no_home))
    deny = deny_rules(claude.argv(call))
    assert set(RUNNER_ONLY_DENY) <= set(deny) and not [rule for rule in deny if rule.startswith("Edit(//")]


def test_claude_argv_add_dir_never_directly_before_prompt(claude, call, runs):
    # `--add-dir` is variadic in the claude CLI: a directory list ending at the prompt would swallow it.
    a = claude.argv(call)
    assert a[a.index("--add-dir") + 2].startswith("--")
    assert a[-2] != str(runs)


def test_claude_argv_resume_keeps_effort(claude, call):
    resumed = dataclasses.replace(call, resume_session="abc", effort="high")
    a = claude.argv(resumed)
    assert ("--resume", "abc") in pairs(a)
    assert ("--effort", "high") in pairs(a)
    assert a[-1] == resumed.prompt


def test_claude_argv_agent_profile(claude, call):
    a = claude.argv(dataclasses.replace(call, agent_profile="security-auditor"))
    assert ("--agent", "security-auditor") in pairs(a)
    assert "--agent" not in claude.argv(call)


def test_a_call_turn_cap_overrides_the_agents(claude, call):
    assert ("--max-turns", "8") in pairs(claude.argv(dataclasses.replace(call, max_turns=8)))
    assert pairs(claude.argv(call)) == pairs(claude.argv(dataclasses.replace(call, max_turns=None)))


def test_a_read_only_claude_call_allows_only_read_tools_and_no_mcp(claude, cfg, call):
    argv = claude.argv(dataclasses.replace(call, read_only=True))
    at = argv.index("--tools")
    assert argv[at + 1] == "Read,Grep,Glob" and argv[at + 2].startswith("--")
    assert argv.index("--strict-mcp-config") < argv.index("--model")
    assert at < argv.index("--model") and argv[-1] == call.prompt
    assert "--tools" not in claude.argv(call)
    assert "--strict-mcp-config" not in claude_with(cfg, lean=False).argv(call)
    assert claude_with(cfg, lean=False).argv(dataclasses.replace(call, read_only=True)).count("--strict-mcp-config") == 1
    resumed = claude.argv(dataclasses.replace(call, read_only=True, resume_session="abc"))
    assert resumed[-1] == call.prompt and "--tools" in resumed


@pytest.mark.parametrize("mcp", [["--mcp-config", "servers.json"], ["--mcp-config=servers.json"],
                                 ["--mcp-config", "a.json", "b.json"]])
def test_a_read_only_claude_call_drops_the_packs_mcp_config(cfg, call, mcp):
    # `--strict-mcp-config` keeps the servers `--mcp-config` names, so a read-only call must not carry one
    spec = dataclasses.replace(cfg.agents["claude"], base_args=["--verbose", *mcp, "--output-format", "stream-json"])
    claude = ClaudeAgent(spec, cfg.context)
    argv = claude.argv(dataclasses.replace(call, read_only=True))
    assert not [a for a in argv if a.startswith("--mcp-config")] and not {"servers.json", "a.json", "b.json"} & set(argv)
    assert ("--output-format", "stream-json") in pairs(argv) and "--verbose" in argv
    assert [a for a in claude.argv(call) if a.startswith("--mcp-config")]  # a working call keeps the pack's servers


def test_a_read_only_role_call_cannot_edit_or_test(cfg, call, tmp_path):
    ws = tmp_path / "ws"
    spec = dataclasses.replace(cfg.agents["claude"], permission_mode="bypassPermissions",
                               base_args=["--verbose", "--mcp-config", "servers.json", "--output-format", "stream-json"])
    claude = ClaudeAgent(spec, cfg.context)
    for lean in (True, False):
        agent = ClaudeAgent(dataclasses.replace(spec, lean=lean), cfg.context)
        argv = agent.argv(dataclasses.replace(call, read_only_role=True, add_dirs=[ws], self_contained=True))
        assert argv.count("--permission-mode") == 1 and ("--permission-mode", "dontAsk") in pairs(argv)
        assert "bypassPermissions" not in argv
        assert ("--tools", "Read,Grep,Glob,Bash,Write") in pairs(argv) and REVIEW_TOOLS == ("Read", "Grep", "Glob", "Bash", "Write")
        assert argv.count("--strict-mcp-config") == 1
        assert not [a for a in argv if a.startswith("--mcp-config")] and "servers.json" not in argv
        assert "--disable-slash-commands" in argv  # through `self_contained`, which the executor sets
        permissions = json.loads(argv[argv.index("--settings") + 1])["permissions"]
        assert permissions["allow"] == read_only_allow([ws])
        assert permissions["deny"][-1] == "Bash(git *--output*)" and tuple(permissions["deny"][-len(READ_ONLY_DENY):]) == READ_ONLY_DENY
        assert set(RUNNER_ONLY_DENY) <= set(permissions["deny"])
        assert argv.index("--tools") < argv.index("--model") and argv[-1] == call.prompt
    # without `self_contained` the argv gets no skills flag of its own
    assert "--disable-slash-commands" not in claude.argv(dataclasses.replace(call, read_only_role=True))
    resumed = claude.argv(dataclasses.replace(call, read_only_role=True, resume_session="abc"))
    assert ("--permission-mode", "dontAsk") in pairs(resumed) and ("--resume", "abc") in pairs(resumed)


def _without_tools_and_settings(argv: list[str]) -> list[str]:
    """`argv` with the values of `--tools` and `--settings` blanked, so the rest can be compared."""
    return ["" if i and argv[i - 1] in ("--tools", "--settings") else a for i, a in enumerate(argv)]


def test_a_wave_review_call_gets_the_subagent_tools_and_stays_read_only(cfg, call, tmp_path):
    # a review wave (`Step.wave_size`) dispatches one reviewer per member: its read-only call needs `Agent`/`Task`
    ws = tmp_path / "ws"
    claude = ClaudeAgent(dataclasses.replace(cfg.agents["claude"], permission_mode="bypassPermissions"), cfg.context)
    plain = claude.argv(dataclasses.replace(call, read_only_role=True, add_dirs=[ws]))
    wave = claude.argv(dataclasses.replace(call, read_only_role=True, add_dirs=[ws], dispatches=True))
    assert SUBAGENT_TOOLS == ("Agent", "Task")
    assert ("--tools", "Read,Grep,Glob,Bash,Write,Agent,Task") in pairs(wave)
    assert ("--tools", "Read,Grep,Glob,Bash,Write") in pairs(plain)  # every other review call: unchanged
    wave_perms = json.loads(wave[wave.index("--settings") + 1])["permissions"]
    plain_perms = json.loads(plain[plain.index("--settings") + 1])["permissions"]
    assert plain_perms["allow"] == read_only_allow([ws])
    # `dontAsk` runs only what is allowed, and only a `general-purpose` sub-agent: a custom type would run in the
    # permission mode its own definition sets, so it is refused (and its call comes back an error, `ok: false`)
    assert wave_perms["allow"] == [*read_only_allow([ws]), "Agent(general-purpose)", "Task(general-purpose)"]
    assert "Agent" not in wave_perms["allow"] and "Task" not in wave_perms["allow"]
    assert wave_perms["deny"] == plain_perms["deny"]  # the denies bind the session and its sub-agents alike
    assert ("--permission-mode", "dontAsk") in pairs(wave) and "bypassPermissions" not in wave
    assert "Edit" not in wave[wave.index("--tools") + 1].split(",")  # still no editing tool for anyone
    assert _without_tools_and_settings(wave) == _without_tools_and_settings(plain)
    # the flag means nothing to a call that is not a read-only role: a build wave keeps its argv
    assert claude.argv(dataclasses.replace(call, dispatches=True)) == claude.argv(call)
    assert (claude.argv(dataclasses.replace(call, read_only=True, dispatches=True))
            == claude.argv(dataclasses.replace(call, read_only=True)))


def test_the_read_only_allow_list_names_only_reads_and_the_workspace_out_folder(tmp_path):
    ws, other = tmp_path / "ws", tmp_path / "other"
    allow = read_only_allow([ws, other])
    assert allow[:3] == ["Read", "Grep", "Glob"] and allow[:len(READ_ONLY_ALLOW)] == list(READ_ONLY_ALLOW)
    # only the result folder: `progress.md` in the workspace is read by the later steps that edit the code
    assert allow[len(READ_ONLY_ALLOW):] == [f"Edit(/{ws}/out/**)", f"Edit(/{other}/out/**)"]
    assert READ_ONLY_WRITES == workspace.OUT_DIR
    for sub in ("diff", "log", "show", "status", "blame"):
        assert {f"Bash(git {sub})", f"Bash(git {sub} *)"} <= set(allow)
    assert not [rule for rule in allow if rule.startswith("Bash(") and not rule.startswith("Bash(git ")]
    assert read_only_allow([]) == list(READ_ONLY_ALLOW)


@pytest.mark.parametrize("bad", ["app[1]", "a*b", "a?b", "a{b}", "a\\b", "a(b", "a)b", "a!b", "a#b", "a|b", "a@b",
                                 "a+b", "a,b", "a\tb", "a\nb", "a\rb", "a\x00b", "a\x7fb", "a b", "a‮b",
                                 "a​b"])
def test_read_only_allow_refuses_pattern_and_control_characters(tmp_path, bad):
    with pytest.raises(ValueError):
        read_only_allow([tmp_path / "ws" / bad])


def test_read_only_allow_takes_plain_names(tmp_path):
    assert read_only_allow([tmp_path / "ws" / "ok-name_1.2 x~é"])  # a plain space, dots and letters name only themselves


def test_other_calls_keep_their_argv(cfg, call, runs):
    # a literal copy of what a build call and a sizer call get today: the new flag changes neither
    deny = json.dumps({"permissions": {"deny": [*RUNNER_ONLY_DENY, f"Edit(/{runs}/**)",
                                                 f"Edit(/{user_config_path().parent}/**)",
                                                 f"Edit(/{user_state_root()}/usage_window.*)"]}})
    call = dataclasses.replace(call, runs_root=runs)
    claude = ClaudeAgent(cfg.agents["claude"], cfg.context)
    spec = cfg.agents["claude"]
    expected = [*spec.command, *spec.base_args, "--add-dir", str(runs),
                "--exclude-dynamic-system-prompt-sections", "--strict-mcp-config", "--setting-sources", "project,local",
                "--model", "sonnet", "--effort", "medium", "--permission-mode", "bypassPermissions",
                "--permission-prompts", "none", "--settings", deny, "--max-turns", "80", call.prompt]
    assert claude.argv(call) == expected
    sizer = dataclasses.replace(call, read_only=True)
    assert claude.argv(sizer) == [
        *spec.command, *spec.base_args, "--add-dir", str(runs), "--tools", "Read,Grep,Glob",
        "--exclude-dynamic-system-prompt-sections", "--strict-mcp-config", "--setting-sources", "project,local",
        "--model", "sonnet", "--effort", "medium", "--permission-mode", "bypassPermissions",
        "--permission-prompts", "none", "--settings", deny, "--max-turns", "80", call.prompt]
    assert claude.argv(dataclasses.replace(call, read_only_role=False)) == expected


def test_codex_ignores_read_only_role(codex, call):
    assert codex.argv(dataclasses.replace(call, read_only_role=True)) == codex.argv(call)
    assert getattr(codex, "takes_read_only_role", False) is False
    assert ClaudeAgent.takes_read_only_role is True


def test_a_read_only_codex_call_uses_the_read_only_sandbox(codex, call):
    argv = codex.argv(dataclasses.replace(call, read_only=True))
    assert ("-s", "read-only") in pairs(argv) and argv[-1] == call.prompt
    assert "-s" not in codex.argv(call)
    resumed = codex.argv(dataclasses.replace(call, read_only=True, resume_session="abc"))
    assert "-s" not in resumed and resumed == codex.argv(dataclasses.replace(call, resume_session="abc"))


def test_codex_argv(codex, call, wt):
    call = dataclasses.replace(call, model="gpt-5-codex", effort="high")
    a = codex.argv(call)
    assert a[:3] == ["codex", "exec", "--json"]
    assert pairs(a) >= {
        ("-m", "gpt-5-codex"),
        ("-c", "model_reasoning_effort=high"),
        ("-p", "agentflow"),
        ("--cd", str(wt)),
    }
    assert a[-1] == call.prompt
    resumed = codex.argv(dataclasses.replace(call, resume_session="abc"))
    assert resumed[1:4] == ["exec", "resume", "abc"]
    assert ("model_reasoning_effort=high" in resumed) and resumed[-1] == call.prompt
    assert "--cd" not in a[1:4] and ("--add-dir", str(call.add_dirs[0])) in pairs(a)


def test_codex_resume_argv_passes_every_add_dir_as_writable_roots(codex, call, runs, tmp_path):
    extra = tmp_path / "other dir"
    resumed = codex.argv(dataclasses.replace(call, resume_session="abc", add_dirs=[runs, extra]))
    expected = "sandbox_workspace_write.writable_roots=" + json.dumps([str(runs), str(extra)])
    assert ("-c", expected) in pairs(resumed)
    assert "--add-dir" not in resumed and "--cd" not in resumed
    fresh = codex.argv(dataclasses.replace(call, add_dirs=[runs, extra]))
    assert ("--add-dir", str(runs)) in pairs(fresh) and ("--add-dir", str(extra)) in pairs(fresh)
    assert not any(part.startswith("sandbox_workspace_write.") for part in fresh)
    assert not any(part.startswith("sandbox_workspace_write.") for part in
                   codex.argv(dataclasses.replace(call, resume_session="abc", add_dirs=[])))


def test_env(claude, codex, call):
    env = claude.env(call)
    assert env["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"] == "60"
    assert env["AGENTFLOW_STEP"] == STEP
    assert env["AGENTFLOW_RUN"] == call.run_id
    assert env["AGENTFLOW_RESULT"] == str(call.result_path)
    assert codex.env(call)["AGENTFLOW_RESULT"] == str(call.result_path)
    # D8: both adapters get the run vars and the auto-compact override; Claude also gets its cache TTL and lean switches
    run_vars = {"AGENTFLOW_RUN", "AGENTFLOW_STEP", "AGENTFLOW_RESULT", "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"}
    assert set(codex.env(call)) == run_vars
    assert set(env) == run_vars | {"FORCE_PROMPT_CACHING_5M", "CLAUDE_CODE_DISABLE_AUTO_MEMORY", BASH_OUTPUT_ENV}
    assert env[BASH_OUTPUT_ENV] == "15000"
    assert {k: v for k, v in env.items() if k in run_vars} == codex.env(call)
    assert env["FORCE_PROMPT_CACHING_5M"] == "1" and env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"


def test_a_lean_claude_call_has_a_stable_prefix_and_no_user_settings(claude, call):
    a = claude.argv(call)
    assert "--exclude-dynamic-system-prompt-sections" in a and a.count("--strict-mcp-config") == 1
    assert ("--setting-sources", "project,local") in pairs(a) and a[-1] == call.prompt
    assert "--disable-slash-commands" not in a
    assert claude.argv(dataclasses.replace(call, read_only=True)).count("--strict-mcp-config") == 1
    # placed after the variadic `--add-dir` / `--tools` values and before `--model`: no flag swallows the prompt
    for flag in ("--exclude-dynamic-system-prompt-sections", "--strict-mcp-config", "--setting-sources"):
        assert a.index("--add-dir") < a.index(flag) < a.index("--model")


def test_lean_keeps_the_packs_own_mcp_servers(cfg, call):
    spec = dataclasses.replace(cfg.agents["claude"],
                               base_args=[*cfg.agents["claude"].base_args, "--mcp-config", "servers.json"])
    a = ClaudeAgent(spec, cfg.context).argv(call)
    assert ("--mcp-config", "servers.json") in pairs(a) and "--strict-mcp-config" in a


def test_the_keys_switch_off(cfg, call):
    agent = claude_with(cfg, lean=False, user_settings=True, cache_ttl="cli")
    assert not {"--exclude-dynamic-system-prompt-sections", "--setting-sources", "--strict-mcp-config"} & set(agent.argv(call))
    assert not set(TTL_VARS) & set(agent.env(call)) and "CLAUDE_CODE_DISABLE_AUTO_MEMORY" not in agent.env(call)
    agent = claude_with(cfg, lean=False, user_settings=True, cache_ttl="cli", bash_output_chars=0)
    assert BASH_OUTPUT_ENV not in agent.env(call)  # 0: the CLI's own cap, or the inherited environment's, stands
    assert agent.env_drop(call) == ("CLAUDE_CODE_DISABLE_CLAUDE_MDS",)  # `cli`: the inherited TTL choice stands


def test_a_one_hour_cache_ttl_sets_its_variable_and_drops_the_others(cfg, call):
    agent = claude_with(cfg, cache_ttl="1h")
    assert agent.env(call)["ENABLE_PROMPT_CACHING_1H"] == "1" and "FORCE_PROMPT_CACHING_5M" not in agent.env(call)
    assert set(agent.env_drop(call)) == {"FORCE_PROMPT_CACHING_5M", "CLAUDE_CODE_PROMPT_CACHE_TTL",
                                         "CLAUDE_CODE_DISABLE_CLAUDE_MDS", "BASH_MAX_OUTPUT_LENGTH"}  # no brief carries the rules here


def test_the_cache_ttl_wins_over_the_packs_env(cfg, call):
    call = dataclasses.replace(call, env={"FORCE_PROMPT_CACHING_5M": "1", "KEEP": "x"})
    env = claude_with(cfg, cache_ttl="1h").env(call)
    assert {name for name in TTL_VARS if name in env} == {"ENABLE_PROMPT_CACHING_1H"} and env["KEEP"] == "x"
    env = claude_with(cfg, cache_ttl="cli").env(call)  # `cli`: nothing dropped, nothing added
    assert {name: env[name] for name in TTL_VARS if name in env} == {"FORCE_PROMPT_CACHING_5M": "1"}


def test_caps_on_the_argv(cfg, call, codex):
    spec = cfg.agents["claude"]
    both = ClaudeAgent(dataclasses.replace(spec, max_turns=80), cfg.context).argv(
        dataclasses.replace(call, max_turns=60, budget_usd=10.0))
    assert both[both.index("--max-turns"):both.index("--max-turns") + 4] == ["--max-turns", "60", "--max-budget-usd", "10.00"]
    agent = ClaudeAgent(dataclasses.replace(spec, max_turns=80), cfg.context)
    for budget in (None, 0.0, 0.004, float("nan"), float("inf")):  # none, none, below the CLI's 0.01 floor, not finite
        assert "--max-budget-usd" not in agent.argv(dataclasses.replace(call, max_turns=60, budget_usd=budget))
    assert ("--max-budget-usd", "0.01") in pairs(agent.argv(dataclasses.replace(call, budget_usd=0.01)))
    assert "--max-turns" not in agent.argv(dataclasses.replace(call, max_turns=0))
    assert ("--max-turns", "80") in pairs(agent.argv(dataclasses.replace(call, max_turns=None)))
    assert codex.argv(dataclasses.replace(call, max_turns=60, budget_usd=10.0)) == codex.argv(call)


def test_bash_output_cap_is_runner_owned(cfg, call):
    agent = claude_with(cfg, bash_output_chars=15000)
    capped = dataclasses.replace(call, env={BASH_OUTPUT_ENV: "999999"})
    assert agent.env(capped)[BASH_OUTPUT_ENV] == "15000" and BASH_OUTPUT_ENV in agent.env_drop(capped)
    off = claude_with(cfg, bash_output_chars=0)
    assert BASH_OUTPUT_ENV not in off.env(call) and BASH_OUTPUT_ENV not in off.env_drop(call)


def capped_outcome(*lines: dict, exit_code: int = 1):
    acc = StreamAccumulator(default_window=200000)
    for line in lines:
        parse_claude_line(json.dumps({"type": "result", "session_id": "s", **line}), acc)
    return acc.to_outcome(exit_code)


def test_a_capped_result_is_not_an_interruption():
    turns = capped_outcome({"subtype": "error_max_turns", "is_error": True, "terminal_reason": "max_turns"})
    assert turns.capped == "turns" and turns.interruption is None
    spend = capped_outcome({"subtype": "error_max_budget_usd", "is_error": True, "terminal_reason": "budget_exhausted"})
    assert spend.capped == "budget" and spend.interruption is None
    by_reason = capped_outcome({"subtype": "error_during_execution", "is_error": True, "terminal_reason": "budget_exhausted"})
    assert by_reason.capped == "budget"
    first_wins = capped_outcome({"subtype": "error_max_turns", "is_error": True, "terminal_reason": "max_turns"},
                                {"subtype": "success", "is_error": False, "terminal_reason": "completed"})
    assert first_wins.capped == "turns" and first_wins.interruption is None
    ok = capped_outcome({"subtype": "success", "is_error": False, "terminal_reason": "completed"}, exit_code=0)
    assert ok.capped is None and ok.interruption is None
    failed = capped_outcome({"subtype": "error_during_execution", "is_error": True, "terminal_reason": "api_error"})
    assert failed.capped is None and failed.interruption.kind == "transient"


def test_a_refused_window_wins_over_a_cap():
    acc = StreamAccumulator(default_window=200000)
    parse_claude_line(json.dumps({"type": "rate_limit_event", "rate_limit_info": {
        "status": "rejected", "resetsAt": 1794910800, "rateLimitType": "five_hour"}}), acc)
    parse_claude_line(json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True,
                                  "terminal_reason": "max_turns"}), acc)
    outcome = acc.to_outcome(1)
    assert outcome.capped == "turns" and outcome.interruption.kind == "usage_limit"


def test_a_codex_call_drops_nothing_from_the_environment(codex, call):
    assert codex.env_drop(call) == ()


def test_the_cache_ttl_wins_over_the_inherited_environment(fake, cfg, call, monkeypatch):
    monkeypatch.setenv("AGENTFLOW_FAKE_ENV", ",".join([*TTL_VARS, "CLAUDE_CODE_DISABLE_AUTO_MEMORY"]))
    call = dataclasses.replace(call, env_base={**os.environ, "ENABLE_PROMPT_CACHING_1H": "1",
                                               "CLAUDE_CODE_PROMPT_CACHE_TTL": "1h"})
    claude_with(cfg, command=fake.command).run(call, collect()[1])
    env = fake.calls()[0]["env"]
    assert env["FORCE_PROMPT_CACHING_5M"] == "1" and env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"
    assert "ENABLE_PROMPT_CACHING_1H" not in env and "CLAUDE_CODE_PROMPT_CACHE_TTL" not in env


MDS = "CLAUDE_CODE_DISABLE_CLAUDE_MDS"


def test_claude_argv_and_env_with_a_brief(claude, codex, call, tmp_path):
    brief = tmp_path / "brief" / "build-build-0123456789ab.md"
    with_rules = dataclasses.replace(call, system_prompt_file=brief, carries_rules=True, env={MDS: "0", "KEEP": "x"})
    argv = claude.argv(with_rules)
    at = argv.index("--settings")
    assert argv[at + 2:at + 4] == ["--append-system-prompt-file", str(brief)]  # right after the --settings value
    env = claude.env(with_rules)
    assert env[MDS] == "1" and env["KEEP"] == "x"  # the brief carries the rules: the pack can't turn this off
    assert MDS not in claude.env_drop(with_rules)

    without = dataclasses.replace(with_rules, carries_rules=False, env={MDS: "1"})
    assert ("--append-system-prompt-file", str(brief)) in pairs(claude.argv(without))
    assert MDS not in claude.env(without) and MDS in claude.env_drop(without)  # neither set nor inherited

    none = dataclasses.replace(call, env={MDS: "1"})
    assert "--append-system-prompt-file" not in claude.argv(none)
    assert MDS not in claude.env(none) and MDS in claude.env_drop(none)
    assert claude.takes_brief is True

    assert codex.takes_brief is False
    for c in (with_rules, without, call):
        assert "--append-system-prompt-file" not in codex.argv(c) and str(brief) not in codex.argv(c)
        assert MDS not in codex.env(dataclasses.replace(c, env={}))


def test_a_brief_run_passes_the_file_and_the_variable(fake, cfg, call, monkeypatch, tmp_path):
    brief = tmp_path / "brief.md"
    brief.write_text("THE BRIEF\n", encoding="utf-8")
    monkeypatch.setenv("AGENTFLOW_FAKE_ENV", MDS)
    agent = claude_with(cfg, command=fake.command)
    agent.run(dataclasses.replace(call, system_prompt_file=brief, carries_rules=True), collect()[1])
    agent.run(dataclasses.replace(call, env_base={**os.environ, MDS: "1"}), collect()[1])
    first, second = fake.calls()
    assert first["system_prompt"] == "THE BRIEF\n" and first["env"][MDS] == "1"
    assert second["system_prompt"] is None and MDS not in second["env"]  # an inherited one is dropped


def test_a_self_contained_call_drops_the_skills_listing(claude, call):
    a = claude.argv(dataclasses.replace(call, self_contained=True))
    assert "--disable-slash-commands" in a and a.index("--disable-slash-commands") < a.index("--model")


def test_codex_env_includes_autocompact_override(codex, call):
    env = codex.env(call)
    assert env["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"] == "60"
    assert set(env) == {"AGENTFLOW_RUN", "AGENTFLOW_STEP", "AGENTFLOW_RESULT", "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"}


def test_env_caps_the_autocompact_window_only_for_a_number(claude, call):
    claude.context.context_window_tokens = "auto"
    assert "CLAUDE_CODE_AUTO_COMPACT_WINDOW" not in claude.env(call)
    claude.context.context_window_tokens = 200000  # the percentages mean 200k, not the model's 1M
    assert claude.env(call)["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] == "200000"


def test_parse_rolls_over_once_a_session_spent_its_compactions():
    acc = StreamAccumulator(default_window=200000, rollover_pct=80, max_compactions=2)
    boundary = json.dumps({"type": "system", "subtype": "compact_boundary"})
    low = {"type": "assistant", "parent_tool_use_id": None, "message": {"content": [], "usage": {"input_tokens": 1000}}}
    parse_claude_line(boundary, acc)
    assert not acc.over_threshold  # one of two
    parse_claude_line(json.dumps(low), acc)
    assert not acc.over_threshold  # far below rollover_pct
    parse_claude_line(boundary, acc)
    assert acc.over_threshold  # the second compaction ends the session
    parse_claude_line(json.dumps(low), acc)
    assert acc.over_threshold  # and a low context reading does not undo it


def test_make_agents_only_enabled(cfg):
    agents = make_agents(cfg)
    assert list(agents) == ["claude"] and agents["claude"].name == "claude"


def test_make_agents_includes_codex_when_enabled(cfg):
    cfg.agents["codex"].enabled = True
    agents = make_agents(cfg)
    assert set(agents) == {"claude", "codex"} and isinstance(agents["codex"], CodexAgent)


# ----------------------------------------------------------------------------- parsing


def test_parse_fixture():
    o, events = parse_file(FIXTURES / "claude_stream.jsonl")
    assert o.session_id == "57375424-e6e7-4894-ab1f-64076b8af89f"
    assert o.cost_usd == pytest.approx(0.00341572)
    assert o.context_window == 1_000_000
    assert [t["name"] for t in o.tool_calls] == ["Edit", "Agent"]
    assert o.tool_calls[0]["input"]["file_path"] == "src/app.py"
    assert o.subagents[0]["subagent_type"] == "Explore"
    assert o.compactions == 1
    assert o.final_text == "Edited src/app.py and checked the layout with an Explore subagent."
    assert len(o.permission_denials) == 1 and o.permission_denials[0]["tool_name"] == "Bash"
    names = [name for name, _ in events]
    assert names[0] == "agent_session"
    assert names.count("agent_turn") == 3  # main-thread assistant events only
    assert names.index("subagent_started") < names.index("subagent_finished") < names.index("compacted")
    started = next(p for n, p in events if n == "subagent_started")
    assert started == {
        "parent_session": o.session_id,
        "subagent_type": "Explore",
        "model": "inherit",
        "tool_use_id": "toolu_02",
        "description": "Check layout",
        "background": False,
    }


def test_parse_context_pct_uses_main_thread_usage_and_default_window():
    acc = StreamAccumulator(default_window=200000)
    main = {"type": "assistant", "parent_tool_use_id": None, "message": {"content": [], "usage": {
        "input_tokens": 10, "cache_creation_input_tokens": 90, "cache_read_input_tokens": 99900}}}
    inner = {"type": "assistant", "parent_tool_use_id": "toolu_x", "message": {"content": [], "usage": {
        "input_tokens": 190000, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}}}
    events = parse_claude_line(json.dumps(main), acc) + parse_claude_line(json.dumps(inner), acc)
    assert acc.context_pct == pytest.approx(50.0)
    assert [n for n, _ in events] == ["agent_turn"]
    assert events[0][1]["tokens"] == 100000 and events[0][1]["context_pct"] == pytest.approx(50.0)
    assert acc.to_outcome(0).context_window is None  # not reported yet


def test_parse_window_override_wins_over_result_window():
    acc = StreamAccumulator(default_window=200000, window_override=500000)
    result = {"type": "result", "session_id": "s", "total_cost_usd": 0.1, "result": "ok",
              "modelUsage": {"m": {"contextWindow": 1000000}}}
    parse_claude_line(json.dumps(result), acc)
    assert acc.to_outcome(0).context_window == 500000


def test_parse_ignores_noise():
    acc = StreamAccumulator(default_window=200000)
    for line in ["", "   ", "not json", "[1, 2]", '{"type": "system", "subtype": "hook_started"}', '{"type": "weird"}']:
        assert parse_claude_line(line, acc) == []
    assert acc.to_outcome(0).session_id is None


def test_parse_over_threshold_only_on_main_assistant_then_user():
    acc = StreamAccumulator(default_window=100, rollover_pct=80)
    assistant = {"type": "assistant", "parent_tool_use_id": None, "message": {"content": [], "usage": {
        "input_tokens": 85, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}}}
    parse_claude_line(json.dumps(assistant), acc)
    assert acc.over_threshold and acc.line_type == "assistant"
    inner_user = {"type": "user", "parent_tool_use_id": "toolu_x", "message": {"content": []}}
    parse_claude_line(json.dumps(inner_user), acc)
    assert acc.line_type == ""  # a subagent's tool result is not a main-thread turn boundary
    parse_claude_line(json.dumps({"type": "user", "parent_tool_use_id": None, "message": {"content": []}}), acc)
    assert acc.over_threshold and acc.line_type == "user"
    parse_claude_line(json.dumps({"type": "system", "subtype": "compact_boundary"}), acc)
    assert not acc.over_threshold


# ----------------------------------------------------------------------------- the no-progress watchdog


def _tool_use(tool_id: str, parent: str | None = None) -> str:
    return json.dumps({"type": "assistant", "parent_tool_use_id": parent, "message": {"content": [
        {"type": "tool_use", "id": tool_id, "name": "Bash", "input": {"command": "make test"}}]}})


def _tool_result(tool_id: str, parent: str | None = None) -> str:
    return json.dumps({"type": "user", "parent_tool_use_id": parent, "message": {"content": [
        {"type": "tool_result", "tool_use_id": tool_id, "content": "ok"}]}})


def test_open_tools_follow_tool_use_and_tool_result():
    acc = StreamAccumulator(default_window=200000)
    parse_claude_line(_tool_use("t1"), acc)
    assert acc.open_tools == {"t1"}
    parse_claude_line(_tool_use("s1", parent="t1"), acc)  # a subagent's own tool call
    assert acc.open_tools == {"t1"}
    parse_claude_line(_tool_result("s1", parent="t1"), acc)
    parse_claude_line(_tool_result("t1", parent="t1"), acc)  # a sub-thread line never closes a main-thread call
    assert acc.open_tools == {"t1"}
    parse_claude_line(_tool_result("t1"), acc)
    assert acc.open_tools == set()


def test_an_open_tool_call_gets_the_gate_timeout(call):
    watched = dataclasses.replace(call, idle_s=600, tool_idle_s=1800)
    acc = StreamAccumulator(default_window=200000)
    assert idle_limit(watched, acc, True) == 600
    acc.open_tools.add("t1")
    assert idle_limit(watched, acc, True) == 1800


def test_an_agent_that_does_not_track_tools_always_gets_the_gate_timeout(call):
    watched = dataclasses.replace(call, idle_s=600, tool_idle_s=1800)
    assert idle_limit(watched, StreamAccumulator(default_window=200000), False) == 1800
    assert ClaudeAgent.tracks_tools is True and CodexAgent.tracks_tools is False


def test_no_idle_limit_when_the_watchdog_is_off(call):
    acc = StreamAccumulator(default_window=200000)
    assert call.idle_s is None and call.tool_idle_s is None  # the default: no watchdog
    assert idle_limit(call, acc, True) is None
    acc.open_tools.add("t1")
    assert idle_limit(dataclasses.replace(call, tool_idle_s=1800), acc, False) is None


def test_parse_codex_fixture():
    o, events = parse_file(FIXTURES / "codex_stream.jsonl", parser=parse_codex_line)
    assert o.session_id == "0199a213-81c0-7800-8aa1-bbab2a035a53"
    assert o.cost_usd == 0
    assert [t["name"] for t in o.tool_calls] == ["command_execution", "file_change"]
    assert o.final_text == "Added the helper and ran the tests."
    assert o.context_pct == pytest.approx(24763 / 200000 * 100)
    assert [n for n, _ in events] == ["agent_session", "agent_turn"]


# ----------------------------------------------------------------------------- running the fake


def test_run_closes_stdin(fake, fake_claude, call):
    events, on_event = collect()
    fake_claude.run(call, on_event)
    assert fake.calls()[0]["stdin_devnull"] is True


def test_run_fresh_session_and_outcome(fake, fake_claude, call, wt):
    fake.script({STEP: [{
        "write": {"src/new.py": "x = 1\n"},
        "result": {"status": "done", "summary": "wrote it"},
        "tool_calls": [{"name": "Edit", "input": {"file_path": "src/new.py"}}],
        "subagents": [{"subagent_type": "Explore", "model": "haiku"}],
        "compact": True,
        "usage_pct": [30, 40],
        "cost": 0.25,
        "final_text": "all done",
    }]})
    events, on_event = collect()
    o = fake_claude.run(call, on_event)
    assert o.exit_code == 0 and not o.timed_out and not o.rolled_over and not o.resume_failed
    assert re.fullmatch(r"[0-9a-f-]{36}", o.session_id)
    assert o.cost_usd == pytest.approx(0.25) and o.final_text == "all done"
    assert o.context_window == 200000 and o.context_pct == pytest.approx(40.0)
    assert [t["name"] for t in o.tool_calls] == ["Edit", "Agent"]
    assert o.subagents[0]["subagent_type"] == "Explore" and o.subagents[0]["model"] == "haiku"
    assert o.compactions == 1
    assert (wt / "src" / "new.py").read_text() == "x = 1\n"
    assert json.loads(call.result_path.read_text()) == {"status": "done", "summary": "wrote it"}
    names = [n for n, _ in events]
    assert names[0] == "agent_started" and names[-1] == "agent_exited"
    assert {"agent_session", "agent_turn", "subagent_started", "subagent_finished", "compacted"} <= set(names)
    started = events[0][1]
    assert started["agent"] == "claude" and started["model"] == "sonnet" and started["effort"] == "medium"
    assert events[-1][1] == {"session_id": o.session_id, "exit_code": 0, "cost": pytest.approx(0.25),
                             "cost_estimated": False, "usage": o.usage}  # Claude reported it


def test_run_records_argv_and_env(fake, fake_claude, call):
    events, on_event = collect()
    fake_claude.run(call, on_event)
    rec = fake.calls()[0]
    assert rec["step"] == STEP
    assert rec["argv"][-1] == call.prompt and ("--effort", "medium") in pairs(rec["argv"])
    assert rec["env"]["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"] == "60"
    assert rec["env"]["AGENTFLOW_RESULT"] == str(call.result_path)
    assert set(rec["env"]) <= {"AGENTFLOW_RUN", "AGENTFLOW_STEP", "AGENTFLOW_RESULT", "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"}


def test_run_default_act_writes_done_result(fake, fake_claude, call):
    events, on_event = collect()
    fake_claude.run(call, on_event)
    assert json.loads(call.result_path.read_text()) == {"status": "done", "summary": "ok"}


def test_run_acts_are_consumed_in_order_per_step_key(fake, fake_claude, call):
    fake.script({STEP: [{"result": {"status": "blocked"}}, {"result_raw": "not json"}]})
    events, on_event = collect()
    for expected in ('{"status": "blocked"}', "not json", '{"status": "done", "summary": "ok"}'):
        call.result_path.unlink(missing_ok=True)
        fake_claude.run(call, on_event)
        assert call.result_path.read_text() == expected


def test_run_act_without_result_writes_no_file(fake, fake_claude, call):
    fake.script({STEP: [{"final_text": "forgot"}]})
    events, on_event = collect()
    o = fake_claude.run(call, on_event)
    assert not call.result_path.exists() and o.final_text == "forgot"


def test_run_resume_keeps_session_id(fake, fake_claude, call):
    events, on_event = collect()
    o = fake_claude.run(dataclasses.replace(call, resume_session="sess-123"), on_event)
    assert o.session_id == "sess-123" and not o.resume_failed
    assert ("--resume", "sess-123") in pairs(fake.calls()[0]["argv"])


def test_run_git_commit_act(fake, fake_claude, call, wt):
    import subprocess

    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=wt, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=wt, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=wt, check=True)
    fake.script({STEP: [{"write": {"a.txt": "hi"}, "git_commit": "agent commit"}]})
    events, on_event = collect()
    fake_claude.run(call, on_event)
    log = subprocess.run(["git", "log", "--format=%s"], cwd=wt, capture_output=True, text=True, check=True)
    assert log.stdout.splitlines() == ["agent commit"]


def test_a_group_signal_refused_for_a_process_that_just_exited_is_not_an_error(monkeypatch):
    # macOS answers `killpg` with EPERM, not ESRCH, for a group whose leader has exited and is not yet reaped.
    from agentflow.agents import _signal_group

    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()

    def refuse(pid, sig):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "killpg", refuse)
    _signal_group(proc, 15)  # must not raise


def test_a_group_signal_refused_for_a_live_process_still_raises(monkeypatch):
    from agentflow.agents import _signal_group

    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        def refuse(pid, sig):
            raise PermissionError(1, "Operation not permitted")

        monkeypatch.setattr(os, "killpg", refuse)
        with pytest.raises(PermissionError):
            _signal_group(proc, 15)
    finally:
        monkeypatch.undo()
        proc.kill()
        proc.wait()


def test_rollover_terminates_after_turn(fake, fake_claude, call):
    fake.script({STEP: [{"usage_pct": [50, 81, 90], "result": {"status": "done"}}]})
    events, on_event = collect()
    o = fake_claude.run(call, on_event)
    turn_pcts = [p["context_pct"] for n, p in events if n == "agent_turn"]
    assert o.rolled_over and not o.timed_out
    assert turn_pcts == [50.0, 81.0] and max(turn_pcts) < 90
    assert o.context_pct == pytest.approx(81.0)
    assert events[-1][0] == "agent_exited"


class _ExitingProc:
    """A Popen stand-in whose `poll` always says it runs (as Popen's does while another thread holds its waitpid
    lock); `wait` tells whether it has really exited."""

    pid = 424242

    def __init__(self, exits: bool):
        self.exits = exits

    def poll(self):
        return None

    def wait(self, timeout=None):
        if self.exits:
            return 0
        raise subprocess.TimeoutExpired("agent", timeout)


def test_a_group_that_exited_while_being_ended_is_not_an_error(monkeypatch):
    # macOS answers killpg with EPERM, not ESRCH, when every process of the group has exited but is not yet reaped:
    # the session ended on its own between the runner's poll and its signal, which is no failure.
    from agentflow import agents, platform_compat

    def refuse(pid):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(platform_compat, "terminate_tree", refuse)
    monkeypatch.setattr(platform_compat, "kill_tree", refuse)
    agents._terminate(_ExitingProc(exits=True))


def test_a_refused_signal_to_a_group_still_running_is_raised(monkeypatch):
    from agentflow import agents, platform_compat

    def refuse(pid):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(platform_compat, "terminate_tree", refuse)
    monkeypatch.setattr(platform_compat, "kill_tree", refuse)
    with pytest.raises(PermissionError):
        agents._terminate(_ExitingProc(exits=False))


def test_no_rollover_below_threshold(fake, fake_claude, call):
    fake.script({STEP: [{"usage_pct": [50, 79]}]})
    events, on_event = collect()
    o = fake_claude.run(call, on_event)
    assert not o.rolled_over and o.exit_code == 0 and o.context_pct == pytest.approx(79.0)


def test_timeout_kills(fake, fake_claude, call):
    fake.script({STEP: [{"sleep": 5}]})
    events, on_event = collect()
    o = fake_claude.run(dataclasses.replace(call, timeout_s=1), on_event)
    assert o.timed_out and o.exit_code != 0 and not o.resume_failed
    assert events[-1][0] == "agent_exited"


def test_resume_failed(fake, fake_claude, call):
    fake.script({STEP: [{"no_init": True, "exit": 1}]})
    events, on_event = collect()
    o = fake_claude.run(dataclasses.replace(call, resume_session="gone"), on_event)
    assert o.resume_failed and o.exit_code == 1 and o.session_id is None


def test_fresh_crash_is_not_resume_failed(fake, fake_claude, call):
    fake.script({STEP: [{"no_init": True, "exit": 1}]})
    events, on_event = collect()
    o = fake_claude.run(call, on_event)
    assert o.exit_code == 1 and not o.resume_failed


REFUSED = {"no_init": True, "exit": 1, "stderr": "error: unknown option '--setting-sources'\n"}


@pytest.mark.parametrize("resume", [None, "sess-123"])
def test_a_refused_flag_is_a_cli_flags_interruption_not_an_outage(fake, fake_claude, call, resume):
    fake.script({STEP: [REFUSED]})
    o = fake_claude.run(dataclasses.replace(call, resume_session=resume), collect()[1])
    assert o.exit_code == 1 and o.session_id is None
    assert o.interruption.kind == "cli_flags" and o.interruption.detail == "--setting-sources"
    assert o.interruption.reached_model is False
    assert o.resume_failed is False


def test_only_this_calls_stderr_is_read_for_a_refused_flag(fake, fake_claude, call):
    # the stderr file appends across a step's calls: an earlier call's refusal is not this call's
    fake.script({STEP: [REFUSED, {"no_init": True, "exit": 1}]})
    assert fake_claude.run(call, collect()[1]).interruption.kind == "cli_flags"
    assert fake_claude.run(call, collect()[1]).interruption.kind == "transient"


def test_only_the_last_4_kb_of_stderr_is_read(fake, fake_claude, call):
    fake.script({STEP: [{**REFUSED, "stderr": REFUSED["stderr"] + "x" * 5000}]})
    assert fake_claude.run(call, collect()[1]).interruption.kind == "transient"


def test_a_crash_with_other_stderr_is_still_an_outage(fake, fake_claude, call):
    fake.script({STEP: [{**REFUSED, "stderr": "Error: network unreachable\n"}]})
    o = fake_claude.run(dataclasses.replace(call, resume_session="gone"), collect()[1])
    assert o.interruption.kind == "transient" and o.resume_failed


def test_a_quiet_session_is_ended_as_stalled(fake, fake_claude, call):
    fake.script({STEP: [{"sleep": 6}]})
    events, on_event = collect()
    started = time.monotonic()
    o = fake_claude.run(dataclasses.replace(call, idle_s=1, tool_idle_s=30), on_event)
    assert time.monotonic() - started < 6
    assert o.stalled and not o.timed_out and o.exit_code != 0
    assert events[-1][0] == "agent_exited"
    assert not any(t.name == "agentflow-watchdog" for t in threading.enumerate())  # joined, never leaked


def test_a_stalled_resume_is_not_resume_failed(fake, fake_claude, call):
    fake.script({STEP: [{"no_init": True, "sleep": 6}]})
    o = fake_claude.run(dataclasses.replace(call, resume_session="gone", idle_s=1, tool_idle_s=30), collect()[1])
    assert o.stalled and o.session_id is None and not o.resume_failed


def test_the_step_timeout_and_the_watchdog_never_both_fire(fake, fake_claude, call):
    fake.script({STEP: [{"sleep": 6}]})
    o = fake_claude.run(dataclasses.replace(call, timeout_s=1, idle_s=1, tool_idle_s=1), collect()[1])
    assert o.timed_out != o.stalled  # one of them ended it, never both


def test_a_session_that_ended_its_stream_is_never_a_stall(fake, cfg, call):
    # Codex's parser sees no `result` line in the fake's stream, so only the stream's end tells the watcher: a CLI
    # that lingers after it (shutdown hooks) must not be ended as stalled while the runner waits for it to exit.
    codex = CodexAgent(dataclasses.replace(cfg.agents["codex"], command=fake.command), cfg.context)
    fake.script({STEP: [{"linger": 3}]})
    o = codex.run(dataclasses.replace(call, idle_s=1, tool_idle_s=1), collect()[1])
    assert not o.stalled and not o.timed_out and o.exit_code == 0


def test_a_watcher_that_cannot_start_still_ends_the_child(fake, fake_claude, call, monkeypatch):
    real_start = threading.Thread.start

    def start(self):
        if self.name == WATCHDOG_THREAD:
            raise RuntimeError("can't start new thread")
        real_start(self)

    monkeypatch.setattr(threading.Thread, "start", start)
    fake.script({STEP: [{"sleep": 30}]})
    events, on_event = collect()
    with pytest.raises(RuntimeError, match="can't start new thread"):
        fake_claude.run(dataclasses.replace(call, idle_s=1, tool_idle_s=30), on_event)
    pid = next(p["pid"] for n, p in events if n == "agent_started")
    with pytest.raises(ProcessLookupError):  # terminated and reaped, not left running unsupervised
        os.kill(pid, 0)


def test_an_open_tool_call_outlasts_the_idle_limit(fake, fake_claude, call):
    fake.script({STEP: [{"hold_tool": 2.5}]})
    o = fake_claude.run(dataclasses.replace(call, idle_s=1, tool_idle_s=30), collect()[1])
    assert not o.stalled and o.exit_code == 0


def test_transcript_written(fake, fake_claude, call):
    fake.script({STEP: [{"tool_calls": [{"name": "Edit", "input": {}}], "usage_pct": [10]}]})
    events, on_event = collect()
    fake_claude.run(call, on_event)
    lines = call.transcript_path.read_text(encoding="utf-8").splitlines()
    types = [json.loads(line)["type"] for line in lines]
    assert types[:2] == ["system", "system"] and types[-1] == "result"  # hook event, init, ..., result
    assert types.count("assistant") == 2 and types.count("user") == 2


def test_transcript_appends_across_calls(fake, fake_claude, call):
    events, on_event = collect()
    fake_claude.run(call, on_event)
    first = len(call.transcript_path.read_text().splitlines())
    fake_claude.run(call, on_event)
    assert len(call.transcript_path.read_text().splitlines()) == 2 * first


def test_window_override_from_config_is_used(cfg, fake, call):
    cfg.context.context_window_tokens = 100000  # a fixed number beats the default and the result event
    spec = dataclasses.replace(cfg.agents["claude"], command=fake.command)
    agent = ClaudeAgent(spec, cfg.context)
    fake.script({STEP: [{"usage_pct": [30]}]})  # 60000 tokens
    events, on_event = collect()
    o = agent.run(call, on_event)
    assert o.context_window == 100000 and o.context_pct == pytest.approx(60.0)


def test_python_executable_is_used_for_fake(fake):
    assert fake.command[0] == sys.executable


def test_call_context_window_beats_the_default(fake, fake_claude, call):
    fake.script({STEP: [{"usage_pct": [45]}]})  # 90000 tokens: 45 % of the default, 90 % of a known 100k window
    events, on_event = collect()
    o = fake_claude.run(dataclasses.replace(call, context_window=100000), on_event)
    turn = next(p for n, p in events if n == "agent_turn")
    assert turn["context_pct"] == pytest.approx(90.0) and o.rolled_over


def test_config_window_override_beats_the_call_window(cfg, fake, call):
    cfg.context.context_window_tokens = 300000
    agent = ClaudeAgent(dataclasses.replace(cfg.agents["claude"], command=fake.command), cfg.context)
    fake.script({STEP: [{"usage_pct": [45]}]})
    events, on_event = collect()
    o = agent.run(dataclasses.replace(call, context_window=100000), on_event)
    assert o.context_pct == pytest.approx(30.0) and not o.rolled_over


# ------------------------------------------------------------------ cost estimate and window

OPUS = "claude-opus-5-5"


def _assistant(msg_id, usage, model=OPUS):
    return json.dumps({"type": "assistant", "parent_tool_use_id": None,
                       "message": {"id": msg_id, "model": model, "content": [], "usage": usage}})


def _acc(cfg, **extra):
    return StreamAccumulator(default_window=cfg.context.default_window_tokens, prices=cfg.agents["claude"].prices, **extra)


def test_shipped_prices_match_what_claude_billed(cfg):
    # Three `claude -p` calls on 2026-10-30: tokens as reported by modelUsage, cost as costUSD (1h cache writes).
    prices = cfg.agents["claude"].prices
    from agentflow.agents import estimate_cost

    def cost(model, **tokens):
        usage = {"input_tokens": 2, "output_tokens": 4, "cache_read_input_tokens": tokens["read"],
                 "cache_creation_input_tokens": tokens["write"],
                 "cache_creation": {"ephemeral_1h_input_tokens": tokens["write"], "ephemeral_5m_input_tokens": 0}}
        return estimate_cost(prices, {"m": (model, usage)})

    assert cost(OPUS, read=17761, write=7992) == pytest.approx(0.0675762)
    assert cost("claude-sonnet-5-5", read=9074, write=16571) == pytest.approx(0.0672354)
    assert cost("claude-haiku-5-5", read=9074, write=17394) == pytest.approx(0.00357174)


def test_default_window_is_the_models_real_window(cfg):
    assert cfg.context.default_window_tokens == 1_000_000
    acc = _acc(cfg)
    parse_claude_line(_assistant("m1", {"input_tokens": 2, "cache_read_input_tokens": 152963,
                                        "cache_creation_input_tokens": 13540}), acc)
    assert acc.context_pct == pytest.approx(16.65, abs=0.01)  # was read as 83% against a 200K guess


def test_killed_session_keeps_an_estimated_cost(cfg):
    acc = _acc(cfg, rollover_pct=80)
    usage = {"input_tokens": 2, "output_tokens": 10, "cache_read_input_tokens": 100000, "cache_creation_input_tokens": 0}
    events = parse_claude_line(_assistant("m1", usage), acc)
    assert acc.cost_usd == pytest.approx((2 * 4 + 10 * 20 + 100000 * 0.20) / 1e6)
    assert events[0][1]["cost"] == pytest.approx(acc.cost_usd)  # the live turn event carries it too
    assert not acc.cost_reported and acc.to_outcome(143, rolled_over=True).cost_usd == pytest.approx(acc.cost_usd)


def test_one_api_call_is_priced_once_however_many_lines_repeat_it(cfg):
    acc = _acc(cfg)
    usage = {"input_tokens": 0, "output_tokens": 1000, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    for _ in range(3):  # one line per content block of the same message
        parse_claude_line(_assistant("m1", usage), acc)
    assert acc.cost_usd == pytest.approx(1000 * 20 / 1e6)


def test_reported_cost_replaces_the_estimate(cfg):
    acc = _acc(cfg)
    parse_claude_line(_assistant("m1", {"input_tokens": 1000000}), acc)
    assert acc.cost_usd == pytest.approx(4.0)
    parse_claude_line(json.dumps({"type": "result", "session_id": "s", "total_cost_usd": 0.5, "result": "ok"}), acc)
    assert acc.cost_usd == 0.5 and acc.cost_reported
    parse_claude_line(_assistant("m2", {"input_tokens": 1000000}), acc)  # a late line does not add to a reported cost
    assert acc.cost_usd == 0.5


def test_interrupted_result_with_zero_cost_keeps_the_estimate(cfg):
    acc = _acc(cfg)
    parse_claude_line(_assistant("m1", {"input_tokens": 1000000}), acc)
    parse_claude_line(json.dumps({"type": "result", "subtype": "error_during_execution", "session_id": "s",
                                  "total_cost_usd": 0, "modelUsage": {}}), acc)
    assert acc.cost_usd == pytest.approx(4.0) and not acc.cost_reported


def test_unpriced_model_adds_nothing(cfg):
    acc = _acc(cfg)
    parse_claude_line(_assistant("m1", {"input_tokens": 1000000}, model="claude-unknown-9"), acc)
    assert acc.cost_usd == 0.0


# ------------------------------------------------------------------ an invocation's usage and the usage window

SONNET = "claude-sonnet-5-5"


def _model_usage(model=SONNET, read=0, write_5m=0, write_1h=0, output=0, inp=0) -> dict:
    """A `modelUsage` / `model_usage_since_last_result` dict as Claude Code writes it (camel case, per model)."""
    return {model: {"inputTokens": inp, "outputTokens": output, "cacheReadInputTokens": read,
                    "cacheCreationInputTokens": write_5m + write_1h, "cacheCreationEphemeral5mInputTokens": write_5m,
                    "cacheCreationEphemeral1hInputTokens": write_1h, "contextWindow": 1000000, "costUSD": 0.01}}


def _result(since=None, turns=1, reason="completed", cumulative=None, is_error=False):
    return json.dumps({"type": "result", "subtype": "success", "is_error": is_error, "session_id": "s", "result": "",
                       "total_cost_usd": 0.5, "num_turns": turns, "terminal_reason": reason,
                       "modelUsage": cumulative if cumulative is not None else {},
                       "model_usage_since_last_result": since if since is not None else {}})


def _main_message(msg_id, parent=None, **usage):
    return json.dumps({"type": "assistant", "parent_tool_use_id": parent,
                       "message": {"id": msg_id, "model": SONNET, "content": [], "usage": usage}})


def _tool_output(content, parent=None):
    return json.dumps({"type": "user", "parent_tool_use_id": parent, "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "toolu_x", "content": content}]}})


def _init(**extra):
    return json.dumps({"type": "system", "subtype": "init", "session_id": "s", "model": SONNET, **extra})


def usage_of(cfg, *lines, **acc_kwargs) -> dict:
    acc = _acc(cfg, **acc_kwargs)
    for line in lines:
        parse_claude_line(line, acc)
    return acc.to_outcome(0).usage


def test_usage_sums_every_result_of_the_invocation(cfg):  # Review Focus 3
    lines = [_result(_model_usage(write_1h=130480), turns=64)]
    lines += [_result(_model_usage(write_5m=300), turns=1) for _ in range(8)]
    lines += [_result({}, turns=0, reason="api_error", is_error=True) for _ in range(10)]
    u = usage_of(cfg, *lines)
    assert u["tokens"]["cache_write_5m"] + u["tokens"]["cache_write_1h"] == 130480 + 8 * 300
    assert u["turns"] == 72 and u["terminal_reason"] == "completed" and u["estimated"] is False


def test_a_resumed_invocation_never_takes_the_sessions_cumulative_usage(cfg):
    u = usage_of(cfg, _result({}, turns=0, cumulative=_model_usage(read=900)),
                 _result(_model_usage(read=100), turns=1, cumulative=_model_usage(read=1000)))
    assert u["tokens"]["cache_read"] == 100 and u["turns"] == 1 and u["estimated"] is False


def test_a_result_with_no_usage_keeps_the_per_message_estimate(cfg):  # a killed or interrupted session
    lines = [_main_message(f"m{n}", cache_read_input_tokens=100) for n in (1, 2, 3)]
    lines.insert(1, _main_message("m1", cache_read_input_tokens=100))  # one more line of the same message
    u = usage_of(cfg, *lines, _result({}, turns=9, reason=None, cumulative=_model_usage(read=5000)))
    assert u["estimated"] is True and u["tokens"]["cache_read"] == 300 and u["turns"] == 3
    assert u["usd"]["cache_read"] == pytest.approx(round(300 * 0.10 / 1e6, 6))


def test_a_session_with_no_result_is_estimated_from_its_messages(cfg):
    u = usage_of(cfg, _main_message("m1", input_tokens=5, output_tokens=7, cache_creation_input_tokens=40,
                                    cache_creation={"ephemeral_1h_input_tokens": 30, "ephemeral_5m_input_tokens": 0}))
    assert u["tokens"] == {"input": 5, "output": 7, "cache_read": 0, "cache_write_5m": 10, "cache_write_1h": 30}
    assert (u["estimated"], u["turns"], u["terminal_reason"]) == (True, 1, None)


def test_usage_splits_writes_by_ttl_and_prices_them(cfg):
    # claude-sonnet-5-5: 1h 1_000_000 -> 4.0; 5m 1_000_000 -> 2.5; read 1_000_000 -> 0.1
    u = usage_of(cfg, _result(_model_usage(read=1_000_000, write_5m=1_000_000, write_1h=1_000_000)))
    assert u["tokens"] == {"input": 0, "output": 0, "cache_read": 1_000_000, "cache_write_5m": 1_000_000,
                           "cache_write_1h": 1_000_000}
    assert u["usd"] == {"input": 0.0, "output": 0.0, "cache_read": 0.1, "cache_write": 6.5}


def test_creation_the_ttl_fields_do_not_cover_is_a_five_minute_write_and_an_unpriced_model_adds_nothing(cfg):
    from agentflow.agents import price_split, usage_split

    usage = {SONNET: {"cacheCreationInputTokens": 1000, "cacheCreationEphemeral1hInputTokens": 400},
             "claude-unknown-9": {"inputTokens": 1_000_000, "outputTokens": 3}, "junk": "not a dict"}
    assert usage_split(usage) == {"input": 1_000_000, "output": 3, "cache_read": 0, "cache_write_5m": 600,
                                  "cache_write_1h": 400}
    assert price_split(cfg.agents["claude"].prices, usage) == {
        "input": 0.0, "output": 0.0, "cache_read": 0.0, "cache_write": round((600 * 2.5 + 400 * 4.0) / 1e6, 6)}
    assert usage_split({}) == {"input": 0, "output": 0, "cache_read": 0, "cache_write_5m": 0, "cache_write_1h": 0}


def test_prefix_write_and_tool_output_count_the_main_thread_only(cfg):
    u = usage_of(cfg,
                 _main_message("sub1", parent="toolu_a", cache_creation_input_tokens=999),
                 _main_message("m1", cache_creation_input_tokens=25404),
                 _tool_output("0123456789"),
                 _tool_output("y" * 500, parent="toolu_a"),
                 _main_message("m2", cache_creation_input_tokens=3000),
                 _tool_output([{"type": "text", "text": "x" * 20}, {"type": "image", "source": {}}]))
    assert (u["prefix_write"], u["tool_output_chars"]) == (25404, 30)
    assert u["turns"] == 2  # the subagent's message is not a main-thread call


def test_auto_memory_reads_the_init_events_memory_paths(cfg):
    assert usage_of(cfg, _init(memory_paths=None))["auto_memory"] is False
    assert usage_of(cfg, _init(memory_paths={"auto": "/home/u/.claude/projects/x/memory/"}))["auto_memory"] is True
    assert usage_of(cfg)["auto_memory"] is None  # no init: unknown


def _windows(**windows):
    """A `rate_limit_event` whose `unifiedWindows` carries `name=(utilization, status)`."""
    unified = {name: {"utilization": u, "resetsAt": 1794910800, "status": status} for name, (u, status) in windows.items()}
    return json.dumps({"type": "rate_limit_event", "session_id": "s", "rate_limit_info": {
        "status": "allowed", "resetsAt": 1794910800, "rateLimitType": "five_hour", "unifiedWindows": unified}})


def test_a_usage_window_event_only_on_news(cfg):
    acc = _acc(cfg, windows={"five_hour": (0.40, "allowed")})
    events = []
    for line in (_windows(five_hour=(0.40, "allowed")), _windows(five_hour=(0.44, "allowed")),
                 _windows(five_hour=(0.45, "allowed")),
                 _windows(five_hour=(0.45, "allowed_warning"), seven_day=(0.41, "allowed"))):
        events += parse_claude_line(line, acc)
    assert [(e["window"], e["utilization"], e["status"]) for n, e in events if n == "usage_window"] == \
        [("five_hour", 0.45, "allowed"), ("five_hour", 0.45, "allowed_warning"), ("seven_day", 0.41, "allowed")]
    assert events[0][1] == {"window": "five_hour", "utilization": 0.45, "resets_at": 1794910800, "status": "allowed"}
    assert acc.limit["unifiedWindows"]["seven_day"]["utilization"] == 0.41  # the limit info is still kept


def test_a_window_with_no_utilization_is_not_news(cfg):
    acc = _acc(cfg)
    line = json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": {
        "five_hour": {"status": "allowed"}, "seven_day": "junk", "other_window": {"utilization": 0.5}}}})
    assert parse_claude_line(line, acc) == [] and acc.windows == {}


def test_a_codex_payload_is_estimated_with_no_turns():
    o, _ = parse_file(FIXTURES / "codex_stream.jsonl", parser=parse_codex_line)
    assert o.usage["estimated"] is True and o.usage["turns"] == 0 and set(o.usage["tokens"].values()) == {0}


def test_run_puts_usage_on_agent_exited(fake, fake_claude, call):
    fake.script({STEP: [{"model_id": SONNET, "cache_write_1h": 1000, "cache_read": 2000, "output_tokens": 5,
                         "results": [{"model_usage_since_last_result": _model_usage(read=100), "num_turns": 2}]}]})
    events, on_event = collect()
    o = fake_claude.run(call, on_event)
    exited = events[-1][1]
    assert set(exited["usage"]) >= {"tokens", "usd", "turns", "prefix_write", "estimated"}
    assert exited["usage"] == o.usage
    assert exited["usage"]["tokens"]["cache_read"] == 2100 and exited["usage"]["tokens"]["cache_write_1h"] == 1000
    assert exited["usage"]["tokens"]["output"] == 5
    assert exited["usage"]["turns"] == 3 and exited["usage"]["estimated"] is False


def test_the_fakes_result_reports_the_sessions_total_and_this_invocations_share(fake, fake_claude, call):
    fake.script({STEP: [{"cache_read": 700}, {"cache_read": 300}]})
    fake_claude.run(call, collect()[1])
    o = fake_claude.run(dataclasses.replace(call, resume_session=fake_claude_session(call)), collect()[1])
    results = [json.loads(line) for line in call.transcript_path.read_text().splitlines()
               if json.loads(line).get("type") == "result"]
    assert [r["model_usage_since_last_result"]["fake-sonnet"]["cacheReadInputTokens"] for r in results] == [700, 300]
    assert results[-1]["modelUsage"]["fake-sonnet"]["cacheReadInputTokens"] == 1000
    assert o.usage["tokens"]["cache_read"] == 300  # this invocation's share, never the session's total


def fake_claude_session(call) -> str:
    lines = [json.loads(line) for line in call.transcript_path.read_text().splitlines()]
    return next(line["session_id"] for line in lines if line.get("type") == "result")


def test_a_run_emits_only_the_windows_that_moved_since_the_runs_last(fake, fake_claude, call):
    fake.script({STEP: [{"windows": {"five_hour": 0.42, "seven_day": 0.41}}]})
    events, on_event = collect()
    seeded = {"five_hour": {"utilization": 0.40, "resets_at": 1794910800, "status": "allowed", "at": "t"}}
    fake_claude.run(dataclasses.replace(call, usage_windows=seeded), on_event)
    assert [(p["window"], p["utilization"]) for n, p in events if n == "usage_window"] == [("seven_day", 0.41)]


def _reading(five_hour=None, resets_at=1794910800):
    """A `rate_limit_event` whose `five_hour` window has `five_hour` utilization (a number only when it is not None)."""
    entry = {"status": "allowed"}
    if five_hour is not None:
        entry["utilization"] = five_hour
    if resets_at is not None:
        entry["resetsAt"] = resets_at
    return json.dumps({"type": "rate_limit_event", "rate_limit_info": {
        "status": "allowed", "resetsAt": resets_at, "rateLimitType": "five_hour", "unifiedWindows": {"five_hour": entry}}})


def test_the_outcome_keeps_the_first_and_last_reading_per_window(cfg):
    acc = _acc(cfg)
    for line in (_reading(0.40), _reading(0.43), _reading(0.99, resets_at=None)):  # the last has no `resetsAt`
        parse_claude_line(line, acc)
    outcome = acc.to_outcome(0)
    assert outcome.first_readings == {"five_hour": {"utilization": 0.40, "resets_at": 1794910800, "refused": False}}
    assert outcome.last_readings == {"five_hour": {"utilization": 0.43, "resets_at": 1794910800, "refused": False}}
    assert StreamAccumulator(default_window=1).to_outcome(0).last_readings == {}


def test_the_readings_ignore_what_is_not_a_number(cfg):
    acc = _acc(cfg)
    line = json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": {
        "five_hour": {"utilization": True, "resetsAt": 1794910800}, "seven_day": {"utilization": 0.5, "resetsAt": "x"},
        "other_window": {"utilization": 0.5, "resetsAt": 1794910800}}}})
    parse_claude_line(line, acc)
    assert acc.last_readings == {} and acc.first_readings == {}


def test_a_number_too_large_for_a_float_is_no_reading(cfg):
    acc = _acc(cfg)
    huge = 10**400
    line = json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "resetsAt": huge,
                                                                       "unifiedWindows": {
        "five_hour": {"utilization": 0.5, "resetsAt": huge}, "seven_day": {"utilization": huge, "resetsAt": 1794910800}}}})
    parse_claude_line(line, acc)  # an OverflowError here would end the session
    assert acc.last_readings == {} and acc.first_readings == {}


def test_only_the_top_level_status_marks_a_reading_refused(cfg):
    acc = _acc(cfg)
    parse_claude_line(_limit("allowed", window="rejected"), acc)
    assert acc.last_readings["five_hour"]["refused"] is False
    parse_claude_line(_limit("rejected"), acc)
    assert acc.last_readings["five_hour"] == {"utilization": 1.0, "resets_at": 1793439000, "refused": True}
    assert acc.first_readings["five_hour"]["refused"] is False  # the first reading of the window stays


def test_a_rejection_that_names_another_window_refuses_nothing(cfg):
    acc = _acc(cfg)
    line = json.loads(_limit("rejected"))
    line["rate_limit_info"]["rateLimitType"] = "seven_day"
    parse_claude_line(json.dumps(line), acc)
    assert acc.last_readings["five_hour"]["refused"] is False
    assert acc.last_readings["seven_day"] == {"utilization": 1.0, "resets_at": 1793439000, "refused": True}


def test_a_rejection_with_no_window_entry_is_recorded_refused(cfg):
    acc = _acc(cfg)
    line = json.dumps({"type": "rate_limit_event", "rate_limit_info": {
        "status": "rejected", "resetsAt": 1793439000, "rateLimitType": "five_hour"}})
    parse_claude_line(line, acc)
    assert acc.last_readings == {"five_hour": {"utilization": 1.0, "resets_at": 1793439000, "refused": True}}
    assert acc.windows == {}  # the run-seeded dedupe map is not touched


def test_a_rejection_of_an_unknown_window_is_not_recorded(cfg):
    acc = _acc(cfg)
    line = json.dumps({"type": "rate_limit_event", "rate_limit_info": {
        "status": "rejected", "resetsAt": 1793439000, "rateLimitType": "seven_day_opus"}})
    parse_claude_line(line, acc)
    assert acc.last_readings == {} and acc.interruption(1).kind == "usage_limit"  # the CLI's own hold still covers it


def test_a_run_session_may_not_edit_the_window_file(claude, call, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    rule = f"Edit(/{tmp_path / 'state' / 'agentflow'}/usage_window.*)"
    assert rule.startswith("Edit(//") and rule in deny_rules(claude.argv(call))
    assert rule in deny_rules(claude.argv(dataclasses.replace(call, read_only_role=True, add_dirs=[tmp_path / "ws"])))


def test_the_stream_loop_reports_a_reading_as_it_arrives(fake, fake_claude, call):
    fake.script({STEP: [{"windows": {"five_hour": 0.88}}, ]})
    seen = []
    fake_claude.run(dataclasses.replace(call, on_reading=lambda readings: seen.append(readings)), collect()[1])
    assert seen and seen[-1]["five_hour"]["utilization"] == 0.88


def test_a_reading_callback_that_raises_never_stops_the_call(fake, fake_claude, call):
    fake.script({STEP: [{"windows": {"five_hour": 0.88}, "result": {"status": "done", "summary": "ok"}}]})

    def boom(readings):
        raise RuntimeError("the file is broken")

    o = fake_claude.run(dataclasses.replace(call, on_reading=boom), collect()[1])
    assert o.exit_code == 0 and o.interruption is None and o.last_readings["five_hour"]["utilization"] == 0.88


# --------------------------------------------------------------------------- why a call ended


def _limit(status, resets_at=1793439000, window="allowed"):
    return json.dumps({"type": "rate_limit_event", "session_id": "s", "rate_limit_info": {
        "status": status, "resetsAt": resets_at, "rateLimitType": "five_hour", "overageStatus": "rejected",
        "unifiedWindows": {"five_hour": {"utilization": 1.0, "resetsAt": resets_at, "status": window}}}})


def _end(is_error=False):
    return json.dumps({"type": "result", "subtype": "success", "is_error": is_error, "session_id": "s", "result": ""})


def test_a_clean_end_is_no_interruption(cfg):
    acc = _acc(cfg)
    parse_claude_line(_limit("allowed"), acc)
    parse_claude_line(_end(), acc)
    assert acc.to_outcome(0).interruption is None


def test_a_rejected_limit_gives_its_reset_time(cfg):
    acc = _acc(cfg)
    parse_claude_line(_limit("rejected"), acc)
    why = acc.to_outcome(1).interruption
    assert (why.kind, why.until, why.reached_model) == ("usage_limit", 1793439000, False)
    assert why.limit["rateLimitType"] == "five_hour"  # kept as it came: a real rejection has not been seen yet


def test_a_rejected_window_alone_refuses_nothing(cfg):
    acc = _acc(cfg)
    parse_claude_line(_limit("allowed", window="rejected"), acc)
    parse_claude_line(_end(), acc)
    assert acc.to_outcome(0).interruption is None


def test_the_latest_limit_event_decides(cfg):
    acc = _acc(cfg)
    parse_claude_line(_limit("rejected"), acc)
    parse_claude_line(_limit("allowed"), acc)
    parse_claude_line(_end(), acc)
    assert acc.to_outcome(0).interruption is None


def test_a_rejection_with_no_reset_time_is_transient(cfg):
    acc = _acc(cfg)
    parse_claude_line(_limit("rejected", resets_at=None), acc)
    assert acc.to_outcome(1).interruption.kind == "transient"


@pytest.mark.parametrize("exit_code, lines", [(1, []), (0, [_end(is_error=True)])])
def test_a_failed_call_is_transient(cfg, exit_code, lines):
    acc = _acc(cfg)
    for line in lines:
        parse_claude_line(line, acc)
    why = acc.to_outcome(exit_code).interruption
    assert (why.kind, why.until, why.reached_model) == ("transient", None, False)


def test_a_model_reply_counts_as_reaching_the_model(cfg):
    acc = _acc(cfg)
    parse_claude_line(_assistant("m1", {"input_tokens": 10}), acc)
    assert acc.to_outcome(1).interruption.reached_model is True


def test_a_synthetic_error_message_is_not_a_model_reply(cfg):
    acc = _acc(cfg)
    parse_claude_line(_assistant("m1", {"input_tokens": 0}, model="<synthetic>"), acc)
    assert acc.to_outcome(1).interruption.reached_model is False


def test_a_codex_call_that_exits_cleanly_is_no_interruption():
    acc = StreamAccumulator(default_window=1000)
    assert acc.to_outcome(0).interruption is None  # codex sends no `result` event


def test_a_run_agent_does_not_inherit_a_dropped_variable(fake, fake_claude, call, cfg, monkeypatch):
    from agentflow import run_env
    from agentflow.config import EnvInherit

    monkeypatch.setenv("AGENTFLOW_FAKE_ENV", "LEAKED_URL,KEPT_URL,FROM_PACK")
    monkeypatch.setenv("LEAKED_URL", "leak-sentinel-7f3a")
    monkeypatch.setenv("KEPT_URL", "kept-value")
    cfg = dataclasses.replace(cfg, defaults=dataclasses.replace(
        cfg.defaults, env_inherit=EnvInherit(drop=["LEAKED_*"], drop_dotenv=[])))
    fake_claude.run(dataclasses.replace(call, env_base=run_env.base(cfg), env={"FROM_PACK": "1"}), collect()[1])
    recorded = fake.calls()[0]["env"]
    assert "LEAKED_URL" not in recorded and recorded["KEPT_URL"] == "kept-value"
    assert recorded["AGENTFLOW_RUN"] == call.run_id and recorded["FROM_PACK"] == "1"


def test_the_process_environment_reaches_the_agent_only_when_the_call_has_no_base(fake, fake_claude, call, monkeypatch):
    seen: dict[str, dict] = {}
    real = subprocess.Popen

    def spy(argv, **kwargs):
        seen[kwargs["env"].get("AGENTFLOW_STEP", "")] = kwargs["env"]
        return real(argv, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", spy)
    monkeypatch.setenv("LEAKED_URL", "leak-sentinel-7f3a")
    fake_claude.run(call, collect()[1])
    assert seen[STEP]["LEAKED_URL"] == "leak-sentinel-7f3a"  # no env_base: this process's environment, as before
    fake_claude.run(dataclasses.replace(call, env_base={"PATH": os.environ["PATH"]}), collect()[1])
    assert "LEAKED_URL" not in seen[STEP] and seen[STEP]["AGENTFLOW_RUN"] == call.run_id


def _spy_env(monkeypatch) -> dict[str, dict]:
    seen: dict[str, dict] = {}
    real = subprocess.Popen

    def spy(argv, **kwargs):
        seen[kwargs["env"].get("AGENTFLOW_STEP", "")] = kwargs["env"]
        return real(argv, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", spy)
    return seen


def _sourced_path(env_file: str, start_path: str = "/usr/local/bin:/usr/bin:/bin") -> str:
    """The PATH a shell has after it sources `env_file`, starting from a login shell's reordered PATH."""
    out = subprocess.run(["/bin/sh", "-c", '. "$1"; printf %s "$PATH"', "sh", env_file],
                         env={"PATH": start_path}, capture_output=True, text=True, check=True)
    return out.stdout


def test_a_claude_session_keeps_the_runners_path_through_its_login_shell(fake, fake_claude, call, monkeypatch):
    # Claude Code's Bash tool starts a login shell, and macOS's path_helper then moves /usr/local/bin first: an
    # agent saw an old Node there while the gates, under the runner's PATH, saw the new one.
    seen = _spy_env(monkeypatch)
    path = "/opt/it's here/bin:/usr/local/bin:/usr/bin:/bin"
    fake_claude.run(dataclasses.replace(call, env_base={"PATH": path}), collect()[1])
    env_file = seen[STEP]["CLAUDE_ENV_FILE"]
    assert Path(env_file).parent == call.transcript_path.parent  # in the runner's state, where no agent edits
    assert _sourced_path(env_file) == path


def test_the_pack_env_path_wins_in_the_claude_shell(fake, fake_claude, call, monkeypatch):
    seen = _spy_env(monkeypatch)
    fake_claude.run(dataclasses.replace(call, env_base={"PATH": "/usr/bin:/bin"}, env={"PATH": "/pack/bin:/usr/bin:/bin"}),
                    collect()[1])
    assert _sourced_path(seen[STEP]["CLAUDE_ENV_FILE"]) == "/pack/bin:/usr/bin:/bin"


def test_an_inherited_claude_env_file_is_still_sourced_after_the_path(fake, fake_claude, call, monkeypatch, tmp_path):
    seen = _spy_env(monkeypatch)
    own = tmp_path / "own env.sh"
    own.write_text('export PATH="/venv/bin:$PATH"\n')
    fake_claude.run(dataclasses.replace(call, env_base={"PATH": "/usr/bin:/bin", "CLAUDE_ENV_FILE": str(own)}),
                    collect()[1])
    env_file = seen[STEP]["CLAUDE_ENV_FILE"]
    assert env_file != str(own)
    assert _sourced_path(env_file) == "/venv/bin:/usr/bin:/bin"
    own.unlink()  # a file that is gone by the time the shell starts is skipped, not an error
    assert _sourced_path(env_file) == "/usr/bin:/bin"


def test_a_codex_session_gets_no_claude_env_file(fake, cfg, call, monkeypatch):
    seen = _spy_env(monkeypatch)
    codex = CodexAgent(dataclasses.replace(cfg.agents["codex"], command=fake.command), cfg.context)
    codex.run(dataclasses.replace(call, env_base={"PATH": os.environ["PATH"]}), collect()[1])
    assert "CLAUDE_ENV_FILE" not in seen[STEP]


# ------------------------------------------------------------------ a setting the CLI did not honour


def _spec(cfg, **changes):
    return dataclasses.replace(cfg.agents["claude"], **changes)


def test_ignored_settings_reads_the_usage_split(cfg):
    assert ignored_settings(_spec(cfg, cache_ttl="5m"), {"tokens": {"cache_write_1h": 10}}) == ["cache_ttl"]
    assert ignored_settings(_spec(cfg, cache_ttl="1h"), {"tokens": {"cache_write_5m": 10}}) == ["cache_ttl"]
    assert ignored_settings(_spec(cfg, lean=True), {"auto_memory": True}) == ["auto_memory"]
    assert ignored_settings(_spec(cfg), {}) == []


def test_ignored_settings_is_quiet_when_the_cli_did_what_was_asked(cfg):
    assert ignored_settings(_spec(cfg, cache_ttl="5m"), {"tokens": {"cache_write_5m": 10}}) == []
    assert ignored_settings(_spec(cfg, cache_ttl="1h"), {"tokens": {"cache_write_5m": 10, "cache_write_1h": 4}}) == []
    assert ignored_settings(_spec(cfg, cache_ttl="1h"), {"tokens": {"cache_write_1h": 4}}) == []
    assert ignored_settings(_spec(cfg, cache_ttl="cli"), {"tokens": {"cache_write_1h": 4}}) == []
    assert ignored_settings(_spec(cfg, lean=False), {"auto_memory": True}) == []
    assert ignored_settings(_spec(cfg, lean=True), {"auto_memory": False}) == []


def test_ignored_settings_gives_both_when_both_apply(cfg):
    usage = {"tokens": {"cache_write_1h": 10}, "auto_memory": True}
    assert ignored_settings(_spec(cfg, cache_ttl="5m", lean=True), usage) == ["cache_ttl", "auto_memory"]


# ------------------------------------------------------------------ sub-agent descriptions, cost and concurrency


def _parallel_events(fake, fake_claude, call, subs):
    fake.script({STEP: [{"model_id": SONNET, "parallel_subagents": subs}]})
    events, on_event = collect()
    fake_claude.run(call, on_event)
    return events


def test_two_task_calls_in_one_message_start_before_either_finishes(fake, fake_claude, call, wt):
    events = _parallel_events(fake, fake_claude, call, [
        {"description": "Task 2: a", "write": {"src/a.py": "a = 1\n"}, "output_tokens": 1000},
        {"description": "Task 3: b", "write": {"src/b.py": "b = 1\n"}, "output_tokens": 5000}])
    names = [n for n, _ in events if n.startswith("subagent_")]
    assert names == ["subagent_started", "subagent_started", "subagent_finished", "subagent_finished"]
    assert [p["description"] for n, p in events if n == "subagent_started"] == ["Task 2: a", "Task 3: b"]
    assert [p["description"] for n, p in events if n == "subagent_finished"] == ["Task 2: a", "Task 3: b"]
    assert (wt / "src" / "a.py").read_text() == "a = 1\n" and (wt / "src" / "b.py").read_text() == "b = 1\n"


def test_a_subagents_cost_comes_from_its_own_usage_lines(fake, fake_claude, call):
    events = _parallel_events(fake, fake_claude, call, [
        {"description": "Task 2: a", "output_tokens": 1000}, {"description": "Task 3: b", "output_tokens": 5000}])
    finished = [p for n, p in events if n == "subagent_finished"]
    assert finished[0]["cost_usd"] > 0 and finished[0]["cost_usd"] != finished[1]["cost_usd"]
    assert finished[1]["cost_usd"] > finished[0]["cost_usd"]


def _call_line(*calls, parent=None):
    return json.dumps({"type": "assistant", "parent_tool_use_id": parent, "message": {"content": [
        {"type": "tool_use", "id": i, "name": "Agent", "input": d} for i, d in calls]}})


def _sub_line(parent, msg_id, output_tokens=1000):
    return json.dumps({"type": "assistant", "parent_tool_use_id": parent, "message": {
        "id": msg_id, "model": SONNET, "content": [], "usage": {"input_tokens": 10, "output_tokens": output_tokens}}})


def _finish_line(*ids):
    return json.dumps({"type": "user", "parent_tool_use_id": None, "message": {"content": [
        {"type": "tool_result", "tool_use_id": i, "content": "ok"} for i in ids]}})


def test_a_subagent_that_errored_is_not_ok(cfg):
    # a `Task` call the CLI refused (an unknown agent type, a denied tool) comes back as an error result
    acc = _acc(cfg)
    parse_claude_line(_call_line(("t1", {"description": "Task 2: a"}), ("t2", {"description": "Task 3: b"})), acc)
    line = json.dumps({"type": "user", "parent_tool_use_id": None, "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "ok"},
        {"type": "tool_result", "tool_use_id": "t2", "content": "Agent type 'x' not found", "is_error": True}]}})
    done = [p for n, p in parse_claude_line(line, acc) if n == "subagent_finished"]
    assert [(p["description"], p["ok"]) for p in done] == [("Task 2: a", True), ("Task 3: b", False)]


@pytest.mark.parametrize("extra, background", [({}, False), ({"run_in_background": False}, False),
                                               ({"run_in_background": True}, True),
                                               ({"run_in_background": "yes"}, True)])  # fail closed: any truthy value
def test_a_subagent_started_in_the_background_is_marked_on_both_events(cfg, extra, background):
    acc = _acc(cfg)
    started = [p for n, p in parse_claude_line(_call_line(("t1", {"description": "Task 2: a", **extra})), acc)
               if n == "subagent_started"]
    done = [p for n, p in parse_claude_line(_finish_line("t1"), acc) if n == "subagent_finished"]
    assert [p["background"] for p in started] == [background] and [p["background"] for p in done] == [background]


def test_a_subagent_description_is_cut_and_a_missing_or_odd_one_is_empty(cfg):
    acc = _acc(cfg)
    events = parse_claude_line(_call_line(("t1", {"description": "x" * 500}), ("t2", {}), ("t3", {"description": 7})), acc)
    assert [p["description"] for _, p in events if _ == "subagent_started"] == ["x" * 200, "", ""]


def test_untrusted_stream_lines_never_raise_nor_inflate_a_subagents_cost(cfg):
    acc = _acc(cfg)
    parse_claude_line(_call_line(("t1", {"description": "one"}), ("t2", {"description": "two"})), acc)
    for line in ("{not json", "[]", '{"type": "assistant", "message": "text"}', '{"type": "assistant", "message": []}',
                 '{"type": "user", "message": {"content": "x"}}', _call_line(("t9", "not a dict")),
                 json.dumps({"type": "assistant", "parent_tool_use_id": ["t1"], "message": {"usage": {"output_tokens": 9}}}),
                 json.dumps({"type": "assistant", "parent_tool_use_id": "unknown", "message": {
                     "id": "u", "model": SONNET, "usage": {"output_tokens": 999999}}})):
        parse_claude_line(line, acc)
    assert set(acc.subagent_usage) == {"t1", "t2", "t9"}  # only calls that started; "unknown" is not tracked
    parse_claude_line(_sub_line("t1", "m1"), acc)
    done = parse_claude_line(_finish_line("t1", "t2"), acc)
    costs = [p["cost_usd"] for n, p in done if n == "subagent_finished"]
    assert costs[0] > 0 and costs[1] == 0
    assert acc.subagent_usage == {"t9": {}}  # a finished call is forgotten: a late line naming it is ignored
    parse_claude_line(_sub_line("t1", "late"), acc)
    assert acc.subagent_usage == {"t9": {}}


def test_a_subagents_lines_stay_out_of_the_main_threads_numbers(cfg):
    plain = _acc(cfg)
    parse_claude_line(_assistant("m1", {"input_tokens": 10, "output_tokens": 20}, SONNET), plain)
    acc = _acc(cfg)
    parse_claude_line(_call_line(("t1", {"description": "one"})), acc)
    parse_claude_line(_sub_line("t1", "s1", 5000), acc)
    parse_claude_line(_assistant("m1", {"input_tokens": 10, "output_tokens": 20}, SONNET), acc)
    assert acc.main_calls == plain.main_calls == 1 and acc.line_type == plain.line_type == "assistant"
    assert acc.context_pct == plain.context_pct
    assert acc.usage_payload()["turns"] == plain.usage_payload()["turns"] == 1


# ------------------------------------------------------------------ the graph: snapshot env, allow and deny rules, first edit

GRAPH_CMD = "/u/bin/agentflow"


def settings_of(argv: list[str]) -> dict:
    return json.loads(argv[argv.index("--settings") + 1])


def graph_fields(tmp_path: Path, cmd: str = GRAPH_CMD) -> dict:
    return {"graph_snapshot": tmp_path / "runs/r/graph.sqlite", "graph_cmd": cmd, "graph_dir": tmp_path / "graph"}


def test_graph_allow_lists_flow_and_card():
    assert GRAPH_READ == ("status", "query", "show", "why", "impact", "flow", "card")
    assert GRAPH_BARE == ("status", "impact", "card")
    cmd = GRAPH_CMD
    assert graph_allow(cmd) == [f"Bash({cmd} graph status)", f"Bash({cmd} graph status *)", f"Bash({cmd} graph query *)",
                                f"Bash({cmd} graph show *)", f"Bash({cmd} graph why *)", f"Bash({cmd} graph impact)",
                                f"Bash({cmd} graph impact *)", f"Bash({cmd} graph flow *)", f"Bash({cmd} graph card)",
                                f"Bash({cmd} graph card *)"]
    for word in ("build", "diagram", "mcp"):
        assert not any(word in rule for rule in graph_allow(cmd))


def test_a_read_only_role_call_allows_graph_impact(claude, call, tmp_path):
    role = dataclasses.replace(call, read_only_role=True, **graph_fields(tmp_path))
    allow = settings_of(claude.argv(role))["permissions"]["allow"]
    assert f"Bash({GRAPH_CMD} graph impact)" in allow and f"Bash({GRAPH_CMD} graph impact *)" in allow
    build = settings_of(claude.argv(dataclasses.replace(role, read_only_role=False)))["permissions"]
    assert "allow" not in build  # a build-role call gets no allow rule, impact included


def user_graph_deny() -> str:
    from agentflow import pack

    return f"Edit(/{pack.user_state_root()}/graph/**)"


def test_every_graph_call_denies_the_user_graph_dir(claude, call, tmp_path):
    for base in (call, dataclasses.replace(call, read_only_role=True), dataclasses.replace(call, read_only=True),
                 dataclasses.replace(call, read_only_role=True, dispatches=True)):
        with_graph = dataclasses.replace(base, **graph_fields(tmp_path))
        deny = settings_of(claude.argv(with_graph))["permissions"]["deny"]
        assert user_graph_deny() in deny and f"Edit(/{tmp_path / 'graph'}/**)" in deny
        # the deny holds with only the store's directory known (no snapshot, no command)
        only_dir = dataclasses.replace(base, graph_dir=tmp_path / "graph")
        assert user_graph_deny() in settings_of(claude.argv(only_dir))["permissions"]["deny"]


def test_the_user_graph_deny_needs_a_home_like_the_other_user_rules(claude, call, tmp_path, monkeypatch):
    from agentflow import layers

    def no_home():
        raise RuntimeError("no home directory")

    monkeypatch.setattr(layers, "user_config_path", no_home)
    deny = settings_of(claude.argv(dataclasses.replace(call, **graph_fields(tmp_path))))["permissions"]["deny"]
    assert f"Edit(/{tmp_path / 'graph'}/**)" in deny and user_graph_deny() not in deny


def test_graph_off_argv_is_unchanged(claude, call, tmp_path):
    """No `graph_dir`: neither graph deny, and the `--settings` value is K2's, byte for byte."""
    from agentflow import layers, pack
    from agentflow.agents import READ_ONLY_DENY, RUNNER_ONLY_DENY

    runs = tmp_path / "state/runs"
    for base in (call, dataclasses.replace(call, read_only_role=True), dataclasses.replace(call, read_only=True)):
        base = dataclasses.replace(base, runs_root=runs)
        argv = claude.argv(base)
        deny = [*(f"Edit(./{path})" for path in base.forbidden_paths), *RUNNER_ONLY_DENY, f"Edit(/{runs}/**)",
                f"Edit(/{layers.user_config_path().parent}/**)", f"Edit(/{pack.user_state_root()}/usage_window.*)"]
        permissions: dict = {"deny": deny}
        if base.read_only_role:
            permissions = {"allow": read_only_allow(base.add_dirs), "deny": [*deny, *READ_ONLY_DENY]}
        assert argv[argv.index("--settings") + 1] == json.dumps({"permissions": permissions})
        assert user_graph_deny() not in json.dumps(argv) and "/graph/**" not in json.dumps(argv)
        # with the graph on, the two denies are the only change of a build call's argv
        with_dir = claude.argv(dataclasses.replace(base, graph_dir=tmp_path / "graph"))
        added = [r for r in settings_of(with_dir)["permissions"]["deny"] if r not in settings_of(argv)["permissions"]["deny"]]
        assert added == [f"Edit(/{tmp_path / 'graph'}/**)", user_graph_deny()]


def test_the_user_graph_deny_holds_with_the_workspace_key_on_and_the_graph_off(claude, call, tmp_path):  # L3
    from agentflow import layers

    runs = tmp_path / "state/runs"
    path = layers.user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    for base in (call, dataclasses.replace(call, read_only_role=True), dataclasses.replace(call, read_only=True)):
        base = dataclasses.replace(base, runs_root=runs)  # no `graph_dir`: this repository's graph is off
        path.write_text("workspace:\n  graph: true\n", encoding="utf-8")
        deny = settings_of(claude.argv(base))["permissions"]["deny"]
        assert user_graph_deny() in deny and not [r for r in deny if r.endswith("/graph/**)") and r != user_graph_deny()]
        assert deny.count(user_graph_deny()) == 1
        with_dir = settings_of(claude.argv(dataclasses.replace(base, graph_dir=tmp_path / "graph")))["permissions"]["deny"]
        assert with_dir.count(user_graph_deny()) == 1  # both on: still one rule
        path.write_text("workspace:\n  graph: false\n", encoding="utf-8")
        assert user_graph_deny() not in settings_of(claude.argv(base))["permissions"]["deny"]
    path.unlink()


def test_graph_allow_skips_unsafe_path():
    assert graph_allow("/My Projects (x)/agentflow") == []


@pytest.mark.parametrize("bad", [
    "/My Projects/agentflow", "/u/bin/agentflow;rm", "/u/$HOME/agentflow", "/u/'q'/agentflow", '/u/"q"/agentflow',
    "/u/*/agentflow", "/u/?/agentflow", "/u/[a]/agentflow", "/u/bin/agentflow\nrm", "-rf", "--help",
    "relative/agentflow", "", "/u/`x`/agentflow", "/u/a&b/agentflow", "/u/a|b/agentflow", "/u/a>b/agentflow",
    "/u/~/agentflow", "/u/bin/agentflow\t", "/u/bin/‮agentflow", "/u/café/agentflow", "/u/../bin/agentflow",
    "/u/bin/agentflow graph build", "/" + "a" * 5000, None, 7])
def test_graph_allow_gives_no_rule_for_a_hostile_command(bad):
    assert graph_allow(bad) == []  # type: ignore[arg-type]
    assert graph_cmd_ok(bad) is False  # the prompt's `{graph_cmd}` uses the same check (`graph_lane.graph_cmd`)


def test_graph_cmd_ok_takes_a_plain_absolute_path():
    assert graph_cmd_ok(GRAPH_CMD) is True and graph_cmd_ok("/opt/agent-flow_2.1/bin/agentflow") is True


def test_read_only_role_argv_allows_graph_reads_and_denies_graph_edits(claude, call, tmp_path):
    role = dataclasses.replace(call, read_only_role=True, **graph_fields(tmp_path))
    perms = settings_of(claude.argv(role))["permissions"]
    assert set(graph_allow(GRAPH_CMD)) <= set(perms["allow"])
    assert f"Edit(/{tmp_path / 'graph'}/**)" in perms["deny"]
    assert not any("graph build" in rule for rule in perms["allow"])
    assert [r for r in perms["allow"] if " graph " in r] == graph_allow(GRAPH_CMD)  # the read subcommands, nothing else
    wave = settings_of(claude.argv(dataclasses.replace(role, dispatches=True)))["permissions"]
    assert set(graph_allow(GRAPH_CMD)) <= set(wave["allow"])


def test_the_graph_deny_rule_follows_the_runs_root_rule(claude, call, tmp_path):
    runs = tmp_path / "state/runs"
    deny = settings_of(claude.argv(dataclasses.replace(call, runs_root=runs, graph_dir=tmp_path / "graph")))["permissions"]["deny"]
    assert deny.index(f"Edit(/{tmp_path / 'graph'}/**)") == deny.index(f"Edit(/{runs}/**)") + 1


def test_no_graph_fields_gives_todays_argv(claude, call, tmp_path):
    for base in (call, dataclasses.replace(call, read_only_role=True), dataclasses.replace(call, read_only=True)):
        argv = claude.argv(base)
        assert " graph " not in json.dumps(argv) and "/graph/**" not in json.dumps(argv)
        perms = settings_of(argv)["permissions"]
        if base.read_only_role:
            assert perms["allow"] == read_only_allow(base.add_dirs)
        # a cmd alone (no snapshot) adds no allow rule, and the deny rule only comes with `graph_dir`
        assert claude.argv(dataclasses.replace(base, graph_cmd=GRAPH_CMD)) == argv
        assert claude.env(dataclasses.replace(base, graph_cmd=GRAPH_CMD, graph_dir=tmp_path / "g")) == claude.env(base)


def test_build_role_gets_deny_but_no_allow(claude, call, tmp_path):
    build = dataclasses.replace(call, **graph_fields(tmp_path))
    perms = settings_of(claude.argv(build))["permissions"]
    assert "allow" not in perms
    assert f"Edit(/{tmp_path / 'graph'}/**)" in perms["deny"]
    assert not any(" graph " in rule for rule in perms["deny"])


def test_an_unsafe_graph_cmd_runs_the_role_call_as_today(claude, call, tmp_path):
    role = dataclasses.replace(call, read_only_role=True)
    hostile = dataclasses.replace(role, **graph_fields(tmp_path, cmd="/My Projects;x/agentflow"))
    plain = dataclasses.replace(role, graph_dir=tmp_path / "graph")
    assert claude.argv(hostile) == claude.argv(plain)  # no allow rule, no error


def test_a_graph_allow_needs_a_snapshot(claude, call, tmp_path):
    no_snapshot = dataclasses.replace(call, read_only_role=True, graph_cmd=GRAPH_CMD, graph_dir=tmp_path / "graph")
    assert not any(" graph " in rule for rule in settings_of(claude.argv(no_snapshot))["permissions"]["allow"])


def test_env_carries_the_snapshot_only_when_set(claude, codex, call, tmp_path):
    snapshot = tmp_path / "runs/r/graph.sqlite"
    for agent in (claude, codex):
        assert GRAPH_SNAPSHOT_ENV not in agent.env(call)
        with_graph = dataclasses.replace(call, **graph_fields(tmp_path))
        assert agent.env(with_graph)[GRAPH_SNAPSHOT_ENV] == str(snapshot)
        assert agent.env(with_graph) == {**agent.env(call), GRAPH_SNAPSHOT_ENV: str(snapshot)}
        # the runner owns the variable: the pack's `defaults.env` can't point a session at another file
        packed = dataclasses.replace(with_graph, env={GRAPH_SNAPSHOT_ENV: "/elsewhere.sqlite"})
        assert agent.env(packed)[GRAPH_SNAPSHOT_ENV] == str(snapshot)


def _editing(tool: str, msg_id: str, parent: str | None = None) -> str:
    return json.dumps({"type": "assistant", "parent_tool_use_id": parent, "message": {
        "id": msg_id, "model": OPUS, "usage": {"input_tokens": 10, "output_tokens": 5},
        "content": [{"type": "tool_use", "id": f"t-{msg_id}", "name": tool, "input": {}}]}})


def feed(lines: list[str]) -> StreamAccumulator:
    acc = StreamAccumulator(default_window=200000)
    for line in lines:
        parse_claude_line(line, acc)
    return acc


def test_first_edit_turn_counts_main_api_calls():
    assert EDIT_TOOLS == ("Edit", "Write", "MultiEdit", "NotebookEdit")
    acc = feed([_editing("Read", "m1"), _editing("Grep", "m2"), _editing("Edit", "m3"), _editing("Write", "m4")])
    assert acc.first_edit_turn == 3 and acc.usage_payload()["first_edit_turn"] == 3


@pytest.mark.parametrize("tool", EDIT_TOOLS)
def test_every_edit_tool_counts(tool):
    assert feed([_editing("Bash", "m1"), _editing(tool, "m2")]).usage_payload()["first_edit_turn"] == 2


def test_a_second_line_of_the_same_message_is_the_same_turn():
    # the stream sends one line per content block, each carrying the message's id and usage: one API call
    acc = feed([_editing("Read", "m1"), _editing("Read", "m2"), _editing("Edit", "m2")])
    assert acc.first_edit_turn == 2


def test_subagent_edit_is_not_a_first_edit():
    acc = feed([_editing("Read", "m1"), _editing("Agent", "m2"), _editing("Edit", "s1", parent="t-m2"),
                _editing("Write", "s2", parent="t-m2")])
    assert acc.first_edit_turn is None and acc.usage_payload()["first_edit_turn"] is None
    acc = feed([_editing("Edit", "s1", parent="t-x"), _editing("Read", "m1"), _editing("Edit", "m2")])
    assert acc.first_edit_turn == 2  # the main thread's own edit, counted only in main-thread calls


def test_no_edit_gives_none():
    assert feed([]).usage_payload()["first_edit_turn"] is None
    assert feed([_editing("Read", "m1"), _editing("Bash", "m2")]).usage_payload()["first_edit_turn"] is None


def test_a_hostile_tool_name_is_not_an_edit():
    lines = [json.dumps({"type": "assistant", "parent_tool_use_id": None, "message": {
        "id": f"m{n}", "model": OPUS, "usage": {"input_tokens": 1},
        "content": [{"type": "tool_use", "id": f"t{n}", "name": name, "input": {}}]}})
        for n, name in enumerate((["Edit"], {"Edit": 1}, "edit", "Edit ", None, 3))]
    assert feed(lines).first_edit_turn is None


def _captured_call(cfg, run, monkeypatch) -> AgentCall:
    from agentflow import lanes
    from agentflow.conditions import make_ctx

    seen: list[AgentCall] = []
    made = lanes.Executor._agent_call

    def spy(self, sr, turn, attempt):
        seen.append(made(self, sr, turn, attempt))
        return seen[-1]

    monkeypatch.setattr(lanes.Executor, "_agent_call", spy)
    ctx = make_ctx(cfg, run.repo, run.state["pipeline"], run.state["params"], run)
    executor = lanes.Executor(cfg, run, make_agents(cfg), ctx, {})
    phase, step = next((p, s) for p in cfg.phases.values() for s in p.steps if s.type == "agent")
    executor.dry_agent_argv(phase, step, f"{phase.name}/{step.id}")
    return seen[-1]


def test_lanes_pass_graph_fields_only_with_a_snapshot(graph_repo, graph_run, python_run, monkeypatch):
    from agentflow import graph_pin, graph_store, pack
    from agentflow.config import GraphPolicy

    pinned = _captured_call(graph_repo.cfg, graph_run, monkeypatch)
    assert pinned.graph_snapshot == graph_pin.snapshot_path(graph_run) is not None
    assert pinned.graph_cmd == graph_run.state["graph"]["cmd"] and pinned.graph_cmd
    assert pinned.graph_dir == graph_store.path_for(pack.state_dir(graph_run.repo)).parent
    off = _captured_call(dataclasses.replace(graph_repo.cfg, graph=GraphPolicy(enabled=False)), python_run, monkeypatch)
    assert (off.graph_snapshot, off.graph_cmd, off.graph_dir) == (None, None, None)


def test_lanes_pass_no_cmd_once_the_snapshot_is_gone(graph_repo, graph_run, monkeypatch):
    from agentflow import graph_pin

    graph_pin.snapshot_path(graph_run).unlink()
    gone = _captured_call(graph_repo.cfg, graph_run, monkeypatch)
    assert gone.graph_snapshot is None and gone.graph_cmd is None and gone.graph_dir is not None


def test_a_resumed_run_with_the_graph_off_keeps_the_live_store_deny(graph_repo, graph_run, monkeypatch):
    from agentflow import graph_store, pack
    from agentflow.config import GraphPolicy

    off = dataclasses.replace(graph_repo.cfg, graph=GraphPolicy(enabled=False))
    resumed = _captured_call(off, graph_run, monkeypatch)  # pinned with the graph on, run on with it off
    assert resumed.graph_snapshot is not None
    assert resumed.graph_dir == graph_store.path_for(pack.state_dir(graph_run.repo)).parent


class _ExitedProc:
    """A Popen stand-in: `wait()` gives `code`, or times out when `code` is None (a process that is still alive).
    `poll()` always says None, as it does on Darwin while the process is still exiting or another thread holds
    Popen's wait lock."""

    pid = 999_999

    def __init__(self, code):
        self.code = code
        self.waits = []

    def poll(self):
        return None

    def wait(self, timeout=None):
        self.waits.append(timeout)
        if self.code is None:
            raise subprocess.TimeoutExpired("agent", timeout)
        return self.code


def _eperm(pid):
    raise PermissionError(1, "Operation not permitted")


def test_signal_group_ignores_eperm_from_an_exiting_agent(monkeypatch):
    # Darwin's killpg answers EPERM for a group whose only member is exiting or a zombie, and `poll()` can still say
    # None then: the wait for its exit is what tells it from a live process, and gone is the same as signalled.
    from agentflow import agents, platform_compat

    monkeypatch.setattr(platform_compat, "terminate_tree", _eperm)
    monkeypatch.setattr(platform_compat, "kill_tree", _eperm)
    proc = _ExitedProc(0)
    agents._signal_group(proc, 15)  # does not raise
    assert proc.waits == [agents.EPERM_SETTLE_S]


def test_signal_group_still_raises_eperm_for_a_live_agent(monkeypatch):
    from agentflow import agents, platform_compat

    monkeypatch.setattr(platform_compat, "terminate_tree", _eperm)
    monkeypatch.setattr(platform_compat, "kill_tree", _eperm)
    with pytest.raises(PermissionError):
        agents._signal_group(_ExitedProc(None), 15)

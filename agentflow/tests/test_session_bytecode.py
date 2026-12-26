"""A repository's own Claude Code hook written in Python must not stop a session that may change nothing.

Claude Code runs the hooks a repository commits inside the session's worktree. A hook that imports a helper beside it
makes Python write `__pycache__/`, and the retro, ask and sizer checks count ignored paths too
(`gitops.tree_state`), so the runner gives those sessions `PYTHONDONTWRITEBYTECODE` (`run_env.leave_no_bytecode`).
Here the scripted agent runs such a hook first, in the environment the runner gave the session."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

import test_ask_cli
import test_retro
from agentflow import run_env
from agentflow.retro import run_retro
from conftest import run_git
from test_agent_step import KEY as STEP_KEY
from test_agent_step import run_step

# Fixtures of the modules above, bound by assignment so pytest finds them here.
gh_log = test_retro.gh_log
claude_on_path = test_ask_cli.claude_on_path

HOOK = ".claude/hooks/guard.py"
FILES = {HOOK: "import helper\nhelper.check()\n", ".claude/hooks/helper.py": "def check():\n    pass\n"}


@pytest.fixture(autouse=True)
def bytecode_on(monkeypatch):
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    monkeypatch.delenv("PYTHONPYCACHEPREFIX", raising=False)


@pytest.fixture
def ran(flow_repo, fake, tmp_path) -> Path:
    """Commit the hook, and make the fake agent run it before each session. Returns the log it adds a line to."""
    log = tmp_path / "hook.log"
    wrapper = tmp_path / "hooked_agent.py"
    wrapper.write_text(
        "import subprocess, sys\n"
        f"subprocess.run([sys.executable, {HOOK!r}], check=True)\n"
        f"open({str(log)!r}, 'a').write('ran\\n')\n"
        f"sys.exit(subprocess.run([sys.executable, {fake.command[1]!r}, *sys.argv[1:]]).returncode)\n", encoding="utf-8")
    fake.command = [sys.executable, str(wrapper)]
    flow_repo.configure()
    test_retro._commit_on_base(flow_repo, FILES)
    return log


def test_the_hook_writes_bytecode_when_nothing_stops_it(flow_repo, ran):
    subprocess.run([sys.executable, HOOK], cwd=flow_repo.root, check=True)
    assert "!! .claude/hooks/__pycache__/" in run_git(flow_repo.root, "status", "--porcelain", "--ignored")


def test_a_python_hook_does_not_stop_a_retro(flow_repo, ran, gh_log):
    test_retro._script_one_add(flow_repo)
    out = run_retro(flow_repo.root, flow_repo.cfg, None, False, test_retro.NOW)
    assert ran.exists() and out.pr_url == test_retro.PR_URL, out.message


def test_a_python_hook_does_not_stop_an_ask(flow_repo, ran, claude_on_path, capsys):
    test_ask_cli.code_repo(flow_repo, claude_on_path)
    flow_repo.script({test_ask_cli.KEY: [test_ask_cli.claims_result(
        (test_ask_cli.GOOD, [test_ask_cli.function_id(flow_repo)]))]})
    code, out, err = test_ask_cli.ask_cmd(flow_repo, capsys)
    assert ran.exists() and code == 0 and test_ask_cli.GOOD in out, err


def test_a_python_hook_does_not_stop_a_sizer(flow_repo, ran):
    flow_repo.configure({"effort": {"sizing": True}})
    run = flow_repo.new_run()
    assert run_step(flow_repo) == "done"
    assert ran.exists() and flow_repo.events(run, "guard_tripped") == []
    sizer, work = flow_repo.calls()
    assert sizer["step"] == f"{STEP_KEY}/size" and work["step"] == STEP_KEY


def test_leave_no_bytecode_keeps_the_packs_env_and_the_config_it_was_given(flow_repo):
    cfg = flow_repo.configure({"defaults": {"env": {"A": "1", "PYTHONDONTWRITEBYTECODE": ""}}})
    quiet = run_env.leave_no_bytecode(cfg)
    assert quiet.defaults.env == {**cfg.defaults.env, "PYTHONDONTWRITEBYTECODE": "1"} and quiet.defaults.env["A"] == "1"
    assert cfg.defaults.env["PYTHONDONTWRITEBYTECODE"] == ""

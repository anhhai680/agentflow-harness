"""An agent installed by npm on Windows is a `.cmd`, which the runner can't start by its name (issue 341): the check
before a run and `doctor` both refuse it, and say what to install."""

from __future__ import annotations

import os
import shutil

import pytest
from conftest import PYTHON_CONFIG

from agentflow import doctor, platform_run
from agentflow.config import load_config
from agentflow.run_cli import _preflight

NATIVE = {"claude": "https://claude.ai/install.ps1", "codex": "https://chatgpt.com/codex/install.ps1"}


def a_path(monkeypatch: pytest.MonkeyPatch, *files: str, windows: bool = True) -> None:
    """`shutil.which` as on Windows, for a `PATH` whose folders hold `files`, one each and in this order."""

    def which(cmd, *args, **kwargs):
        suffixes = [""] if os.path.splitext(cmd)[1] else [".com", ".exe", ".bat", ".cmd"]
        return next((rf"C:\tools\{name}" for name in files if name in [cmd + s for s in suffixes]), None)

    monkeypatch.setattr(shutil, "which", which)
    monkeypatch.setattr(platform_run, "ON_WINDOWS", windows)


def only(agent: str, command: str | None = None):
    cfg = load_config(PYTHON_CONFIG)
    for name, spec in cfg.agents.items():
        spec.enabled = name == agent
    cfg.agents[agent].command = [command or agent]
    return cfg


def no_start(monkeypatch: pytest.MonkeyPatch) -> list:
    """`doctor`'s login check, recorded instead of run."""
    started: list = []
    monkeypatch.setattr(doctor, "run_bounded", lambda argv, cwd: (started.append(argv), (0, ""))[1])
    return started


@pytest.mark.parametrize("agent", ["claude", "codex"])
def test_a_cmd_only_install_is_refused_before_a_run_and_by_doctor(monkeypatch, tmp_path, agent):
    a_path(monkeypatch, f"{agent}.cmd")
    started = no_start(monkeypatch)
    cfg = only(agent)

    problem = _preflight(cfg)
    check = doctor.agent_check(cfg, tmp_path, agent)

    assert problem and f"{agent}.cmd" in problem and NATIVE[agent] in problem and f"agents.{agent}.enabled" in problem
    assert check.status == "fail" and f"{agent}.cmd" in check.detail and NATIVE[agent] in check.fix
    assert started == []


def test_a_command_that_names_the_cmd_file_is_refused_too(monkeypatch, tmp_path):
    a_path(monkeypatch, "claude.cmd")
    no_start(monkeypatch)
    cfg = only("claude", "claude.cmd")

    assert "claude.cmd" in (_preflight(cfg) or "")
    assert doctor.agent_check(cfg, tmp_path, "claude").status == "fail"


@pytest.mark.parametrize("files, command, windows", [
    (("claude.cmd", "claude.exe"), "claude", True),  # npm's folder ahead of the native one: Windows starts the `.exe`
    (("claude.exe",), "claude", True),
    (("claude.exe",), "claude.exe", True),
    (("claude.cmd",), "claude", False),  # not Windows: whatever `which` finds is what starts
])
def test_a_program_that_can_start_is_accepted(monkeypatch, tmp_path, files, command, windows):
    a_path(monkeypatch, *files, windows=windows)
    started = no_start(monkeypatch)
    cfg = only("claude", command)

    assert _preflight(cfg) is None
    doctor.agent_check(cfg, tmp_path, "claude")
    assert len(started) == (1 if command == "claude" else 0)  # the login is checked for the bare name only


def test_a_missing_program_is_still_reported_as_missing(monkeypatch):
    a_path(monkeypatch)

    assert "was not found on PATH" in (_preflight(only("claude")) or "")

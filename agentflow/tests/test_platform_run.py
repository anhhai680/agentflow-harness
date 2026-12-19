"""`platform_degraded` and the missing-`sh` start refusal (issue #237, §5, C4, D25)."""

from __future__ import annotations

import json

import pytest
from test_pipeline import PIPE, begin, go, nothing_created

from agentflow import platform_compat, platform_run
from agentflow.flow import main
from agentflow.pipeline import StartRefused, start_refusal
from agentflow.platform_windows_rules import DEGRADED
from agentflow.state import Run

NO_SH = "no sh.exe found next to git; install Git for Windows"


@pytest.fixture
def pipe(flow_repo):
    flow_repo.configure(PIPE)
    return flow_repo


def no_sh(monkeypatch) -> None:
    def refuse(command):
        raise platform_compat.PlatformUnsupported(NO_SH)

    monkeypatch.setattr(platform_run, "ON_WINDOWS", True)
    monkeypatch.setattr(platform_compat, "shell_command", refuse)


def degraded_events(run) -> list[dict]:
    return [e for e in run.events.read() if e["type"] == "platform_degraded"]


def test_guarantees_names_each_degraded_name_in_order():
    assert list(platform_run.guarantees()) == list(DEGRADED)
    assert set(platform_run.guarantees().values()) == {"degraded"}


def test_a_windows_run_records_one_platform_degraded_event_before_any_step(pipe, monkeypatch):
    monkeypatch.setattr(platform_run, "ON_WINDOWS", True)
    run = begin(pipe)
    go(pipe, run)
    events = list(run.events.read())
    hits = degraded_events(run)
    assert len(hits) == 1
    assert hits[0]["by"] == "runner"
    assert set(hits[0]) == {"seq", "ts", "type", "by", "guarantees"}
    assert hits[0]["guarantees"] == platform_run.guarantees()
    started = next(e for e in events if e["type"] == "run_started")
    assert hits[0]["seq"] == started["seq"] + 1
    first_step = next(e for e in events if e["type"] == "step_started")
    assert hits[0]["seq"] < first_step["seq"]
    dumped = json.dumps(run.state)
    assert "platform_degraded" not in dumped and "guarantees" not in dumped


def test_resume_appends_no_second_event(pipe, monkeypatch):
    monkeypatch.setattr(platform_run, "ON_WINDOWS", True)
    run = begin(pipe)
    go(pipe, run)
    again = Run.load(pipe.root, run.id)
    go(pipe, again)
    assert len(degraded_events(again)) == 1


def test_a_posix_run_records_none(pipe, monkeypatch):
    monkeypatch.setattr(platform_run, "ON_WINDOWS", False)
    run = begin(pipe)
    go(pipe, run)
    assert degraded_events(run) == []


def test_a_windows_start_without_sh_is_refused_and_creates_nothing(pipe, monkeypatch):
    no_sh(monkeypatch)
    assert start_refusal(pipe.cfg, pipe.root, {"module": "demo"}) == NO_SH
    with pytest.raises(StartRefused) as refused:
        begin(pipe)
    assert refused.value.line == NO_SH
    nothing_created(pipe)


def test_a_windows_start_with_sh_is_not_refused(pipe, monkeypatch):
    monkeypatch.setattr(platform_run, "ON_WINDOWS", True)
    monkeypatch.setattr(platform_compat, "shell_command", lambda command: (["sh", "-c", command], False))
    assert start_refusal(pipe.cfg, pipe.root, {"module": "demo"}) is None


def test_the_cli_exits_2_for_run_dry_run_and_explain(pipe, monkeypatch, capsys):
    no_sh(monkeypatch)
    config = ["--config", str(pipe.cfg.path)]
    for argv in (["run", "feature", "--module", "x"], ["run", "feature", "--module", "x", "--dry-run"],
                 ["explain", "feature", "--module", "x"]):
        assert main([*argv, *config]) == 2
        captured = capsys.readouterr()
        assert NO_SH in captured.err
        assert "dry run:" not in captured.out and "explain feature" not in captured.out
    nothing_created(pipe)


def test_posix_makes_no_sh_check(pipe, monkeypatch):
    def forbidden(command):
        raise AssertionError("shell_command must not be asked on POSIX")

    monkeypatch.setattr(platform_run, "ON_WINDOWS", False)
    monkeypatch.setattr(platform_compat, "shell_command", forbidden)
    assert start_refusal(pipe.cfg, pipe.root, {"module": "demo"}) is None

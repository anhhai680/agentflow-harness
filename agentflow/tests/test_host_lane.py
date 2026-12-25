"""`host_lane`: the `host_disabled` hold (issue-156, slice A2). A run whose host's switch went off waits, holds no run
cap slot, and carries on by itself when the switch comes back."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace

import pytest

from agentflow import host_lane, integrations_run, lanes, layers, run_cap
from agentflow.governor_lane import GovernorLane
from agentflow.host_lane import HostLane
from agentflow.integrations import (
    GITLAB_KINDS,
    NO_GHE_CONNECTION_LINE,
    NO_GITLAB_CONNECTION_LINE,
    GheConnection,
    Switches,
)
from test_agent_step import DONE, KEY, run_step

ON = Switches(github=True, azure_devops=True)
GITHUB_OFF = Switches(github=False, azure_devops=True)
AZURE_OFF = Switches(github=True, azure_devops=False)


class FakeRun:
    """The corner of `Run` the hold uses: `emit`, `refresh`, `state`."""

    def __init__(self, state: dict | None = None) -> None:
        self.state = {"status": "running", **(state or {})}
        self.events: list[tuple[str, dict]] = []
        self.dir = "/nowhere"
        self.id = "fake-run"
        self.repo = "/nowhere"
        self.on_emit = None

    def emit(self, kind: str, **fields) -> None:
        self.events.append((kind, fields))
        if self.on_emit is not None:
            self.on_emit(kind)

    def refresh(self) -> dict:
        return self.state

    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.events]


class Lane(HostLane, GovernorLane):
    def __init__(self, run: FakeRun) -> None:
        self.run = run
        self.cfg = object()


@pytest.fixture
def notes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    sent: list[str] = []
    monkeypatch.setattr(host_lane, "notify_run", lambda cfg, run, message: sent.append(message))
    return sent


def sequence(monkeypatch: pytest.MonkeyPatch, *answers) -> list[int]:
    """`integrations_run.switches` answers each call from `answers` (the last one forever); an exception is raised."""
    calls: list[int] = []

    def switches() -> Switches:
        calls.append(1)
        answer = answers[min(len(calls), len(answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(integrations_run, "switches", switches)
    return calls


def test_no_hold_when_the_hosts_are_on(monkeypatch, quick, notes):
    sequence(monkeypatch, ON)
    run = FakeRun()
    assert Lane(run).hold_for_hosts("build") is True
    assert run.events == [] and notes == []


def test_hold_until_the_host_is_back(monkeypatch, quick, notes):
    calls = sequence(monkeypatch, GITHUB_OFF, GITHUB_OFF, ON)
    run = FakeRun()
    assert Lane(run).hold_for_hosts("build") is True
    assert run.kinds() == ["run_held", "run_hold_ended"]  # one hold, however many polls it took
    held = run.events[0][1]
    assert (held["key"], held["reason"], held["host"]) == ("build/host", "host_disabled", "github")
    assert isinstance(held["until"], str) and held["until"]
    assert run.events[1][1] == {"key": "build/host"}
    assert len(calls) == 3
    assert notes == ["build/host is held: This repository uses GitHub (off). Turn it on in Your settings → "
                     "Integrations.; it carries on by itself."]


def test_the_first_off_host_in_order_is_named(monkeypatch, quick, notes):
    sequence(monkeypatch, Switches(False, False), ON)
    run = FakeRun({"forge": "azure_repos", "tracker": "github"})
    assert Lane(run).hold_for_hosts("ship") is True
    assert run.events[0][1]["host"] == "github" and run.events[0][1]["key"] == "ship/host"


def test_an_azure_pair_is_held_for_azure_when_only_azure_is_off(monkeypatch, quick, notes):
    sequence(monkeypatch, AZURE_OFF, ON)
    run = FakeRun({"forge": "azure_repos", "tracker": "azure_boards"})
    assert Lane(run).hold_for_hosts("build") is True
    assert run.events[0][1]["host"] == "azure_devops"
    assert "Azure DevOps (off)" in notes[0]


def test_an_old_run_needs_github_only(monkeypatch, quick, notes):
    sequence(monkeypatch, AZURE_OFF)  # a run with no recorded pair needs GitHub, which is on
    run = FakeRun()
    assert Lane(run).hold_for_hosts("build") is True and run.events == []
    sequence(monkeypatch, GITHUB_OFF, ON)
    assert Lane(run).hold_for_hosts("build") is True
    assert run.events[0][1]["host"] == "github"


def test_a_pair_that_needs_no_github_is_not_held_by_its_switch(monkeypatch, quick, notes):
    sequence(monkeypatch, GITHUB_OFF)
    run = FakeRun({"forge": "azure_repos", "tracker": "azure_boards"})
    assert Lane(run).hold_for_hosts("build") is True and run.events == []


def test_hold_ends_on_cancel(monkeypatch, quick, notes):
    sequence(monkeypatch, GITHUB_OFF)
    run = FakeRun()
    run.on_emit = lambda kind: run.state.update(status="cancelled") if kind == "run_held" else None
    assert Lane(run).hold_for_hosts("build") is False
    assert run.kinds() == ["run_held", "run_hold_ended"]


def test_hold_ends_on_pause(monkeypatch, quick, notes):
    sequence(monkeypatch, GITHUB_OFF)
    run = FakeRun()
    run.on_emit = lambda kind: run.state.update(status="paused") if kind == "run_held" else None
    assert Lane(run).hold_for_hosts("build") is False
    assert run.kinds() == ["run_held", "run_hold_ended"]


def test_hold_fails_open_on_a_broken_user_file(monkeypatch, quick, notes):
    sequence(monkeypatch, layers.LayerError("github", "user file is not valid"))
    run = FakeRun()
    assert Lane(run).hold_for_hosts("build") is True
    assert run.events == []  # no hold began, and no runner_error


def test_a_hold_that_began_is_ended_when_the_file_breaks(monkeypatch, quick, notes):
    sequence(monkeypatch, GITHUB_OFF, layers.LayerError("github", "user file is not valid"))
    run = FakeRun()
    assert Lane(run).hold_for_hosts("build") is True
    assert run.kinds() == ["run_held", "run_hold_ended"]


def test_a_failing_emit_never_raises(monkeypatch, quick, notes):
    sequence(monkeypatch, GITHUB_OFF)
    run = FakeRun()

    def boom(kind, **fields):
        raise OSError("disk full")

    run.emit = boom
    assert Lane(run).hold_for_hosts("build") is True


# --- the call sites, through a real executor


def off_then_on(monkeypatch, polls: int = 2) -> list[int]:
    return sequence(monkeypatch, *([GITHUB_OFF] * polls + [ON]))


def test_hold_takes_no_run_cap_slot(flow_repo, quick, monkeypatch, notes):
    flow_repo.new_run()
    flow_repo.script({KEY: [{"result": DONE}]})
    entered: list[tuple[str, int]] = []
    real = run_cap.working

    @contextmanager
    def spy(*args, **kwargs):
        entered.append((args[0], len(flow_repo.events(flow_repo.run, "run_hold_ended"))))
        with real(*args, **kwargs) as go_on:
            yield go_on

    monkeypatch.setattr(run_cap, "working", spy)
    off_then_on(monkeypatch)
    assert run_step(flow_repo) == "done"
    (held,) = flow_repo.events(flow_repo.run, "run_held")
    assert held["reason"] == "host_disabled" and held["key"] == "build/host"
    assert entered and all(ended == 1 for _, ended in entered)  # the cap was first asked for after the hold ended


def test_a_paused_run_stops_at_the_step_without_a_call(flow_repo, quick, monkeypatch, notes):
    flow_repo.new_run()
    flow_repo.script({KEY: [{"result": DONE}]})
    sequence(monkeypatch, GITHUB_OFF)
    run = flow_repo.run
    real_sleep = GovernorLane._governor_sleep

    def pause_then_sleep(self) -> bool:
        run.emit("run_paused", by="test")  # a human pauses the run while it is held
        return real_sleep(self)

    monkeypatch.setattr(GovernorLane, "_governor_sleep", pause_then_sleep)
    assert run_step(flow_repo) == "stopped"
    assert flow_repo.calls() == []
    assert [e["key"] for e in flow_repo.events(run, "run_hold_ended")] == ["build/host"]


@pytest.mark.parametrize("kind", ["agent", "gate", "finish", "ci"])
def test_dispatch_holds_before_the_handler(flow_repo, monkeypatch, kind):
    from agentflow.config import Step

    flow_repo.new_run()
    executor = flow_repo.executor()
    handled: list[str] = []
    for name in ("_run_agent", "_run_gate_step", "run_finish", "run_ci"):
        monkeypatch.setattr(lanes.Executor, name, lambda self, *a, _n=name: handled.append(_n) or "done")
    asked: list[str] = []
    monkeypatch.setattr(lanes.Executor, "hold_for_hosts", lambda self, phase: asked.append(phase) or False)
    cfg_phase = next(iter(executor.cfg.phases.values()))
    step = Step(id="x", type=kind)
    assert executor._dispatch(cfg_phase, step, f"{cfg_phase.name}/x") == ("stopped", False)
    assert handled == [] and asked == [cfg_phase.name]


def test_dispatch_does_not_hold_a_checkpoint(flow_repo, monkeypatch):
    from agentflow.config import Step

    flow_repo.new_run()
    executor = flow_repo.executor()
    monkeypatch.setattr(lanes.Executor, "hold_for_hosts", lambda self, phase: pytest.fail("a checkpoint needs no host"))
    monkeypatch.setattr(lanes.Executor, "_run_checkpoint", lambda self, *a: "done")
    phase = next(iter(executor.cfg.phases.values()))
    assert executor._dispatch(phase, Step(id="x", type="checkpoint"), f"{phase.name}/x") == ("done", True)


def test_a_new_run_waits_before_its_triage(flow_repo, quick, monkeypatch, notes):
    from test_pipeline import begin, go

    flow_repo.configure({"route": {"mode": "observe"}})
    triaged: list[int] = []
    monkeypatch.setattr(lanes.Executor, "size_route",
                        lambda self, first: triaged.append(len(self.run.events.read())) or "stopped")
    run = begin(flow_repo)
    sequence(monkeypatch, GITHUB_OFF, ON)
    go(flow_repo, run)
    log = run.events.read()
    (held,) = [e for e in log if e["type"] == "run_held"]
    (ended,) = [e for e in log if e["type"] == "run_hold_ended"]
    assert held["key"] == "define/host" and held["reason"] == "host_disabled"
    assert len(triaged) == 1 and triaged[0] >= ended["seq"]


def test_the_reducer_keeps_the_host_of_a_hold(flow_repo, monkeypatch):
    flow_repo.new_run()
    flow_repo.run.emit("run_held", key="build/host", reason="host_disabled", until="2026-01-01T00:00:00+00:00",
                       host="github")
    assert flow_repo.run.state["hold"] == {"key": "build/host", "reason": "host_disabled",
                                           "until": "2026-01-01T00:00:00+00:00", "host": "github"}
    flow_repo.run.emit("run_hold_ended", key="build/host")
    assert flow_repo.run.state["hold"] is None


def test_the_reducer_keeps_the_cause(flow_repo, monkeypatch):
    flow_repo.new_run()
    flow_repo.run.emit("run_held", key="build/host", reason="host_disabled", until="2026-01-01T00:00:00+00:00",
                       host="github_enterprise", cause="no_connection")
    assert flow_repo.run.state["hold"] == {"key": "build/host", "reason": "host_disabled",
                                           "until": "2026-01-01T00:00:00+00:00", "host": "github_enterprise",
                                           "cause": "no_connection"}
    flow_repo.run.emit("run_hold_ended", key="build/host")
    flow_repo.run.emit("run_held", key="build/host", reason="host_disabled", until="2026-01-01T00:00:00+00:00",
                       host="github")
    assert "cause" not in flow_repo.run.state["hold"]


# --- GitHub Enterprise: a connection must match (C4)

ON3 = Switches(True, True, True)
GHE_PAIR = {"forge": "github_enterprise", "tracker": "github_enterprise"}
CONN = GheConnection(index=0, hostname="ghe.example.com", organization="acme", token="keychain", git_auth="token")


def connections(monkeypatch: pytest.MonkeyPatch, *answers) -> list[int]:
    """`integrations_run.ghe_connection_for` answers each call from `answers` (the last one forever)."""
    calls: list[int] = []

    def lookup(repo, cfg):
        calls.append(1)
        answer = answers[min(len(calls), len(answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(integrations_run, "ghe_connection_for", lookup)
    return calls


def test_a_ghe_run_is_held_without_a_connection(monkeypatch, quick, notes):
    sequence(monkeypatch, ON3)
    connections(monkeypatch, None, None, CONN)
    run = FakeRun(GHE_PAIR)
    assert Lane(run).hold_for_hosts("build") is True
    assert run.kinds() == ["run_held", "run_hold_ended"]
    held = {k: v for k, v in run.events[0][1].items() if k != "until"}
    assert held == {"key": "build/host", "reason": "host_disabled", "host": "github_enterprise",
                    "cause": "no_connection"}
    assert notes == [f"build/host is held: {NO_GHE_CONNECTION_LINE}; it carries on by itself."]


def test_a_ghe_switch_off_hold_has_no_cause(monkeypatch, quick, notes):
    sequence(monkeypatch, Switches(True, True, False), ON3)
    connections(monkeypatch, CONN)
    run = FakeRun(GHE_PAIR)
    assert Lane(run).hold_for_hosts("build") is True
    assert set(run.events[0][1]) == {"key", "reason", "host", "until"}
    assert run.events[0][1]["host"] == "github_enterprise"


def test_cause_changes_keep_one_hold(monkeypatch, quick, notes):
    sequence(monkeypatch, ON3, Switches(True, True, False), ON3)
    connections(monkeypatch, None, CONN)
    run = FakeRun(GHE_PAIR)
    assert Lane(run).hold_for_hosts("build") is True
    assert run.kinds() == ["run_held", "run_hold_ended"]  # no_connection, then switch off, then on with a connection


def test_a_connection_lookup_error_fails_open(monkeypatch, quick, notes):
    sequence(monkeypatch, ON3)
    connections(monkeypatch, layers.LayerError("github_enterprise", "user file is not valid"))
    run = FakeRun(GHE_PAIR)
    assert Lane(run).hold_for_hosts("build") is True
    assert run.events == []


def test_a_pair_without_ghe_never_asks_for_a_connection(monkeypatch, quick, notes):
    sequence(monkeypatch, ON3)
    connections(monkeypatch, AssertionError("no GHE connection is needed"))
    run = FakeRun()
    assert Lane(run).hold_for_hosts("build") is True and run.events == []


# --- GitLab: the switch of the run's own kind, and a connection that matches (issue-280, Design §8)

GITLAB_ALL_ON = Switches(True, True, True, True, True)


def gitlab_connections(monkeypatch: pytest.MonkeyPatch, *answers) -> list[int]:
    """`integrations_run.gitlab_connection_for` answers each call from `answers` (the last one forever)."""
    calls: list[int] = []

    def lookup(repo, cfg):
        calls.append(1)
        return answers[min(len(calls), len(answers)) - 1]

    monkeypatch.setattr(integrations_run, "gitlab_connection_for", lookup)
    return calls


@pytest.mark.parametrize("kind", GITLAB_KINDS)
def test_a_gitlab_run_is_held_while_the_switch_is_off(kind, monkeypatch, quick, notes):
    sequence(monkeypatch, replace(GITLAB_ALL_ON, **{kind: False}), GITLAB_ALL_ON)
    gitlab_connections(monkeypatch, object())
    run = FakeRun({"forge": kind, "tracker": kind})
    assert Lane(run).hold_for_hosts("build") is True
    assert run.kinds() == ["run_held", "run_hold_ended"]
    held = {k: v for k, v in run.events[0][1].items() if k != "until"}
    assert held == {"key": "build/host", "reason": "host_disabled", "host": kind}


@pytest.mark.parametrize("kind", GITLAB_KINDS)
def test_a_gitlab_run_is_held_without_a_connection(kind, monkeypatch, quick, notes):
    sequence(monkeypatch, GITLAB_ALL_ON)
    asked = gitlab_connections(monkeypatch, None, None, object())
    run = FakeRun({"forge": kind, "tracker": kind})
    assert Lane(run).hold_for_hosts("build") is True
    assert run.kinds() == ["run_held", "run_hold_ended"] and len(asked) == 3
    held = {k: v for k, v in run.events[0][1].items() if k != "until"}
    assert held == {"key": "build/host", "reason": "host_disabled", "host": kind, "cause": "no_connection"}
    assert notes == [f"build/host is held: {NO_GITLAB_CONNECTION_LINE[kind]}; it carries on by itself."]

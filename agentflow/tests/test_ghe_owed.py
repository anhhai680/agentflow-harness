"""Writes owed to GitHub Enterprise (github-enterprise-e2, task 6, D26 and D11): a run on a GitHub Enterprise forge whose
switch is off, or whose `origin` no connection serves, owes its claim release instead of pushing; the sweep does it
once the switch is on and a connection matches, and waits (no attempt, no `host_write_failed`) while neither is."""

from __future__ import annotations

import dataclasses

import pytest
import test_integrations_run
from test_git_auth import GH_SENTINEL
from test_git_auth_ghe import GHE_ORIGIN, write_ghe_user
from test_integrations_run import calls, github, kinds, owing

from agentflow import claim_sync, claims, config_trust, integrations, integrations_run, run_control
from agentflow.integrations import GITHUB_ONLY, Hosts, Switches
from agentflow.pipeline import RunOptions, start

# The fixtures of whole runs against a bare `origin` and the fake `gh`, bound by assignment so pytest finds them here.
cflow = test_integrations_run.cflow
gh = test_integrations_run.gh

GHE_PAIR = Hosts("github_enterprise", "github_enterprise")
OTHER_OWNER = "https://github.contoso.com/elsewhere/app.git"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    monkeypatch.setenv("MY_GHE", GH_SENTINEL)
    integrations_run._ORIGINS.clear()


@pytest.fixture
def git_argv(monkeypatch):
    """Every argv `claims` ran against a repository, recorded and then run for real."""
    seen: list[tuple] = []
    real = claims._run

    def record(repo, *args, **kwargs):
        seen.append(args)
        return real(repo, *args, **kwargs)

    monkeypatch.setattr(claims, "_run", record)
    return seen


def on_ghe(monkeypatch) -> None:
    """Every run reads as one that began on a GitHub Enterprise forge."""
    monkeypatch.setattr(config_trust, "run_hosts", lambda run: GHE_PAIR)


def ghe_cfg(cfg, *, enabled: bool):
    return dataclasses.replace(cfg, hosts=GHE_PAIR,
                               switches=Switches(github=False, azure_devops=False, github_enterprise=enabled))


def cancelled(cflow, monkeypatch, git_argv, *, enabled: bool):
    """A backlog run on item `b`, cancelled on a GitHub Enterprise pair: `(cfg, root, run)`. `git_argv` is emptied
    once the run exists, so it holds only what the cancel ran."""
    on_ghe(monkeypatch)
    cfg, root = cflow.cfg, cflow.repo.root
    run = start(cfg, root, "feature", {"module": "b"}, RunOptions())
    git_argv.clear()
    run_control.cancel(run, "me", cfg=ghe_cfg(cfg, enabled=enabled), grace_s=0)
    return cfg, root, run


def pending(run) -> list[dict]:
    return [e for e in run.events.read() if e["type"] == "host_write_pending"]


def reached_origin(argv: list[tuple]) -> bool:
    """A recorded `claims` git call that talks to `origin`."""
    return any(word in args for args in argv for word in ("push", "fetch", "ls-remote"))


def test_cancel_with_ghe_off_owes_the_claim_release(cflow, monkeypatch, git_argv):
    cfg, root, run = cancelled(cflow, monkeypatch, git_argv, enabled=False)
    [event] = pending(run)
    assert (event["host"], event["what"], event["target"], event["reason"]) == (
        "github_enterprise", "claim_release", "b", "cancelled")
    assert not reached_origin(git_argv)  # nothing reached `origin`, though `claims.read` below does
    assert run.refresh()["claim"]["released"] is False
    claim_sync.release_run(ghe_cfg(cfg, enabled=False), run, "cancelled")  # a second pass owes nothing new
    assert len(pending(run)) == 1 and not reached_origin(git_argv)
    assert claims.read(cfg, root, "b") is not None  # still on `origin`


def test_cancel_with_no_connection_owes_the_claim_release(cflow, monkeypatch, git_argv):
    """D11: the switch is on, but `origin` names an owner no connection has."""
    write_ghe_user()
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: OTHER_OWNER)
    cfg, root, run = cancelled(cflow, monkeypatch, git_argv, enabled=True)
    assert [(e["host"], e["what"]) for e in pending(run)] == [("github_enterprise", "claim_release")]
    assert not reached_origin(git_argv)
    assert claims.read(cfg, root, "b") is not None


def test_sweep_does_the_owed_write_once_ghe_is_on_with_a_connection(cflow, monkeypatch, git_argv):
    cfg, root, run = cancelled(cflow, monkeypatch, git_argv, enabled=False)
    write_ghe_user()  # the switch is on and a connection serves `origin`
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: GHE_ORIGIN)
    assert integrations_run.settle_pending(cfg, root) == 1
    assert kinds(run, "host_write_done") == [("host_write_done", "claim_release", "b")]
    [done] = [e for e in run.events.read() if e["type"] == "host_write_done"]
    assert done["host"] == "github_enterprise"
    assert claims.read(cfg, root, "b") is None
    assert run.refresh()["claim"]["released"] is True
    assert integrations.pending(run.events.read()) == []


def test_sweep_waits_while_no_connection_matches(cflow, monkeypatch, git_argv):
    cfg, root, run = cancelled(cflow, monkeypatch, git_argv, enabled=False)
    write_ghe_user()  # the switch is on, but `origin` names an owner no connection has
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: OTHER_OWNER)
    git_argv.clear()
    assert integrations_run.settle_pending(cfg, root) == 0
    assert not [e for e in run.events.read() if e["type"] == "host_write_failed"]
    assert not reached_origin(git_argv)  # no attempt
    assert [(e["host"], e["what"]) for e in integrations.pending(run.events.read())] == [
        ("github_enterprise", "claim_release")]
    assert claims.read(cfg, root, "b") is not None


def test_ghe_off_reads_the_runs_pair_and_the_switch(cflow, monkeypatch):
    cfg, root = cflow.cfg, cflow.repo.root
    run = start(cfg, root, "feature", {"module": "b"}, RunOptions())
    assert integrations_run.ghe_off(ghe_cfg(cfg, enabled=False), root, run) is False  # a github.com run: never GHE's
    on_ghe(monkeypatch)
    assert integrations_run.ghe_off(ghe_cfg(cfg, enabled=False), root, run) is True
    assert integrations_run.ghe_off(dataclasses.replace(cfg, hosts=GITHUB_ONLY), root) is False


def test_release_merged_pushes_nothing_while_ghe_is_off(cflow, monkeypatch, git_argv):
    cfg, root, run = cancelled(cflow, monkeypatch, git_argv, enabled=False)
    git_argv.clear()
    assert claim_sync.release_merged(ghe_cfg(cfg, enabled=False), root) == []
    assert not reached_origin(git_argv)
    assert claims.read(cfg, root, "b") is not None


def test_github_com_owed_writes_unchanged(cflow, gh):
    cfg, root, run = owing(cflow)
    assert [(e["host"], e["what"]) for e in pending(run)] == [
        ("github", "claim_release"), ("github", "issue_label_remove")]
    assert calls(gh) == []
    github(True)
    assert integrations_run.settle_pending(cfg, root) == 2

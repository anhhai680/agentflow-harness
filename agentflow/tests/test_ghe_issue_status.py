"""Issue status on GitHub Enterprise (github-enterprise-e3, task 2): a run on a GHE tracker whose switch is off, or whose
`origin` no connection serves, owes its in-progress label removal; the sweep takes the label off through the GHE host once
a connection matches; and a GHE run whose config cannot be loaded sends nothing."""

from __future__ import annotations

import json

import pytest
import test_integrations_run
from test_git_auth import GH_SENTINEL
from test_git_auth_ghe import GHE_ORIGIN, write_ghe_user
from test_ghe_owed import OTHER_OWNER, ghe_cfg, on_ghe, pending
from test_integrations_run import calls, github, github_off, removes

from agentflow import integrations_run, issue_status, run_control
from agentflow.pipeline import RunOptions, start

cflow = test_integrations_run.cflow
gh = test_integrations_run.gh

LABEL = "agentflow:in-progress"
PR_URL = "https://github.contoso.com/fabrikam/app/pull/1"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    monkeypatch.delenv("GH_HOST", raising=False)
    monkeypatch.setenv("MY_GHE", GH_SENTINEL)
    integrations_run._ORIGINS.clear()


def begin(cflow, gh, env_log):
    """A backlog run on item `b` from issue 7. Its mark went through the github.com config, so the gh log is emptied."""
    run = start(cflow.cfg, cflow.repo.root, "feature", {"module": "b", "issue": "7"}, RunOptions())
    gh.unlink(missing_ok=True)
    env_log.unlink(missing_ok=True)
    return run


def env_rows(env_log) -> list[dict]:
    if not env_log.exists():
        return []
    return [json.loads(line) for line in env_log.read_text(encoding="utf-8").splitlines() if line]


@pytest.fixture
def env_log(tmp_path, monkeypatch):
    path = tmp_path / "gh-env.log"
    monkeypatch.setenv("FAKE_GH_ENV_LOG", str(path))
    return path


def owed_label(run) -> list[dict]:
    return [e for e in pending(run) if e["what"] == "issue_label_remove"]


def cancel_off(cflow, gh, env_log, monkeypatch, *, enabled: bool):
    on_ghe(monkeypatch)
    run = begin(cflow, gh, env_log)
    run_control.cancel(run, "me", cfg=ghe_cfg(cflow.cfg, enabled=enabled), grace_s=0)
    return run


def test_cancel_with_ghe_off_owes_the_label_removal(cflow, gh, env_log, monkeypatch):
    run = cancel_off(cflow, gh, env_log, monkeypatch, enabled=False)
    assert [(e["host"], e["what"], e["target"]) for e in owed_label(run)] == [
        ("github_enterprise", "issue_label_remove", "7")]
    assert owed_label(run)[0]["label"] == LABEL
    types = [e["type"] for e in run.events.read()]
    assert "issue_status_failed" not in types and "issue_released" not in types
    assert calls(gh) == [] and env_rows(env_log) == []


def test_cancel_with_no_connection_owes_the_label_removal(cflow, gh, env_log, monkeypatch):
    """D11: the switch is on, but `origin` names an owner no connection has."""
    write_ghe_user()
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: OTHER_OWNER)
    run = cancel_off(cflow, gh, env_log, monkeypatch, enabled=True)
    assert [(e["host"], e["what"], e["target"]) for e in owed_label(run)] == [
        ("github_enterprise", "issue_label_remove", "7")]
    assert owed_label(run)[0]["label"] == LABEL
    types = [e["type"] for e in run.events.read()]
    assert "issue_status_failed" not in types and "issue_released" not in types
    assert calls(gh) == [] and env_rows(env_log) == []


def test_sweep_removes_the_label_through_the_ghe_host(cflow, gh, env_log, monkeypatch):
    run = cancel_off(cflow, gh, env_log, monkeypatch, enabled=False)
    write_ghe_user()
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: GHE_ORIGIN)
    assert integrations_run.settle_pending(cflow.cfg, cflow.repo.root) == 2  # the claim and the label
    assert removes(gh) == [["issue", "edit", "7", "--remove-label", LABEL]]
    rows = env_rows(env_log)
    assert rows and {row["GH_HOST"] for row in rows} == {"github.contoso.com"}
    done = [e for e in run.events.read() if e["type"] == "host_write_done" and e["what"] == "issue_label_remove"]
    assert [(e["host"], e["target"]) for e in done] == [("github_enterprise", "7")]
    assert len([e for e in run.events.read() if e["type"] == "issue_released"]) == 1


def test_sweep_waits_for_a_connection_before_removing_the_label(cflow, gh, env_log, monkeypatch):
    run = cancel_off(cflow, gh, env_log, monkeypatch, enabled=False)
    write_ghe_user()
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: OTHER_OWNER)
    assert integrations_run.settle_pending(cflow.cfg, cflow.repo.root) == 0
    assert not [e for e in run.events.read() if e["type"] == "host_write_failed"]
    assert calls(gh) == [] and env_rows(env_log) == []
    assert len(owed_label(run)) == 1


def test_no_config_on_a_ghe_run_runs_no_gh(cflow, gh, env_log, monkeypatch):
    on_ghe(monkeypatch)
    run = begin(cflow, gh, env_log)
    run.emit("pr_opened", url=PR_URL, key="ship/finish")
    issue_status.link(run, None)
    failed = [e for e in run.events.read() if e["type"] == "issue_status_failed"]
    assert [(e["action"], e["error"]) for e in failed] == [("link", issue_status.GHE_NO_CONFIG_LINE)]
    run.emit("run_cancelled")
    issue_status.release(run, None)
    assert [(e["host"], e["target"]) for e in owed_label(run)] == [("github_enterprise", "7")]
    assert calls(gh) == [] and env_rows(env_log) == []


def test_github_com_label_owed_is_unchanged(cflow, gh, env_log):
    run = begin(cflow, gh, env_log)
    run_control.cancel(run, "me", cfg=github_off(cflow.cfg), grace_s=0)
    assert [(e["host"], e["what"], e["target"]) for e in owed_label(run)] == [("github", "issue_label_remove", "7")]
    assert calls(gh) == []
    github(True)
    assert integrations_run.settle_pending(cflow.cfg, cflow.repo.root) == 2
    assert removes(gh) == [["issue", "edit", "7", "--remove-label", LABEL]]
    rows = env_rows(env_log)
    assert rows and {row["GH_HOST"] for row in rows} == {""}

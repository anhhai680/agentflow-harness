"""A run on a GitHub Enterprise `origin` (github-enterprise-e2, task 5, C10): `run_started` names the host and the
source of the git token (never a token), and a run whose `origin` has moved to another host is refused on resume."""

from __future__ import annotations

import json

import pytest
from test_git_auth import GH_ORIGIN, GH_SENTINEL, write_gh_user
from test_git_auth_ghe import GHE_ORIGIN, write_ghe_user

from agentflow import config_trust, flow, ghe_auth, integrations_run
from agentflow.config_trust import GHE_HOST_MOVED, ConfigUntrusted
from agentflow.integrations import Hosts
from agentflow.pipeline import RunOptions, start
from agentflow.state import Run, runs_root

PARAMS = {"module": "demo"}
OTHER_ORIGIN = "https://github.other.com/fabrikam/app.git"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("GIT_CONFIG_COUNT", "AGENTFLOW_TESTING", "AGENTFLOW_GHE_GIT_BASE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MY_GHE", GH_SENTINEL)
    integrations_run._ORIGINS.clear()


@pytest.fixture
def token_reads(monkeypatch):
    """A recorder for `ghe_auth.token`: nothing at run start may ask for a token."""
    asked: list[object] = []

    def token(conn):
        asked.append(conn)
        return GH_SENTINEL

    monkeypatch.setattr(ghe_auth, "token", token)
    return asked


def at_origin(monkeypatch, url: str) -> None:
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: url)


def started_event(flow_repo, run) -> dict:
    [event] = flow_repo.events(run, "run_started")
    return event


def begin(flow_repo, monkeypatch, url: str = GHE_ORIGIN) -> Run:
    """A run started with `url` as `origin`; the config is loaded after the origin is set, so its hosts follow it."""
    at_origin(monkeypatch, url)
    cfg = flow_repo.configure()
    return start(cfg, flow_repo.root, "feature", PARAMS, RunOptions())


@pytest.mark.parametrize(("token", "recorded"), [("env:MY_GHE", "env"), ("keychain", "keychain"),
                                                 ("credential_manager", "credential_manager")])
def test_run_started_records_ghe_host_and_source(flow_repo, monkeypatch, token_reads, token, recorded):
    if token == "credential_manager":
        write_ghe_user(token="keychain", git_auth="credential_manager")
    else:
        write_ghe_user(token=token)
    run = begin(flow_repo, monkeypatch)
    event = started_event(flow_repo, run)
    assert event["ghe_host"] == "github.contoso.com"
    assert event["ghe_git_auth"] == recorded
    assert run.state["ghe_host"] == "github.contoso.com"
    assert token_reads == []
    assert GH_SENTINEL not in json.dumps(event)


def test_run_started_has_no_ghe_keys_on_github_com(flow_repo, monkeypatch, token_reads):
    write_gh_user("env:MY_GH")
    run = begin(flow_repo, monkeypatch, GH_ORIGIN)
    event = started_event(flow_repo, run)
    assert "ghe_host" not in event
    assert "ghe_git_auth" not in event
    assert "ghe_host" not in run.state


def test_ssh_ghe_origin_records_host_only(flow_repo, monkeypatch, token_reads):
    write_ghe_user()
    run = begin(flow_repo, monkeypatch, "git@github.contoso.com:fabrikam/app.git")
    event = started_event(flow_repo, run)
    assert event["ghe_host"] == "github.contoso.com"
    assert "ghe_git_auth" not in event


def test_resume_with_origin_on_another_host_is_refused(flow_repo, monkeypatch):
    write_ghe_user(extra=[("github.other.com", "fabrikam", "env:MY_GHE", "token")])
    run = begin(flow_repo, monkeypatch)
    line = GHE_HOST_MOVED.format(run=run.id, host="github.contoso.com")
    at_origin(monkeypatch, OTHER_ORIGIN)
    cfg = flow_repo.configure()
    assert cfg.hosts == Hosts("github_enterprise", "github_enterprise")  # the other host is a configured connection
    with pytest.raises(ConfigUntrusted) as refused:
        config_trust.pin_hosts(run, cfg)
    assert str(refused.value) == line


def test_resume_prints_the_refusal(flow_repo, monkeypatch, capsys):
    write_ghe_user(extra=[("github.other.com", "fabrikam", "env:MY_GHE", "token")])
    run = begin(flow_repo, monkeypatch)
    line = GHE_HOST_MOVED.format(run=run.id, host="github.contoso.com")
    at_origin(monkeypatch, OTHER_ORIGIN)
    cfg = flow_repo.configure()
    code = flow.main(["-C", str(flow_repo.root), "resume", run.id, "--config", str(cfg.path)])
    captured = capsys.readouterr()
    assert code != 0
    assert line in captured.err + captured.out
    assert Run.load(flow_repo.root, run.id).state["status"] == "running"  # nothing ran


def test_resume_on_the_same_host_is_allowed(flow_repo, monkeypatch):
    write_ghe_user()
    run = begin(flow_repo, monkeypatch)
    pinned = config_trust.pin_hosts(run, flow_repo.configure())
    assert pinned.hosts == Hosts("github_enterprise", "github_enterprise")
    assert config_trust.ghe_host_moved(run) is None


def test_a_user_file_that_cannot_be_read_fails_closed(flow_repo, monkeypatch):
    write_ghe_user()
    run = begin(flow_repo, monkeypatch)
    from conftest import user_config_file

    user_config_file().write_text("- not a mapping\n", encoding="utf-8")
    line = config_trust.ghe_host_moved(run)
    assert line is not None
    assert "must hold a mapping at the top level" in line
    with pytest.raises(ConfigUntrusted, match="must hold a mapping"):
        config_trust.pin_hosts(run, flow_repo.cfg)


def test_a_run_without_a_ghe_host_is_never_moved(flow_repo, monkeypatch):
    write_gh_user("env:MY_GH")
    run = begin(flow_repo, monkeypatch, GH_ORIGIN)
    at_origin(monkeypatch, OTHER_ORIGIN)
    assert config_trust.ghe_host_moved(run) is None


def test_config_trust_run_hosts_accepts_ghe(flow_repo, monkeypatch):
    write_ghe_user()
    run = begin(flow_repo, monkeypatch)
    assert config_trust.run_hosts(run) == Hosts("github_enterprise", "github_enterprise")


def test_an_unknown_host_fact_is_refused_and_creates_nothing(repo, cfg):
    Run.create(cfg, repo, "feature", PARAMS)
    before = sorted(p.name for p in runs_root(repo).iterdir())
    with pytest.raises(ValueError, match="not a host fact: forge"):  # it would overwrite an event field
        Run.create(cfg, repo, "feature", PARAMS, host_facts={"forge": "github"})
    assert sorted(p.name for p in runs_root(repo).iterdir()) == before

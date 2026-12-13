"""GitHub Enterprise in `integrations_run` (github-enterprise-e1, Task 4): the hosts its connections name, the
connection that serves a repository, the parked line, and the D15 start refusal while no GHE forge exists."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from conftest import run_git, user_config_file

from agentflow import forge, integrations_run
from agentflow.config import load_config
from agentflow.flow import main
from agentflow.integrations import (
    GITHUB_ONLY,
    NO_GHE_CONNECTION_LINE,
    PARKED_LINE,
    GheConnection,
    Hosts,
    Parked,
)
from agentflow.pipeline import start_refusal
from agentflow.state import runs_root

GHE_URL = "https://github.contoso.com/fabrikam/app.git"
CONNECTION = {"hostname": "github.contoso.com", "organization": "fabrikam", "token": "keychain"}


@pytest.fixture(autouse=True)
def fresh_origins():
    integrations_run._ORIGINS.clear()  # the repository's origin is read once per process
    yield
    integrations_run._ORIGINS.clear()


def write_user(*, enabled: bool = True, connections: list | None = None) -> None:
    block: dict = {"enabled": enabled}
    if connections is not None:
        block["connections"] = connections
    user_config_file().write_text(yaml.safe_dump({"github_enterprise": block}), encoding="utf-8")


def ghe_repo(repo: Path, url: str = GHE_URL) -> Path:
    run_git(repo, "remote", "add", "origin", url)
    return repo


def cfg_of(repo: Path):
    return load_config(repo / ".agentflow" / "config.yaml")


def test_enterprise_hosts_whatever_the_switch():
    write_user(enabled=False, connections=[CONNECTION, {"hostname": "not a host", "organization": "x",
                                                         "token": "keychain"}])
    assert integrations_run.enterprise_hosts() == frozenset({"github.contoso.com"})


def test_enterprise_hosts_is_empty_with_no_user_file():
    assert integrations_run.enterprise_hosts() == frozenset()


def test_resolve_ghe_origin(pack_repo_python):
    ghe_repo(pack_repo_python)
    assert integrations_run.resolve(pack_repo_python, "auto", "auto") == Hosts("github", "github")  # no connection
    write_user(connections=[CONNECTION])
    assert integrations_run.resolve(pack_repo_python, "auto", "auto") == Hosts("github_enterprise", "github_enterprise")


def test_ghe_connection_for(pack_repo_python):
    ghe_repo(pack_repo_python)
    write_user(connections=[CONNECTION])
    found = integrations_run.ghe_connection_for(pack_repo_python, cfg_of(pack_repo_python))
    assert found == GheConnection(0, "github.contoso.com", "fabrikam", "keychain", "token")


def test_ghe_connection_for_another_owner_is_none(pack_repo_python):
    ghe_repo(pack_repo_python, "https://github.contoso.com/other/app.git")
    write_user(connections=[CONNECTION])
    assert integrations_run.ghe_connection_for(pack_repo_python, cfg_of(pack_repo_python)) is None


def test_ghe_connection_for_a_github_pair_is_none(pack_repo_python):
    ghe_repo(pack_repo_python, "https://github.com/fabrikam/app.git")
    write_user(connections=[CONNECTION])
    cfg = cfg_of(pack_repo_python)
    assert cfg.hosts == GITHUB_ONLY
    assert integrations_run.ghe_connection_for(pack_repo_python, cfg) is None


def test_parked_ghe(pack_repo_python):
    ghe_repo(pack_repo_python)
    write_user(enabled=False, connections=[CONNECTION])
    cfg = cfg_of(pack_repo_python)
    assert cfg.hosts.forge == "github_enterprise"
    assert integrations_run.parked(cfg, pack_repo_python) == Parked("github_enterprise", PARKED_LINE["github_enterprise"])
    write_user(enabled=True, connections=[{**CONNECTION, "organization": "other"}])
    assert integrations_run.parked(cfg, pack_repo_python) == Parked("github_enterprise", NO_GHE_CONNECTION_LINE)
    write_user(enabled=True, connections=[CONNECTION])
    assert integrations_run.parked(cfg, pack_repo_python) is None


def test_start_refusal_ghe(pack_repo_python):
    ghe_repo(pack_repo_python)
    write_user(enabled=True, connections=[CONNECTION])
    cfg = cfg_of(pack_repo_python)
    assert start_refusal(cfg, pack_repo_python, {"module": "demo"}) == forge.GHE_NOT_SHIPPED_LINE
    write_user(enabled=False, connections=[CONNECTION])
    assert start_refusal(cfg, pack_repo_python, {"module": "demo"}) == PARKED_LINE["github_enterprise"]


def test_start_refusal_is_none_for_a_github_com_repository(pack_repo_python):
    ghe_repo(pack_repo_python, "https://github.com/fabrikam/app.git")
    write_user(enabled=True, connections=[CONNECTION])
    assert start_refusal(cfg_of(pack_repo_python), pack_repo_python, {"module": "demo"}) is None


def test_run_dry_run_is_refused_on_ghe(pack_repo_python, capsys, monkeypatch):
    monkeypatch.chdir(pack_repo_python)  # the CLI reads `origin` of the repository it starts in
    ghe_repo(pack_repo_python)
    write_user(enabled=True, connections=[CONNECTION])
    config = str(pack_repo_python / ".agentflow" / "config.yaml")
    assert main(["run", "feature", "--module", "demo", "--dry-run", "--config", config]) == 2
    captured = capsys.readouterr()
    assert forge.GHE_NOT_SHIPPED_LINE in captured.err
    assert "dry run:" not in captured.out
    root = runs_root(pack_repo_python)
    assert not root.exists() or not [p for p in root.iterdir() if p.is_dir()]


def test_a_bad_ghe_switch_does_not_break_config_load(pack_repo_python):
    from agentflow.config_validate import validate

    ghe_repo(pack_repo_python)
    user_config_file().write_text("github_enterprise:\n  enabled: 'yes'\n  connections:\n"
                                  "    - {hostname: github.contoso.com, organization: fabrikam, token: keychain}\n",
                                  encoding="utf-8")
    cfg = cfg_of(pack_repo_python)  # does not raise
    assert cfg.hosts == GITHUB_ONLY  # the user file is refused, so the pair falls back to A1's
    assert cfg.switches.github_enterprise is False  # and the loaded switch to its default
    assert any(i.level == "error" and i.path == "github_enterprise.enabled"
               for i in validate(cfg, pack_repo_python))

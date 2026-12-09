"""`integrations_run.py`: the user file's switches, `origin` resolution, the matching connection and the parked verdict."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml
from conftest import run_git, user_config_file

from agentflow import integrations_run, layers
from agentflow.config import load_config
from agentflow.integrations import (
    DEFAULT_SWITCHES,
    GITHUB_ONLY,
    NO_CONNECTION_LINE,
    PARKED_LINE,
    Hosts,
    Parked,
    Switches,
)

AZURE_URL = "https://dev.azure.com/contoso/Fabrikam/_git/r"


def write_user(text: str) -> Path:
    path = user_config_file()
    path.write_text(text, encoding="utf-8")
    return path


def git_repo(root: Path, origin: str | None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    run_git(root, "init", "-q", "-b", "main")
    if origin is not None:
        run_git(root, "remote", "add", "origin", origin)
    return root


def configure(repo: Path, **blocks: dict) -> Path:
    """The `python` fixture pack's config with `blocks` (top-level keys, replacing whole) written over it."""
    path = repo / ".agentflow" / "config.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data.update(blocks)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_switches_reads_the_file_each_call():
    write_user("github:\n  enabled: true\nazure_devops:\n  enabled: false\n")
    assert integrations_run.switches() == Switches(True, False)
    write_user("azure_devops:\n  enabled: true\n")
    assert integrations_run.switches() == Switches(True, True)


def test_switches_defaults_with_no_user_file():
    assert integrations_run.switches() == DEFAULT_SWITCHES


def test_switches_raises_on_a_broken_file():
    write_user("github: [unclosed\n")
    with pytest.raises(layers.LayerError):
        integrations_run.switches()
    write_user("github:\n  enabled: maybe\n")
    with pytest.raises(layers.LayerError, match="github.enabled"):
        integrations_run.switches()


@pytest.mark.parametrize(
    "origin, want",
    [
        (AZURE_URL, "azure_repos"),
        ("https://github.com/acme/app.git", "github"),
        ("https://gitlab.example/x/y.git", "github"),  # an unrecognised host is GitHub, as before
        (None, "github"),
    ],
)
def test_resolve_from_origin(tmp_path, monkeypatch, origin, want):
    repo = git_repo(tmp_path / "r", origin)
    assert integrations_run.resolve(repo, "auto", "auto") == Hosts(want, "azure_boards" if want == "azure_repos" else "github")
    calls: list[list[str]] = []
    real = subprocess.run

    def counting(argv, *args, **kwargs):
        calls.append(list(argv))
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(integrations_run.subprocess, "run", counting)
    again = integrations_run.resolve(repo, "auto", "auto")
    assert again.forge == want
    assert calls == []  # the second resolve of the same path ran no git


def test_resolve_honours_explicit_keys(tmp_path):
    repo = git_repo(tmp_path / "r", "https://github.com/acme/app.git")
    assert integrations_run.resolve(repo, "github", "azure_boards") == Hosts("github", "azure_boards")
    with pytest.raises(ValueError):
        integrations_run.resolve(repo, "gitlab", "auto")


def test_resolve_survives_a_missing_git(tmp_path, monkeypatch):
    def broken(argv, *args, **kwargs):
        raise OSError("no git")

    monkeypatch.setattr(integrations_run.subprocess, "run", broken)
    assert integrations_run.resolve(tmp_path / "x", "auto", "auto") == GITHUB_ONLY


def test_resolve_survives_a_git_timeout(tmp_path, monkeypatch):
    def slow(argv, *args, **kwargs):
        raise subprocess.TimeoutExpired(argv, 10)

    monkeypatch.setattr(integrations_run.subprocess, "run", slow)
    assert integrations_run.resolve(tmp_path / "y", "auto", "auto") == GITHUB_ONLY


def test_resolve_runs_git_without_prompts_or_system_config(tmp_path, monkeypatch):
    seen: dict = {}
    real = subprocess.run

    def spy(argv, *args, **kwargs):
        seen.update(kwargs, argv=list(argv))
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(integrations_run.subprocess, "run", spy)
    integrations_run.resolve(git_repo(tmp_path / "r", None), "auto", "auto")
    assert seen["argv"] == ["git", "remote", "get-url", "origin"]
    assert seen["env"]["GIT_TERMINAL_PROMPT"] == "0" and seen["env"]["GIT_CONFIG_NOSYSTEM"] == "1"
    assert seen["timeout"] == 10 and seen["capture_output"] is True


def test_load_config_fills_hosts_and_switches(pack_repo_python):
    path = pack_repo_python / ".agentflow" / "config.yaml"
    cfg = load_config(path)
    assert cfg.hosts == GITHUB_ONLY and cfg.switches == DEFAULT_SWITCHES
    configure(pack_repo_python, github={"enabled": False})  # D4: a pack cannot turn a host off
    assert load_config(path).switches == DEFAULT_SWITCHES
    write_user("azure_devops:\n  enabled: true\n")
    assert load_config(path).switches == Switches(True, True)
    write_user("github:\n  enabled: false\n")
    assert load_config(path).switches == Switches(False, False)


def test_load_config_resolves_the_pair_from_the_pack_and_origin(pack_repo_python):
    run_git(pack_repo_python, "remote", "add", "origin", AZURE_URL)
    path = pack_repo_python / ".agentflow" / "config.yaml"
    assert load_config(path).hosts == Hosts("azure_repos", "azure_boards")


def test_load_config_keeps_github_only_for_a_refused_pair(pack_repo_python):
    path = configure(pack_repo_python, forge={"host": "gitlab"})
    assert load_config(path).hosts == GITHUB_ONLY  # validate reports the value; the load does not fail


def conn_cfg(repo: Path, *, forge: str = "auto", tracker: str = "auto", project: str = ""):
    path = configure(repo, forge={"host": forge}, tracker={"kind": tracker}, azure_boards={"project": project})
    return load_config(path)


def test_connection_for_azure_repos(pack_repo_python):
    run_git(pack_repo_python, "remote", "add", "origin", AZURE_URL)
    write_user("azure_devops:\n  enabled: true\n  connections:\n"
               "    - url: https://dev.azure.com/contoso\n    - url: https://dev.azure.com/contoso/Fabrikam\n")
    conn = integrations_run.connection_for(pack_repo_python, conn_cfg(pack_repo_python))
    assert conn is not None and conn.index == 1 and conn.project == "Fabrikam"


def test_connection_for_a_tie_is_none(pack_repo_python):
    # the same project name in two organizations: `match_project` raises `Tie`, `connection_for` answers None
    write_user("azure_devops:\n  enabled: true\n  connections:\n"
               "    - url: https://dev.azure.com/contoso/shared\n    - url: https://dev.azure.com/fabrikam/shared\n")
    cfg = conn_cfg(pack_repo_python, tracker="azure_boards", project="shared")
    assert integrations_run.connection_for(pack_repo_python, cfg) is None


def test_connection_for_a_github_repository_is_none(pack_repo_python):
    write_user("azure_devops:\n  enabled: true\n  connections:\n    - url: https://dev.azure.com/contoso\n")
    assert integrations_run.connection_for(pack_repo_python, conn_cfg(pack_repo_python)) is None


def test_connection_for_matches_case_and_percent_spelling(pack_repo_python):
    run_git(pack_repo_python, "remote", "add", "origin", "https://dev.azure.com/Contoso/My%20Project/_git/r")
    write_user("azure_devops:\n  enabled: true\n  connections:\n"
               "    - url: https://dev.azure.com/contoso/my%20project\n")
    conn = integrations_run.connection_for(pack_repo_python, conn_cfg(pack_repo_python))
    assert conn is not None and conn.index == 0 and conn.org == "contoso"


def test_connection_for_boards_on_github(pack_repo_python):
    write_user("azure_devops:\n  enabled: true\n  connections:\n"
               "    - url: https://dev.azure.com/contoso\n    - url: https://dev.azure.com/contoso/shared\n")
    conn = integrations_run.connection_for(
        pack_repo_python, conn_cfg(pack_repo_python, tracker="azure_boards", project="Shared"))
    assert conn is not None and conn.index == 1 and conn.project == "shared"
    assert integrations_run.connection_for(
        pack_repo_python, conn_cfg(pack_repo_python, tracker="azure_boards", project="")) is None


def test_connection_for_ignores_a_pack_that_names_connections(pack_repo_python):
    configure(pack_repo_python, azure_devops={"enabled": True, "connections": [{"url": "https://dev.azure.com/contoso"}]})
    run_git(pack_repo_python, "remote", "add", "origin", AZURE_URL)
    assert integrations_run.connection_for(pack_repo_python, conn_cfg(pack_repo_python)) is None


def test_parked(pack_repo_python):
    run_git(pack_repo_python, "remote", "add", "origin", AZURE_URL)
    cfg = conn_cfg(pack_repo_python)
    assert integrations_run.parked(cfg, pack_repo_python) == Parked("azure_devops", PARKED_LINE["azure_devops"])
    write_user("azure_devops:\n  enabled: true\n")
    assert integrations_run.parked(cfg, pack_repo_python) == Parked("azure_devops", NO_CONNECTION_LINE)
    write_user("azure_devops:\n  enabled: true\n  connections:\n    - url: https://dev.azure.com/contoso\n")
    assert integrations_run.parked(cfg, pack_repo_python) is None


def test_parked_reads_the_live_switches_not_the_loaded_ones(tmp_path, pack_repo_python):
    cfg = load_config(pack_repo_python / ".agentflow" / "config.yaml")
    assert integrations_run.parked(cfg, pack_repo_python) is None  # GitHub, on by default
    write_user("github:\n  enabled: false\nazure_devops:\n  enabled: true\n")
    assert integrations_run.parked(cfg, pack_repo_python) == Parked("github", PARKED_LINE["github"])


def test_parked_fails_closed_on_a_broken_user_file(pack_repo_python):
    cfg = load_config(pack_repo_python / ".agentflow" / "config.yaml")
    write_user("github:\n  enabled: maybe\n")
    with pytest.raises(layers.LayerError):
        integrations_run.parked(cfg, pack_repo_python)

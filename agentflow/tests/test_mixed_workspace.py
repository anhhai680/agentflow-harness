"""One workspace holding a GitHub repository and an Azure Repos one, under each combination of the two host switches
(issue-162, `docs/specs/agentflow-azure-devops-proposal.md` §9): the host line under each `--all` header, the picker
rows' `hosts` and `parked`, and which host is never reached when its switch is off."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from conftest import SPARSE_PACK, run_git, user_config_file
from fake_ado import SENTINEL, FakeAdo
from fake_ado import env as ado_env
from test_workspace_cli import heading, make_repo

from agentflow import doctor, flow, integrations_run, layers, repo_context, repo_set
from agentflow.integrations import BOTH_OFF, PARKED_LINE

TOKEN_VAR = "AF_MIXED_PAT"
CONNECTION = "https://dev.azure.com/contoso/P"
GH_HOST = "host: GitHub"
AZ_HOST = "host: Azure Repos · Azure Boards"


def write_switches(root: Path, github: bool, azure: bool, workspace: bool = True) -> None:
    """The user file: the workspace root (unless `workspace` is False), both switches and one Azure connection."""
    data: dict = {"github": {"enabled": github},
                  "azure_devops": {"enabled": azure,
                                   "connections": [{"url": CONNECTION, "token": f"env:{TOKEN_VAR}",
                                                    "git_auth": "credential_manager"}]}}
    if workspace:
        data["workspace"] = {"roots": [str(root)]}
    user_config_file().write_text(yaml.safe_dump(data), encoding="utf-8")


@pytest.fixture
def mixed(tmp_path, monkeypatch, gh):
    """`gh-repo` (a GitHub origin) and `az-repo` (an Azure Repos origin, an Azure Boards tracker) under one workspace
    root, the fake `gh` (its call log is `gh`) and a fake Azure DevOps server; cwd is no repository."""
    root = tmp_path / "ws"
    root.mkdir()
    gh_repo = make_repo(root, "gh-repo")
    az_repo = make_repo(root, "az-repo")
    run_git(gh_repo, "remote", "add", "origin", "https://github.com/acme/gh-repo.git")
    run_git(az_repo, "remote", "add", "origin", f"{CONNECTION}/_git/az-repo")
    pack = {**SPARSE_PACK, "tracker": {"kind": "azure_boards"}, "azure_boards": {"project": "P"}}
    (az_repo / ".agentflow" / "config.yaml").write_text(yaml.safe_dump(pack, sort_keys=False), encoding="utf-8")
    monkeypatch.setenv(TOKEN_VAR, SENTINEL)
    monkeypatch.setattr(integrations_run, "_ORIGINS", {})  # the origin is read once per path per process
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.chdir(outside)
    bare = tmp_path / "served.git"
    run_git(tmp_path, "init", "-q", "--bare", str(bare))  # what `git ls-remote origin HEAD` reads instead of Azure
    real = doctor.run_bounded

    def serve(argv, cwd, env=None):
        if argv[-3:] == ["ls-remote", "origin", "HEAD"]:
            argv = [*argv[:-2], str(bare), argv[-1]]
        return real(argv, cwd, env)

    monkeypatch.setattr(doctor, "run_bounded", serve)
    with FakeAdo() as ado:
        for name, value in ado_env(ado).items():
            monkeypatch.setenv(name, value)
        ado.reply("GET", "/contoso/_apis/connectionData", 200, {"authenticatedUser": {}})
        ado.reply("GET", "/contoso/P/_apis/git/repositories/az-repo", 200, {"name": "az-repo"})
        ado.reply("GET", "/contoso/P/_apis/build/builds", 200, {"value": []})
        ado.reply("POST", "/contoso/P/_apis/wit/wiql", 200, {"workItems": []})
        board = ado.boards(project="P")  # the Boards routes `ado boards` reads
        board.states["Task"] = list(board.states["Bug"])  # the work item type `ado finding type` looks for
        yield root, gh_repo, az_repo, ado, gh


@pytest.fixture
def cli(capsys):
    def run(*argv: str) -> tuple[int, str]:
        capsys.readouterr()
        code = flow.main(list(argv))
        return code, capsys.readouterr().out

    return run


def host_under(out: str, repo: Path) -> str:
    """The line right after `repo`'s header in `--all` output."""
    lines = out.splitlines()
    return lines[lines.index(heading(repo)) + 1]


def ado_rows(out: str, repo: Path) -> list[str]:
    """The `ado …` check lines of `repo`'s section of `doctor --all` output."""
    lines = out.splitlines()
    section = lines[lines.index(heading(repo)) + 1:]
    end = next((i for i, line in enumerate(section) if line.startswith("== ")), len(section))
    return [line for line in section[:end] if line[6:].startswith("ado ")]


def picker_rows() -> dict[str, dict]:
    """The `/api/repos` rows of the workspace as the user file now names it, by repository name."""
    found = repo_set.resolve(layers.load_user_settings().workspace)
    contexts = repo_context.reconcile({}, found)
    return {row["name"]: row for row in repo_context.repos_view(contexts.values(), [], None, None)["repos"]}


def gh_log_calls(log: Path) -> list[list[str]]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line]


def test_both_on(mixed, cli):
    root, gh_repo, az_repo, ado, _ = mixed
    write_switches(root, github=True, azure=True)
    for command in ("status", "doctor"):
        _, out = cli(command, "--all")
        assert host_under(out, gh_repo) == GH_HOST
        assert host_under(out, az_repo) == AZ_HOST
    rows = ado_rows(out, az_repo)
    assert rows and all(line.startswith("ok") for line in rows), rows  # the Azure rows ran against the fake
    assert ado.requests and all(request["auth"] for request in ado.requests)
    assert not ado_rows(out, gh_repo)
    rows = picker_rows()
    assert rows["gh-repo"]["hosts"] == {"forge": "github", "tracker": "github"}
    assert rows["az-repo"]["hosts"] == {"forge": "azure_repos", "tracker": "azure_boards"}
    assert rows["gh-repo"]["parked"] is None and rows["az-repo"]["parked"] is None


def test_github_only(mixed, cli):
    root, gh_repo, az_repo, ado, _ = mixed
    write_switches(root, github=True, azure=False)
    parked = PARKED_LINE["azure_devops"]
    assert "Azure DevOps (off)" in parked
    for command in ("status", "doctor"):
        _, out = cli(command, "--all")
        assert host_under(out, gh_repo) == GH_HOST
        assert host_under(out, az_repo) == f"{AZ_HOST} (parked: {parked})"
    rows = picker_rows()
    assert rows["az-repo"]["parked"] == parked and rows["gh-repo"]["parked"] is None
    assert rows["az-repo"]["hosts"] == {"forge": "azure_repos", "tracker": "azure_boards"}
    assert ado.requests == []


def test_azure_only(mixed, cli):
    root, gh_repo, az_repo, ado, gh = mixed
    write_switches(root, github=False, azure=True)
    parked = PARKED_LINE["github"]
    assert "GitHub (off)" in parked
    for command in ("status", "doctor"):
        _, out = cli(command, "--all")
        assert host_under(out, gh_repo) == f"{GH_HOST} (parked: {parked})"
        assert host_under(out, az_repo) == AZ_HOST
    rows = ado_rows(out, az_repo)
    assert rows and all(line.startswith("ok") for line in rows), rows
    assert ado.requests
    rows = picker_rows()
    assert rows["gh-repo"]["parked"] == parked and rows["az-repo"]["parked"] is None
    assert rows["gh-repo"]["hosts"] == {"forge": "github", "tracker": "github"}
    assert gh_log_calls(gh) == []  # the fake `gh` was never run


def test_both_off(mixed, cli):
    root, gh_repo, az_repo, ado, gh = mixed
    write_switches(root, github=False, azure=False)
    for repo in (gh_repo, az_repo):
        code, out = cli("-C", str(repo), "validate")
        assert code == 1 and BOTH_OFF in out
    assert gh_log_calls(gh) == [] and ado.requests == []


def test_single_repository_status_unchanged(mixed, cli, monkeypatch):
    root, gh_repo, az_repo, ado, _ = mixed
    write_switches(root, github=True, azure=True, workspace=False)  # no workspace: what `status` printed before
    monkeypatch.chdir(gh_repo)
    before = cli("status")
    assert before == (0, "No runs yet.\n")
    write_switches(root, github=True, azure=True)  # the workspace set
    assert cli("status") == before
    assert cli("-C", str(gh_repo), "status") == before

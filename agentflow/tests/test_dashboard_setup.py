"""`integrations.setup` in `GET /api/user-config`: the repositories that need a connection (connect-hosts H1, C1)."""

from __future__ import annotations

import json
import os
import shutil
import threading
from dataclasses import replace
from pathlib import Path

import pytest
import test_dashboard_ghe
from conftest import PYTHON_PACK, run_git, user_config_file
from test_dashboard import TOKEN, Dash
from test_integrations_run import configure, write_user

from agentflow import dashboard, integrations_run, repo_context

ENGINE_BIN = Path(__file__).resolve().parent / "bin"
keychain_marker = test_dashboard_ghe.keychain_marker

UNKNOWN_URL = "https://git.contoso.com/fabrikam/api.git"
AZURE_URL = "https://dev.azure.com/contoso/Fabrikam/_git/r"
GHE_ON = ("github_enterprise:\n  enabled: {on}\n  connections:\n"
          "    - hostname: {host}\n      organization: fabrikam\n      token: keychain\n")


def row(kind: str | None, hostname: str, organization: str, repos: list[str], state: str,
        projects: list[str] | None = None) -> dict:
    found = {"kind": kind, "hostname": hostname, "organization": organization, "project": None, "repos": repos, "state": state}
    return found if projects is None else {**found, "projects": projects}


@pytest.fixture(autouse=True)
def gh_log(tmp_path, monkeypatch) -> Path:
    """The fake `gh` first on PATH and its argv log."""
    bins = tmp_path / "setup-gh-bin"
    bins.mkdir()
    (bins / "gh").symlink_to(ENGINE_BIN / "gh")
    monkeypatch.setenv("PATH", f"{bins}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_LOG", str(tmp_path / "gh.log"))
    return tmp_path / "gh.log"


@pytest.fixture
def add_repo(tmp_path):
    def add(name: str, origin: str) -> repo_context.RepoContext:
        """A repository of the workspace with the `python` fixture pack, its config loaded as the dashboard loads it."""
        root = tmp_path / name
        shutil.copytree(PYTHON_PACK, root, ignore=shutil.ignore_patterns("__pycache__"))
        run_git(root, "init", "-q", "-b", "main")
        run_git(root, "remote", "add", "origin", origin)
        config = configure(root)
        cfg, stamp = repo_context.load_stamped(config)
        return replace(repo_context.single_context(root, cfg), stamp=stamp)

    return add


@pytest.fixture
def serve():
    running: list[tuple] = []

    def start(*contexts: repo_context.RepoContext) -> Dash:
        server = dashboard.make_workspace_server(list(contexts), repo_context.engine_user_settings(), "127.0.0.1", 0,
                                                 TOKEN)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        running.append((server, thread))
        return Dash(server, server.server_address[1], None)

    yield start
    for server, thread in running:
        server.close()
        thread.join(timeout=5)


def integrations_of(dash: Dash) -> dict:
    status, _, body = dash.get("/api/user-config")
    assert status == 200
    return json.loads(body)["integrations"]


def test_setup_lists_each_state(add_repo, serve):
    write_user(GHE_ON.format(on="true", host="ghe.contoso.com"))
    dash = serve(add_repo("boards", AZURE_URL), add_repo("other", "https://ghe.contoso.com/contoso/other"),
                 add_repo("web", "https://github.com/fabrikam/web"), add_repo("api", UNKNOWN_URL))
    write_user(GHE_ON.format(on="true", host="ghe.contoso.com") + "azure_devops:\n  enabled: false\n")
    assert integrations_of(dash)["setup"] == [
        row("azure_devops", "dev.azure.com", "contoso", ["boards"], "off"),
        row("github_enterprise", "ghe.contoso.com", "contoso", ["other"], "no_connection"),
        row(None, "git.contoso.com", "fabrikam", ["api"], "unknown_host", ["fabrikam/api"]),
    ]


def test_setup_reads_no_token_and_adds_no_gh_call(add_repo, serve, keychain_marker, gh_log):
    write_user(GHE_ON.format(on="true", host="ghe.contoso.com"))
    dash = serve(add_repo("app", "https://ghe.contoso.com/fabrikam/app"), add_repo("api", UNKNOWN_URL),
                 add_repo("other", "https://ghe.contoso.com/contoso/other"))
    assert [found["repos"] for found in integrations_of(dash)["setup"]] == [["api"], ["other"]]
    assert [json.loads(line) for line in gh_log.read_text(encoding="utf-8").splitlines()] == [["auth", "status"]]
    assert not keychain_marker.exists()


def test_a_password_in_origin_is_not_in_the_reply(add_repo, serve):
    write_user("azure_devops:\n  enabled: true\n")
    dash = serve(add_repo("api", "https://u:sentinel@git.contoso.com/o/r"),
                 add_repo("boards", "https://u:sentinel@dev.azure.com/contoso/Fabrikam/_git/r"))
    status, _, body = dash.get("/api/user-config")
    assert status == 200
    assert [found["repos"] for found in json.loads(body)["integrations"]["setup"]] == [["api"], ["boards"]]
    assert b"sentinel" not in body


def test_a_new_connection_clears_the_row_at_once(add_repo, serve):
    dash = serve(add_repo("api", UNKNOWN_URL))
    assert integrations_of(dash)["setup"] == [row(None, "git.contoso.com", "fabrikam", ["api"], "unknown_host", ["fabrikam/api"])]
    write_user(GHE_ON.format(on="true", host="git.contoso.com"))
    assert integrations_of(dash)["setup"] == []


def test_a_connection_added_with_its_switch_off_shows_as_off(add_repo, serve, monkeypatch):
    dash = serve(add_repo("api", UNKNOWN_URL))
    assert [found["state"] for found in integrations_of(dash)["setup"]] == ["unknown_host"]
    write_user(GHE_ON.format(on="false", host="git.contoso.com"))
    loads: list[Path] = []
    monkeypatch.setattr(repo_context, "load_stamped", loads.append)
    assert integrations_of(dash)["setup"] == [row("github_enterprise", "git.contoso.com", "fabrikam", ["api"], "off")]
    assert loads == []  # the user route resolves the hosts again and loads no pack


def test_one_broken_repository_hides_no_other(add_repo, serve, monkeypatch):
    gone = add_repo("gone", AZURE_URL)  # parked on Azure DevOps, so it would be listed if its folder were not checked
    unloaded = replace(add_repo("unloaded", UNKNOWN_URL), cfg=None, state="error", error="bad pack")
    dash = serve(gone, unloaded, add_repo("raises", UNKNOWN_URL), add_repo("api", UNKNOWN_URL))
    shutil.rmtree(gone.repo)
    real = integrations_run.setup_repo

    def setup_repo(name, repo, cfg):
        if name == "raises":
            raise RuntimeError("boom")
        return real(name, repo, cfg)

    monkeypatch.setattr(integrations_run, "setup_repo", setup_repo)
    assert integrations_of(dash)["setup"] == [row(None, "git.contoso.com", "fabrikam", ["api"], "unknown_host", ["fabrikam/api"])]


def test_an_unreadable_user_file_gives_an_empty_list(add_repo, serve):
    dash = serve(add_repo("api", UNKNOWN_URL), add_repo("boards", AZURE_URL))
    user_config_file().write_text("github: [unclosed\n", encoding="utf-8")
    assert integrations_of(dash)["setup"] == []

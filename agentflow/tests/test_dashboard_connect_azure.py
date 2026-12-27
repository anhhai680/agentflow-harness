"""What `GET /api/user-config` tells the page about Azure DevOps, and which of its routes answer while the switch is off
(connect-hosts H3, Task 3). The server is `FakeAdo`, `gh` is the fake one and `git ls-remote` is stubbed."""

from __future__ import annotations

import json
from dataclasses import replace

import fake_az
import pytest
import test_connect_azure_checks as checked
import test_dashboard_ghe
import test_dashboard_setup
import yaml
from conftest import NODE, js, user_config_file
from test_dashboard_js_ghe import UI
from test_integrations_run import configure, write_user

from agentflow import ado_auth, doctor, integrations_run, integrations_view, repo_context
from agentflow.integrations import Connection
from agentflow.tests.fake_ado import SENTINEL

gh_log = test_dashboard_setup.gh_log  # autouse: the fake `gh` first on PATH
add_repo = test_dashboard_setup.add_repo
serve = test_dashboard_setup.serve
keychain_marker = test_dashboard_ghe.keychain_marker
fake, _no_user_git_settings = checked.fake, checked._no_user_git_settings

CONNECT = "/api/user-config/connect"
CHECKED_AT = "2026-12-02T10:00:00+00:00"
EARLIER = "earlierPat0123456789abcdefgh"
ONE = "https://dev.azure.com/contoso/Alpha/_git/one"


@pytest.fixture(autouse=True)
def _origins(monkeypatch):
    """`git ls-remote` answers ok without running; no origin is remembered from another test."""
    real = doctor.run_bounded
    monkeypatch.setattr(doctor, "run_bounded", lambda argv, cwd, env=None: (0, "") if "ls-remote" in argv
                        else real(argv, cwd, env))
    integrations_run._ORIGINS.clear()
    yield
    integrations_run._ORIGINS.clear()


def state(dash) -> dict:
    status, _, body = dash.get("/api/user-config")
    assert status == 200
    return json.loads(body)


def post(dash, path: str, body: dict) -> tuple[int, dict]:
    status, _, raw = dash.post(path, body)
    return status, json.loads(raw)


def request(base: str, **over) -> dict:
    return {"base_sha256": base, "kind": "azure_devops", "hostname": "dev.azure.com", "organizations": ["contoso"],
            "sign_in": "token", "token": SENTINEL, "store": "file", **over}


def user(enabled: bool, *entries: dict) -> None:
    write_user(yaml.safe_dump({"azure_devops": {"enabled": enabled, "connections": list(entries)}}, sort_keys=False))


def boards(add_repo, name: str, project: str | None) -> repo_context.RepoContext:
    """A GitHub repository whose work items are on Azure Boards, in `project` when the pack names one."""
    loaded = add_repo(name, f"https://github.com/fabrikam/{name}")
    blocks: dict = {"tracker": {"kind": "azure_boards"}}
    if project is not None:
        blocks["azure_boards"] = {"project": project}
    cfg, stamp = repo_context.load_stamped(configure(loaded.repo, **blocks))
    return replace(loaded, cfg=cfg, stamp=stamp)


def github_issues(add_repo, name: str, url: str) -> repo_context.RepoContext:
    """A repository of Azure Repos whose work items are GitHub issues."""
    loaded = add_repo(name, url)
    cfg, stamp = repo_context.load_stamped(configure(loaded.repo, tracker={"kind": "github"}))
    return replace(loaded, cfg=cfg, stamp=stamp)


def azure_row(hostname: str, organization: str, project: str | None, repos: list[str]) -> dict:
    return {"kind": "azure_devops", "hostname": hostname, "organization": organization, "project": project,
            "repos": repos, "state": "off"}


def test_connect_turns_azure_on(fake, add_repo, serve):
    checked.serve_project(fake, "Alpha", "one")
    dash = serve(add_repo("one", ONE))
    before = state(dash)["integrations"]
    assert before["azure_devops"] == {"enabled": False, "connections": []}
    assert before["setup"] == [azure_row("dev.azure.com", "contoso", None, ["one"])]

    status, answer = post(dash, CONNECT, request(state(dash)["sha256"]))

    assert (status, answer["ok"], answer["ready"]) == (200, True, ["one"])
    after = state(dash)["integrations"]
    assert after["azure_devops"]["enabled"] is True
    (shown,) = after["azure_devops"]["connections"]
    assert (shown["organization"], shown["project"], shown["hostname"], shown["stored"], shown["repos"]) == (
        "contoso", None, "dev.azure.com", True, ["one"])
    assert after["setup"] == []


def test_setup_carries_the_real_host_and_project(add_repo, serve):
    dash = serve(add_repo("old", "https://Contoso.visualstudio.com/Alpha/_git/old"), add_repo("one", ONE),
                 add_repo("ssh", "git@vs-ssh.visualstudio.com:v3/contoso/Alpha/ssh"),
                 boards(add_repo, "web", "Alpha"), boards(add_repo, "api", "Beta"), boards(add_repo, "app", "alpha"))

    assert state(dash)["integrations"]["setup"] == [
        azure_row("contoso.visualstudio.com", "contoso", None, ["old"]),
        azure_row("dev.azure.com", "contoso", None, ["one", "ssh"]),
        azure_row("dev.azure.com", "", "Alpha", ["app", "web"]),  # one project, however a pack spells it
        azure_row("dev.azure.com", "", "Beta", ["api"]),
    ]


def test_boards_without_a_project_says_so(add_repo, serve):
    dash = serve(boards(add_repo, "web", None), boards(add_repo, "api", "a/../b"), add_repo("one", ONE))

    found = state(dash)["integrations"]["setup"]

    assert found == [azure_row("dev.azure.com", "", "", ["api", "web"]),  # a name no connection takes isn't sent
                     azure_row("dev.azure.com", "contoso", None, ["one"])]


def test_connections_are_listed_while_off_without_a_token_read(fake, add_repo, serve, keychain_marker):
    user(False, {"url": "https://dev.azure.com/Contoso/Alpha", "token": "keychain"},
         {"url": "https://fabrikam.visualstudio.com", "token": "file", "git_auth": "pat"})
    path = integrations_view.log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"event": "ado_token_replaced", "org": "contoso", "at": CHECKED_AT,
                                "scopes": ["Code"]}) + "\n", encoding="utf-8")
    dash = serve(boards(add_repo, "web", "Alpha"), add_repo("one", ONE),
                 add_repo("other", "https://dev.azure.com/contoso/Beta/_git/other"))

    found = state(dash)["integrations"]["azure_devops"]

    assert found == {"enabled": False, "connections": [
        {"index": 0, "url": "https://dev.azure.com/Contoso/Alpha", "token": "keychain",
         "git_auth": "credential_manager", "stored": True, "checked_at": CHECKED_AT, "scopes": ["Code"],
         "probed": None, "organization": "contoso", "project": "Alpha", "hostname": "dev.azure.com", "repos": ["one", "web"]},
        {"index": 1, "url": "https://fabrikam.visualstudio.com", "token": "file", "git_auth": "pat", "stored": False,
         "checked_at": None, "scopes": None, "probed": None, "organization": "fabrikam", "project": None,
         "hostname": "fabrikam.visualstudio.com", "repos": []}]}
    assert not keychain_marker.exists() and fake.requests == []


def test_remove_works_while_off(fake, add_repo, serve):
    conn = Connection(0, "contoso", None, "https://dev.azure.com", "file", "pat")
    ado_auth.store(conn, SENTINEL)
    user(False, {"url": "https://dev.azure.com/contoso", "token": "file"})
    dash = serve(add_repo("one", ONE))
    body = {"base_sha256": state(dash)["sha256"], "url": "https://dev.azure.com/contoso", "confirm": True}

    status, answer = post(dash, "/api/user-config/azure/remove", body)

    assert (status, answer["token_forgotten"]) == (200, True)
    assert not ado_auth.token_file("contoso").exists()
    after = state(dash)["integrations"]["azure_devops"]
    assert after == {"enabled": False, "connections": []}
    assert fake.requests == []


@pytest.mark.parametrize("route", ["test", "token"])
def test_check_again_is_404_while_off(fake, add_repo, serve, keychain_marker, route):
    user(False, {"url": "https://dev.azure.com/contoso", "token": "keychain"})
    dash = serve(add_repo("one", ONE))

    status, answer = post(dash, f"/api/user-config/azure/{route}",
                          {"url": "https://dev.azure.com/contoso", "pat": SENTINEL})

    assert (status, answer) == (404, {"error": "not found"})
    assert not keychain_marker.exists() and fake.requests == []


@pytest.mark.parametrize("enabled", [True, False])
def test_loading_the_page_runs_no_az_and_sends_nothing(fake, add_repo, serve, monkeypatch, tmp_path, enabled):
    az = fake_az.install(monkeypatch, tmp_path / "azcfg")
    user(enabled, {"url": "https://dev.azure.com/contoso", "token": "az_cli"})
    dash = serve(add_repo("one", ONE), boards(add_repo, "web", "Alpha"))

    state(dash)
    (shown,) = state(dash)["integrations"]["azure_devops"]["connections"]

    assert (shown["token"], shown["repos"]) == ("az_cli", ["one"])
    assert az.calls() == [] and fake.requests == []


def test_a_stale_hash_is_409(fake, add_repo, serve):
    checked.serve_project(fake, "Alpha", "one")
    conn = Connection(0, "contoso", None, "https://dev.azure.com", "file", "pat")
    ado_auth.store(conn, EARLIER)
    user(True, {"url": "https://dev.azure.com/contoso", "token": "file"})
    written = user_config_file().read_bytes()
    dash = serve(add_repo("one", ONE))

    connect = post(dash, CONNECT, request("0" * 64))
    remove = post(dash, "/api/user-config/azure/remove",
                  {"base_sha256": "0" * 64, "url": "https://dev.azure.com/contoso", "confirm": True})

    assert (connect[0], remove[0]) == (409, 409)
    assert user_config_file().read_bytes() == written
    assert ado_auth.token_file("contoso").read_text(encoding="utf-8").strip() == EARLIER


def line(dash) -> str:
    """The one saved connection as the page words it: the real `connectionLine` on what `GET` answers."""
    (shown,) = state(dash)["integrations"]["azure_devops"]["connections"]
    return js(UI, "connectionLine(args)", shown)


def check_again(dash) -> str:
    post(dash, "/api/user-config/azure/test", {"url": "https://dev.azure.com/contoso"})
    return line(dash)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize(("kind", "ending"), [
    ("repos", ", scopes OK: Code, Build"),
    ("boards", ", scopes OK: Work Items"),
    ("none", ""),
])
def test_the_line_calls_no_unprobed_scope_missing(fake, add_repo, serve, kind, ending):
    checked.serve_project(fake, "Alpha", "one")
    repo = {"repos": lambda: github_issues(add_repo, "one", ONE), "boards": lambda: boards(add_repo, "web", "Alpha"),
            "none": lambda: add_repo("web", "https://github.com/fabrikam/web")}[kind]()
    dash = serve(repo)
    over = {"project": "Alpha"} if kind == "boards" else {}

    status, answer = post(dash, CONNECT, request(state(dash)["sha256"], **over))

    assert (status, answer["ok"]) == (200, True), answer
    (shown,) = state(dash)["integrations"]["azure_devops"]["connections"]
    assert line(dash) == f"a token is stored, last checked {shown['checked_at'][:10]}{ending}"
    if kind != "boards":  # Check again on an organization-wide connection probes no scope
        again = check_again(dash)
        assert "missing" not in again and "scope" not in again, again


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize(("status", "said"), [(401, True), (500, False)])
def test_check_again_says_no_scope_passed_only_for_a_refused_token(fake, add_repo, serve, status, said):
    ado_auth.store(Connection(0, "contoso", None, "https://dev.azure.com", "file", "pat"), SENTINEL)
    user(True, {"url": "https://dev.azure.com/contoso", "token": "file"})
    integrations_view.append_log("ado_token_replaced", "contoso")
    fake._replies.clear()
    fake.reply("GET", checked.VALID, status, {})
    dash = serve(add_repo("one", ONE))

    again = check_again(dash)

    assert ("no scope passed" in again) is said and ("scope" in again) is said, again

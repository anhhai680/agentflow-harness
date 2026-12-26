"""`POST /api/user-config/connect` (connect-hosts H2, C3) and the `repos` each GitHub Enterprise connection serves
(C4). `gh` is the fake one and the git row is stubbed, so no request leaves this machine."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
import test_dashboard_ghe
import test_dashboard_setup
from conftest import user_config_file
from test_integrations_run import configure

from agentflow import config_edit, doctor_ghe, forge, host_setup, integrations_run, pack, repo_context
from agentflow.doctor import Check

ghe_gh = test_dashboard_ghe.ghe_gh  # the fake `gh` first on PATH, a classic `repo` token, its argv and env logs
keychain_marker = test_dashboard_ghe.keychain_marker
add_repo = test_dashboard_setup.add_repo
serve = test_dashboard_setup.serve

CONNECT = "/api/user-config/connect"
HOST = "github.contoso.com"
SENTINEL = "GHE-SENTINEL-TOKEN-9f3a7c"


@pytest.fixture(autouse=True)
def git_row(monkeypatch) -> list[Check]:
    """The git row's answer, stubbed (`test_connect_checks.py` runs the real one)."""
    answer = [Check("ghe git auth", "ok", "git reads origin")]
    monkeypatch.setattr(doctor_ghe, "connect_git_row", lambda repo, conn, token: answer[0])
    integrations_run._ORIGINS.clear()
    yield answer
    integrations_run._ORIGINS.clear()


@pytest.fixture
def dash(add_repo, serve, ghe_gh):
    """A workspace with one repository on the host to connect."""
    return serve(add_repo("web", f"https://{HOST}/fabrikam/web"))


def state(dash) -> dict:
    status, _, body = dash.get("/api/user-config")
    assert status == 200
    return json.loads(body)


def request(base: str, **over) -> dict:
    return {"base_sha256": base, "kind": "github_enterprise", "hostname": HOST, "organizations": ["fabrikam"],
            "sign_in": "token", "token": SENTINEL, "store": "file", **over}


def connect(dash, **over) -> tuple[int, dict]:
    status, _, body = dash.post(CONNECT, request(state(dash)["sha256"], **over))
    return status, json.loads(body)


def secrets_stored() -> list[str]:
    return sorted(path.name for path in pack.user_state_root().rglob("ghe-*.token"))


def test_connect_turns_the_host_on(dash):
    before = state(dash)["integrations"]
    assert before["github_enterprise"] == {"enabled": False, "connections": []}
    assert [row["repos"] for row in before["setup"]] == [["web"]]

    status, answer = connect(dash)

    assert (status, answer["ok"], answer["connected"], answer["ready"]) == (200, True, [f"{HOST}/fabrikam"], ["web"])
    after = state(dash)["integrations"]
    assert after["github_enterprise"]["enabled"] is True
    (shown,) = after["github_enterprise"]["connections"]
    assert (shown["organization"], shown["stored"], shown["repos"]) == ("fabrikam", True, ["web"])
    assert after["setup"] == []


def test_a_repository_pinned_to_another_host_is_not_served(add_repo, serve, ghe_gh):
    loaded = add_repo("mirror", f"https://{HOST}/fabrikam/mirror")
    cfg, stamp = repo_context.load_stamped(configure(loaded.repo, forge={"host": "github"}))
    pinned = replace(loaded, cfg=cfg, stamp=stamp)
    dash = serve(add_repo("web", f"https://{HOST}/fabrikam/web"), pinned)

    status, answer = connect(dash)

    assert (status, answer["ready"]) == (200, ["web"])
    (shown,) = state(dash)["integrations"]["github_enterprise"]["connections"]
    assert shown["repos"] == ["web"]


def test_served_names_the_repositories_of_one_organization_sorted():
    def repo(name: str, url: str) -> host_setup.SetupRepo:
        return host_setup.SetupRepo(name, forge.Remote.parse(url, frozenset({HOST})), None, False, None)

    repos = [repo("web", f"https://{HOST}/Fabrikam/web"), repo("api", f"git@{HOST}:fabrikam/api.git"),
             repo("other", f"https://{HOST}/litware/other"), repo("public", "https://github.com/fabrikam/public"),
             host_setup.SetupRepo("bare", None, None, False, None)]

    assert host_setup.served(repos, "GitHub.Contoso.com", "FABRIKAM") == ["api", "web"]
    assert host_setup.served(repos, "github.litware.com", "fabrikam") == []


def test_it_needs_the_page_token_and_same_site(dash, ghe_gh):
    body = request("0" * 64)
    for refused in (dash.post(CONNECT, body, token=None), dash.post(CONNECT, body, token="wrong"),
                    dash.post(CONNECT, body, headers={"Origin": "https://evil.example"}),
                    dash.post(CONNECT, body, headers={"Origin": "null"})):
        assert (refused[0], refused[2]) == (403, b"")
    assert test_dashboard_ghe.gh_calls(ghe_gh) == []
    assert not user_config_file().exists() and secrets_stored() == []


def test_get_is_refused(dash):
    status, _, body = dash.get(CONNECT)
    assert (status, json.loads(body)) == (404, {"error": "not found"})


def test_a_body_over_the_limit_is_400(dash, ghe_gh):
    raw = json.dumps(request("0" * 64, token="x" * 4096)).encode()

    status, _, body = dash.post(CONNECT, raw)

    assert (status, json.loads(body)) == (400, {"error": "the body must be at most 4096 bytes"})
    assert test_dashboard_ghe.gh_calls(ghe_gh) == []


def test_a_stale_hash_is_409(dash):
    status, _, body = dash.post(CONNECT, request("0" * 64))

    assert status == 409 and "error" in json.loads(body)
    assert not user_config_file().exists() and secrets_stored() == []


def test_unconfigured_hosts_cost_no_request(dash, ghe_gh, keychain_marker):
    state(dash)
    state(dash)

    assert [call for call in test_dashboard_ghe.gh_calls(ghe_gh) if call[:1] == ["api"]] == []
    assert not keychain_marker.exists()


def test_the_token_is_not_in_the_reply_or_the_server_log(dash, git_row, monkeypatch, capsys):
    base = state(dash)["sha256"]
    ok = git_row[0]
    git_row[0] = Check("ghe git auth", "fail", "git refused")
    refused = dash.post(CONNECT, request(base))
    git_row[0] = ok

    def broken(proposal):
        raise RuntimeError("the disk is full")

    with monkeypatch.context() as patched:
        patched.setattr(config_edit, "save_user", broken)
        crashed = dash.post(CONNECT, request(base))
    assert secrets_stored() == []  # a save that raised left no token behind
    saved = dash.post(CONNECT, request(base))

    assert [reply[0] for reply in (refused, crashed, saved)] == [200, 500, 200]
    assert json.loads(saved[2])["ok"] is True and secrets_stored() != []
    for reply in (refused, crashed, saved):
        assert SENTINEL.encode() not in reply[2]
    logged = "".join(capsys.readouterr())
    assert CONNECT in logged and "the disk is full" in logged  # the log did capture the requests and the traceback
    assert SENTINEL not in logged

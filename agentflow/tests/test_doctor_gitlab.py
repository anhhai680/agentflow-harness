"""The doctor's GitLab rows (issue-279, L1, C10) and the `integrations` row for a GitLab repository (D19)."""

from __future__ import annotations

import os
import ssl
import stat
import subprocess
import sys
import types
from datetime import date
from pathlib import Path

import pytest
import yaml
from conftest import ROOT, run_git, user_config_file

from agentflow import (
    doctor_gitlab,
    gitlab_auth,
    gitlab_http,
    host_http,
    integrations_run,
    pack,
    platform_compat,
    token_store,
)
from agentflow.config import Config, load_config
from agentflow.doctor import Check, render, run_checks
from agentflow.integrations import (
    GITLAB_NOT_AVAILABLE,
    NO_GITLAB_CONNECTION_LINE,
    PARKED_LINE,
    Switches,
)
from agentflow.integrations_gitlab import GitLabConnection
from agentflow.tests import fake_gitlab
from agentflow.tests.fake_gitlab import FakeGitLab

SELF = "/api/v4/personal_access_tokens/self"
DESCRIPTION = {"id": 1, "user_id": 7, "scopes": ["api"], "active": True, "revoked": False, "expires_at": None}
ENGINE_BIN = Path(__file__).resolve().parent / "bin"
SYSTEM_PATH = os.environ.get("PATH", "")
KINDS = ["gitlab", "gitlab_enterprise"]
URLS = {
    "gitlab": "https://gitlab.com/fabrikam/app.git",
    "gitlab_enterprise": "https://gitlab.contoso.com/fabrikam/app.git",
}
CONNECTIONS = {
    "gitlab": {"path": "fabrikam", "token": "env:GL_PAT"},
    "gitlab_enterprise": {"hostname": "gitlab.contoso.com", "path": "fabrikam", "token": "env:GL_PAT"},
}
HOSTNAMES = {"gitlab": "gitlab.com", "gitlab_enterprise": "gitlab.contoso.com"}
NOT_YET_FIX = "you can set up and check the connection now; runs come in a later version"


@pytest.fixture(autouse=True)
def fake(monkeypatch: pytest.MonkeyPatch):
    """Autouse: a connection with a readable token never leaves this machine."""
    with FakeGitLab() as served:
        for name, value in fake_gitlab.env(served).items():
            monkeypatch.setenv(name, value)
        yield served


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    bins = tmp_path / "fakebin"
    bins.mkdir()
    (bins / "gh").symlink_to(ENGINE_BIN / "gh")
    for name in ("claude", "codex"):
        script = bins / name
        script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bins}{os.pathsep}{SYSTEM_PATH}")
    monkeypatch.setenv("GL_PAT", "GL-SENTINEL-TOKEN-4b1e")
    monkeypatch.setenv("FAKE_GH_LOG", str(tmp_path / "gh.log"))
    integrations_run._ORIGINS.clear()  # the repository's origin is read once per process
    gitlab_auth._CACHE.clear()
    run_git(tmp_path, "init", "-q", "-b", "main")
    yield tmp_path
    integrations_run._ORIGINS.clear()
    gitlab_auth._CACHE.clear()


def origin(repo: Path, url: str) -> None:
    run_git(repo, "remote", "add", "origin", url)


def write_user(**blocks: dict) -> None:
    user_config_file().write_text(yaml.safe_dump(blocks), encoding="utf-8")


def gitlab_user(host: str, *, enabled: bool = True, path: str = "fabrikam") -> None:
    """A self-managed host is only recognised through its connections, so every case keeps one on its hostname."""
    write_user(**{host: {"enabled": enabled, "connections": [{**CONNECTIONS[host], "path": path}]}})


def patch_pack(data: dict) -> None:
    data["agents"] = {"claude": {**data["agents"]["claude"], "enabled": True, "command": ["claude"]}}
    data["gates"] = {"build": {"run": "true"}}
    data["gate_sets"] = {"verify": ["build"], "build": ["build"]}


def load(tmp_cfg) -> Config:
    return load_config(tmp_cfg(patch_pack))


def rows_of(tmp_cfg, repo: Path) -> tuple[Check, list[Check]]:
    """The `integrations` row and every row whose name starts with "gitlab "."""
    checks = run_checks(load(tmp_cfg), repo)
    assert checks[0].name == "integrations"
    return checks[0], [c for c in checks if c.name.startswith("gitlab ")]


@pytest.mark.parametrize("host", KINDS)
def test_switched_off(host, tmp_cfg, repo):
    origin(repo, URLS[host])
    gitlab_user(host, enabled=False)
    integrations_row, rows = rows_of(tmp_cfg, repo)
    assert [(c.name, c.status, c.detail) for c in rows] == [("gitlab connection", "fail", PARKED_LINE[host])]
    assert rows[0].fix == f"set {host}.enabled: true in your user config"
    assert (integrations_row.status, integrations_row.detail) == ("fail", PARKED_LINE[host])
    assert integrations_row.fix == f"set {host}.enabled: true in your user config"


@pytest.mark.parametrize("host", KINDS)
def test_no_connection(host, tmp_cfg, repo):
    origin(repo, URLS[host])
    gitlab_user(host, path="elsewhere")
    integrations_row, rows = rows_of(tmp_cfg, repo)
    line = NO_GITLAB_CONNECTION_LINE[host]
    assert [(c.name, c.status, c.detail) for c in rows] == [("gitlab connection", "fail", line)]
    assert (integrations_row.status, integrations_row.detail) == ("fail", line)
    fix = f"add a connection for this repository under {host}.connections in your user config"
    assert (integrations_row.fix, rows[0].fix) == (fix, fix)


@pytest.mark.parametrize("host", KINDS)
def test_connected(host, tmp_cfg, repo):
    origin(repo, URLS[host])
    gitlab_user(host)
    integrations_row, rows = rows_of(tmp_cfg, repo)
    assert rows[0] == Check("gitlab connection", "ok", f"{HOSTNAMES[host]}/fabrikam ({host}.connections[0])")
    assert integrations_row == Check("integrations", "warn", GITLAB_NOT_AVAILABLE, NOT_YET_FIX)


def test_the_token_row(tmp_cfg, repo):
    origin(repo, URLS["gitlab"])
    write_user(gitlab={"enabled": True, "connections": [{"path": "fabrikam", "token": "file"}]})
    path = gitlab_auth.token_file(GitLabConnection(0, "gitlab", "gitlab.com", "fabrikam", "file", "token"))
    _, rows = rows_of(tmp_cfg, repo)
    assert [(c.name, c.status) for c in rows] == [("gitlab connection", "ok"), ("gitlab token", "fail")]
    assert str(path) in rows[1].fix and str(path) not in rows[1].detail

    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600)  # by hand, as the fix says
    path.write_text("GL-SENTINEL-TOKEN-4b1e\n", encoding="utf-8")
    platform_compat.make_owner_only(path, directory=False)
    _, rows = rows_of(tmp_cfg, repo)
    assert rows[1] == Check("gitlab token", "ok", "the token file")
    assert "GL-SENTINEL-TOKEN-4b1e" not in repr(rows)


def test_a_user_file_that_cannot_be_read(tmp_cfg, repo):
    origin(repo, URLS["gitlab"])
    gitlab_user("gitlab")
    cfg = load(tmp_cfg)
    user_config_file().write_text("gitlab: [unclosed\n", encoding="utf-8")
    integrations_run._ORIGINS.clear()
    on = Switches(github=True, azure_devops=False, gitlab=True)
    rows = doctor_gitlab.gitlab_checks(cfg, repo, on)
    assert [(c.name, c.status, c.fix) for c in rows] == [("gitlab connection", "fail", "repair the user file")]
    assert rows[0].detail.startswith("could not read the user file: ")


def test_another_hosts_parked_row_is_as_before(tmp_cfg, repo):
    origin(repo, "https://github.com/fabrikam/app.git")
    write_user(github={"enabled": False}, azure_devops={"enabled": True})
    integrations_row, rows = rows_of(tmp_cfg, repo)
    assert rows == []
    assert (integrations_row.status, integrations_row.detail) == ("fail", PARKED_LINE["github"])
    assert integrations_row.fix == "open Your settings → Integrations in `agentflow dashboard`"


def test_a_github_repository_imports_no_gitlab_module(tmp_cfg, repo):
    origin(repo, "https://github.com/fabrikam/app.git")
    write_user(gitlab={"enabled": True, "connections": [CONNECTIONS["gitlab"]]})
    config = tmp_cfg(patch_pack)
    code = (
        "import sys\n"
        "from pathlib import Path\n"
        "from agentflow import doctor\n"
        "from agentflow.config import load_config\n"
        f"rows = doctor.run_checks(load_config(Path({str(config)!r})), Path({str(repo)!r}))\n"
        "assert rows[0].name == 'integrations' and rows[0].status == 'ok', rows[0]\n"
        "loaded = [m for m in ('doctor_gitlab', 'gitlab_auth', 'gitlab_http') if f'agentflow.{m}' in sys.modules]\n"
        "assert loaded == [], loaded\n")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=repo,
                          env={**os.environ, "PYTHONPATH": str(ROOT)})
    assert done.returncode == 0, done.stderr


def valid_row(tmp_cfg, repo: Path, monkeypatch: pytest.MonkeyPatch) -> Check:
    """The `gitlab token valid` row of a connected `gitlab.com` repository, on 2026-12-24."""
    monkeypatch.setattr(doctor_gitlab, "_today", lambda: date(2026, 12, 24))
    origin(repo, URLS["gitlab"])
    gitlab_user("gitlab")
    _, rows = rows_of(tmp_cfg, repo)
    assert [c.name for c in rows][:3] == NAMES[:3]
    return rows[2]


@pytest.mark.parametrize("change, status, part", [
    ({}, "ok", ""), ({"expires_at": "2027-06-01"}, "ok", "2027-06-01"), ({"expires_at": "2027-01-01"}, "ok", "2027-01-01"),
    ({"expires_at": "2026-12-31"}, "warn", "2026-12-31"), ({"expires_at": "soon"}, "ok", ""),
    ({"expires_at": "2027-13-45"}, "ok", ""), ({"expires_at": "2027-06-01\n"}, "ok", ""), ({"expires_at": 5}, "ok", ""),
    ({"revoked": True}, "fail", ""), ({"active": False}, "fail", ""),
])
def test_token_valid(change, status, part, tmp_cfg, repo, fake, monkeypatch):
    fake.reply("GET", SELF, 200, {**DESCRIPTION, **change})
    row = valid_row(tmp_cfg, repo, monkeypatch)
    assert row.status == status and part in row.detail
    if not part and status == "ok":
        assert row.detail == "the token is accepted"  # a date that is no date is never shown
    assert fake.requests[0] == {"method": "GET", "path": SELF, "query": "", "token": True, "body": None}
    assert status != "fail" or len(fake.requests) == 1


@pytest.mark.parametrize("code, status", [(401, "fail"), (404, "warn"), (429, "warn"), (503, "warn"), (418, "fail")])
def test_token_valid_errors(code, status, tmp_cfg, repo, fake, monkeypatch):
    fake.reply("GET", SELF, code, {})
    row = valid_row(tmp_cfg, repo, monkeypatch)
    assert row.status == status and row.fix
    kind = {401: "auth", 429: "throttled", 503: "server", 418: "refused"}.get(code)
    assert row.detail == (gitlab_http.MESSAGES[kind] if kind else "this GitLab server can't describe a token")
    conn = integrations_run.gitlab_connection_for(repo, load(tmp_cfg))
    monkeypatch.setenv("GL_PAT", "another-token")
    # after a 401 the source is read again; any other reply keeps the cached token
    assert gitlab_auth.token(conn) == ("another-token" if code == 401 else "GL-SENTINEL-TOKEN-4b1e")


def test_a_network_fault_fails_the_row(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("AGENTFLOW_GITLAB_BASE", "http://127.0.0.1:1/")  # a closed port
    row = valid_row(tmp_cfg, repo, monkeypatch)
    assert (row.status, row.detail) == ("fail", gitlab_http.MESSAGES["network"])
    assert "gitlab.com" in row.fix


def test_a_scope_error_proves_the_token(tmp_cfg, repo, fake, monkeypatch):
    fake.reply("GET", SELF, 403, {"error": "insufficient_scope"})
    assert valid_row(tmp_cfg, repo, monkeypatch).status == "ok"
    conn = integrations_run.gitlab_connection_for(repo, load(tmp_cfg))
    _, reply, kind = doctor_gitlab._valid_row(conn, gitlab_auth.token(conn))
    assert (reply, kind) == (None, "scope")


@pytest.mark.parametrize("body", [b"[]", b"null", b'"x"'], ids=["list", "null", "text"])
def test_a_reply_that_is_not_an_object(body, tmp_cfg, repo, fake, monkeypatch):
    fake.reply("GET", SELF, 200, body)
    row = valid_row(tmp_cfg, repo, monkeypatch)
    assert (row.status, row.detail) == ("fail", gitlab_http.MESSAGES["refused"])


@pytest.mark.parametrize("platform, parts, absent", [
    ("darwin", ["SSL_CERT_FILE", "Keychain"], []), ("linux", ["SSL_CERT_FILE"], ["Keychain"]),
    ("win32", ["Windows certificate store"], ["SSL_CERT_FILE"]),
])
def test_the_tls_fix(platform, parts, absent, tmp_cfg, repo, monkeypatch):
    def fails(request, timeout):
        raise ssl.SSLCertVerificationError(1, "certificate verify failed")

    origin(repo, URLS["gitlab"])
    gitlab_user("gitlab")
    cfg = load(tmp_cfg)
    monkeypatch.setattr(host_http, "_opener", lambda direct: types.SimpleNamespace(open=fails))
    monkeypatch.setattr(token_store, "platform_name", lambda: platform)
    row = doctor_gitlab.gitlab_checks(cfg, repo, Switches(github=True, azure_devops=False, gitlab=True))[-1]
    assert (row.name, row.status, row.detail) == ("gitlab token valid", "fail", gitlab_http.MESSAGES["tls"])
    assert all(part in row.fix for part in parts) and not any(part in row.fix for part in absent)


def test_a_failing_row_ends_the_list(tmp_cfg, repo, fake, monkeypatch):
    origin(repo, URLS["gitlab"])
    gitlab_user("gitlab")
    monkeypatch.delenv("GL_PAT")
    _, rows = rows_of(tmp_cfg, repo)
    assert [(c.name, c.status) for c in rows] == [("gitlab connection", "ok"), ("gitlab token", "fail")]
    assert fake.requests == []
    monkeypatch.setenv("GL_PAT", "GL-SENTINEL-TOKEN-4b1e")
    fake.reply("GET", SELF, 401, {})
    _, rows = rows_of(tmp_cfg, repo)
    assert (rows[-1].name, rows[-1].status) == ("gitlab token valid", "fail")
    assert [r["path"] for r in fake.requests] == [SELF]


NAMES = ["gitlab connection", "gitlab token", "gitlab token valid", "gitlab scopes", "gitlab project",
         "gitlab version"]
PROJECT = "/api/v4/projects/fabrikam%2Fapi"
MEMBER = f"{PROJECT}/members/all/7"
VERSION = "/api/v4/version"


def access(project=None, group=None) -> dict:
    return {"permissions": {"project_access": None if project is None else {"access_level": project},
                            "group_access": None if group is None else {"access_level": group}}}


def green(fake, project: str = PROJECT) -> None:
    fake.reply("GET", SELF, 200, DESCRIPTION)
    fake.reply("GET", project, 200, access(30))
    fake.reply("GET", VERSION, 200, {"version": "17.5.1"})


def all_rows(tmp_cfg, repo: Path, host: str = "gitlab", project: str = "fabrikam/api") -> list[Check]:
    """Every `gitlab` row of a connected repository whose `origin` is `project`."""
    origin(repo, f"https://{HOSTNAMES[host]}/{project}.git")
    gitlab_user(host)
    return rows_of(tmp_cfg, repo)[1]


def row_of(rows: list[Check], name: str) -> Check:
    assert [r.name for r in rows] == NAMES
    return rows[NAMES.index(name)]


@pytest.mark.parametrize("host, project, quoted", [
    ("gitlab", "fabrikam/api", "fabrikam%2Fapi"),
    ("gitlab_enterprise", "fabrikam/platform/tools/api", "fabrikam%2Fplatform%2Ftools%2Fapi"),
])
def test_all_green(host, project, quoted, tmp_cfg, repo, fake):
    green(fake, f"/api/v4/projects/{quoted}")
    rows = all_rows(tmp_cfg, repo, host, project)
    assert [(r.name, r.status) for r in rows] == [(name, "ok") for name in NAMES]
    assert rows[5].detail == "17.5.1"
    assert fake.requests == [{"method": "GET", "path": path, "query": "", "token": True, "body": None}
                             for path in (SELF, f"/api/v4/projects/{quoted}", VERSION)]


@pytest.mark.parametrize("scopes, status", [
    (["api"], "ok"), (["read_api"], "fail"), ([], "fail"), (None, "warn"), ("api", "warn"),
])
def test_scopes(scopes, status, tmp_cfg, repo, fake):
    fake.reply("GET", SELF, 200, {**DESCRIPTION, "scopes": scopes})
    row = row_of(all_rows(tmp_cfg, repo), "gitlab scopes")
    assert row.status == status
    assert status == "ok" or "`api`" in row.fix


def test_scopes_after_a_scope_error_fail(tmp_cfg, repo, fake):
    fake.reply("GET", SELF, 403, {"error": "insufficient_scope"})
    row = row_of(all_rows(tmp_cfg, repo), "gitlab scopes")
    assert row.status == "fail" and "`api`" in row.fix


@pytest.mark.parametrize("code", [404, 429, 503])
def test_scopes_when_the_token_could_not_be_described(code, tmp_cfg, repo, fake):
    fake.reply("GET", SELF, code, {})
    fake.reply("GET", PROJECT, 200, access(40))
    rows = all_rows(tmp_cfg, repo)
    assert row_of(rows, "gitlab scopes").status == "warn"
    assert rows[4].status == "ok"


@pytest.mark.parametrize("body, member, status", [
    (access(30), None, "ok"), (access(10, 40), None, "ok"),
    (access(20), (200, {"access_level": 30}), "ok"), (access(20), (200, {"access_level": 20}), "fail"),
    (access(), (404, {}), "fail"), ({"permissions": None}, (200, {"access_level": 50}), "ok"),
    ({}, (500, {}), "warn"), (access(), (200, {"access_level": True}), "warn"), (access(), (200, []), "warn"),
    ({**access(40), "merge_requests_access_level": "disabled"}, None, "fail"),
    ({**access(40), "issues_access_level": "disabled"}, None, "fail"),
    ({**access(40), "merge_requests_enabled": False}, None, "fail"),
    ({**access(40), "issues_enabled": False}, None, "fail"),
    ({**access(40), "issues_access_level": "enabled", "issues_enabled": False}, None, "ok"),  # the newer field decides
])
def test_project(body, member, status, tmp_cfg, repo, fake):
    green(fake)
    fake._replies.pop(("GET", PROJECT))
    fake.reply("GET", PROJECT, 200, body)
    if member:
        fake.reply("GET", MEMBER, *member)
    row = row_of(all_rows(tmp_cfg, repo), "gitlab project")
    assert row.status == status
    assert status == "ok" or row.fix
    assert [r["path"] for r in fake.requests] == [SELF, PROJECT, *([MEMBER] if member else []), VERSION]


@pytest.mark.parametrize("user_id", [None, "7", True, 0])
def test_project_with_no_user_id(user_id, tmp_cfg, repo, fake):
    description = {key: value for key, value in DESCRIPTION.items() if key != "user_id"}
    fake.reply("GET", SELF, 200, description if user_id is None else {**description, "user_id": user_id})
    fake.reply("GET", PROJECT, 200, access(20))
    assert row_of(all_rows(tmp_cfg, repo), "gitlab project").status == "warn"
    assert [r["path"] for r in fake.requests] == [SELF, PROJECT, VERSION]


@pytest.mark.parametrize("code, status, kind", [
    (404, "fail", "not_found"), (301, "fail", "moved"), (401, "fail", "auth"), (403, "fail", "forbidden"),
    (429, "warn", "throttled"), (502, "warn", "server"),
])
def test_project_errors(code, status, kind, tmp_cfg, repo, fake):
    fake.reply("GET", SELF, 200, DESCRIPTION)
    fake.reply("GET", PROJECT, code, {})
    row = row_of(all_rows(tmp_cfg, repo), "gitlab project")
    assert (row.status, row.detail) == (status, gitlab_http.MESSAGES[kind])
    assert row.fix and (kind not in ("not_found", "moved") or "`origin`" in row.fix)


def test_a_project_reply_that_is_not_an_object(tmp_cfg, repo, fake):
    fake.reply("GET", SELF, 200, DESCRIPTION)
    fake.reply("GET", PROJECT, 200, [])
    row = row_of(all_rows(tmp_cfg, repo), "gitlab project")
    assert (row.status, row.detail) == ("fail", gitlab_http.MESSAGES["refused"])


@pytest.mark.parametrize("version, status, shown", [
    ("15.6.0", "ok", True), ("17.5.1-ee", "ok", True), ("15.5.9", "warn", True), ("9.0", "warn", True),
    ("x-marker", "warn", False), (None, "warn", False), ("17.5\nevil", "warn", False),
    ("17.5 <b>", "warn", False), ("1" * 500, "warn", False),
])
def test_version(version, status, shown, tmp_cfg, repo, fake):
    fake.reply("GET", VERSION, 200, {"version": version})
    row = row_of(all_rows(tmp_cfg, repo), "gitlab version")
    assert row.status == status
    if shown:
        assert version in row.detail
    else:
        assert row.detail == "couldn't read the version"


@pytest.mark.parametrize("code", [401, 403, 404, 429, 500])
def test_every_version_error_warns(code, tmp_cfg, repo, fake):
    fake.reply("GET", SELF, 200, DESCRIPTION)
    fake.reply("GET", VERSION, code, {})
    row = row_of(all_rows(tmp_cfg, repo), "gitlab version")
    assert row.status == "warn" and row.detail.startswith("GitLab") and row.fix


@pytest.mark.parametrize("source", ["keychain", "file", "env:MY_GL_PAT"])
def test_a_sentinel_stays_in_its_source(source, tmp_cfg, repo, fake, monkeypatch, capsys):
    """With all six rows green, and again with a 401 whose body echoes the token: the token is in no row, output, argv of
    the keychain tool, or file under the state and config roots other than the token file."""
    sentinel = "GL-SENTINEL-SOURCE-8d2c"
    token_file = gitlab_auth.token_file(GitLabConnection(0, "gitlab", "gitlab.com", "fabrikam", source, "token"))
    argv_log = repo / "keychain.argv"
    if source == "keychain":
        stored = repo / "keychain.secret"  # what the tool answers with, outside both roots
        stored.write_text(sentinel, encoding="utf-8")
        tool = repo / "fakebin" / "security"
        tool.write_text(f"#!/bin/sh\necho \"$*\" >> '{argv_log}'\ncat '{stored}'\n", encoding="utf-8")
        tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
        monkeypatch.setattr(token_store, "platform_name", lambda: "darwin")
    elif source == "file":
        token_store.write_file(token_file, sentinel, AssertionError)
    else:
        monkeypatch.setenv("MY_GL_PAT", sentinel)
    origin(repo, "https://gitlab.com/fabrikam/api.git")
    write_user(gitlab={"enabled": True, "connections": [{"path": "fabrikam", "token": source}]})
    cfg = load(tmp_cfg)
    green(fake)

    first = run_checks(cfg, repo)
    assert [(c.name, c.status) for c in first if c.name.startswith("gitlab ")] == [(name, "ok") for name in NAMES]
    fake._replies.pop(("GET", SELF))
    fake.reply("GET", SELF, 401, {"message": f"{sentinel} was revoked", "error": sentinel})
    second = run_checks(cfg, repo)
    refused = [c for c in second if c.name.startswith("gitlab ")][-1]
    assert (refused.name, refused.status) == ("gitlab token valid", "fail")
    assert fake.requests and all(request["token"] for request in fake.requests)

    shown = capsys.readouterr()
    assert sentinel not in repr(first + second) + render(first) + render(second) + shown.out + shown.err
    if source == "keychain":
        argv = argv_log.read_text(encoding="utf-8")
        assert "find-generic-password" in argv and sentinel not in argv
    for root in (pack.user_state_root(), user_config_file().parent):
        for path in root.rglob("*"):
            if path.is_file() and path != token_file:
                assert sentinel.encode() not in path.read_bytes(), path


def test_nothing_from_a_reply_is_shown(tmp_cfg, repo, fake):
    marker = "MARKER-9f3a"
    fake.reply("GET", SELF, 200, {**DESCRIPTION, "name": marker, "scopes": ["api", marker], "expires_at": marker})
    fake.reply("GET", PROJECT, 200, {**access(10), "name": marker, "path_with_namespace": marker,
                                     "merge_requests_access_level": marker, "web_url": marker})
    fake.reply("GET", MEMBER, 200, {"access_level": marker, "username": marker})
    fake.reply("GET", VERSION, 200, {"version": marker, "revision": marker})
    rows = all_rows(tmp_cfg, repo)
    assert [r.name for r in rows] == NAMES
    assert marker not in repr(rows)

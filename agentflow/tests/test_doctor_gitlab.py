"""The doctor's GitLab rows (issue-279, L1, C10; `gitlab git auth`, issue-280, C7) and the `integrations` row for a
GitLab repository (D19); `gitlab ci config` is issue-281's C11."""

from __future__ import annotations

import base64
import os
import ssl
import stat
import subprocess
import sys
import types
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs

import pytest
import test_git_auth_gitlab
import yaml
from conftest import ROOT, run_git, user_config_file
from test_git_auth_gitlab import GL_SENTINEL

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
from agentflow.doctor import Check, render, run_bounded, run_checks
from agentflow.git_auth import GIT_CONFIG_COUNT_LINE, GITLAB_REJECTED_LINE
from agentflow.integrations import (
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

# the real-git remote of the GitLab git tests, registered here under its own name
gitlab_served = test_git_auth_gitlab.gitlab_served


@pytest.fixture(autouse=True)
def fake(monkeypatch: pytest.MonkeyPatch):
    """Autouse: a connection with a readable token never leaves this machine."""
    with FakeGitLab() as served:
        for name, value in fake_gitlab.env(served).items():
            monkeypatch.setenv(name, value)
        yield served


@pytest.fixture(autouse=True)
def git_call(monkeypatch: pytest.MonkeyPatch) -> types.SimpleNamespace:
    """Autouse: the `git ls-remote` of `gitlab git auth` never leaves this machine. Records each call; `result` is what
    git answers, and None runs the real git."""
    call = types.SimpleNamespace(argvs=[], envs=[], result=(0, ""))

    def run(argv, cwd, env=None):
        call.argvs.append(argv)
        call.envs.append(env)
        return run_bounded(argv, cwd, env) if call.result is None else call.result

    monkeypatch.setattr(doctor_gitlab, "run_bounded", run)
    return call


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
    assert integrations_row == Check("integrations", "ok", f"forge {host}, tracker {host}")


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
    _, reply, kind = doctor_gitlab.valid_row(conn, gitlab_auth.token(conn))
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


def test_a_failing_row_ends_the_list(tmp_cfg, repo, fake, git_call, monkeypatch):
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
    assert git_call.argvs == []  # no `gitlab git auth` row either


NAMES = ["gitlab connection", "gitlab token", "gitlab token valid", "gitlab scopes", "gitlab project",
         "gitlab version", "gitlab git auth", "gitlab ci config"]
PROJECT = "/api/v4/projects/fabrikam%2Fapi"
MEMBER = f"{PROJECT}/members/all/7"
VERSION = "/api/v4/version"


def access(project=None, group=None) -> dict:
    return {"permissions": {"project_access": None if project is None else {"access_level": project},
                            "group_access": None if group is None else {"access_level": group}}}


def green(fake, project: str = PROJECT) -> None:
    fake.reply("GET", SELF, 200, DESCRIPTION)
    fake.reply("GET", project, 200, {**access(30), "ci_config_path": None})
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
    assert rows[6].detail == "git reads origin (env)"
    assert fake.requests == [{"method": "GET", "path": path, "query": "", "token": True, "body": None}
                             for path in (SELF, f"/api/v4/projects/{quoted}", VERSION, f"/api/v4/projects/{quoted}")]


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
    assert [r["path"] for r in fake.requests] == [SELF, PROJECT, *([MEMBER] if member else []), VERSION, PROJECT]


@pytest.mark.parametrize("user_id", [None, "7", True, 0])
def test_project_with_no_user_id(user_id, tmp_cfg, repo, fake):
    description = {key: value for key, value in DESCRIPTION.items() if key != "user_id"}
    fake.reply("GET", SELF, 200, description if user_id is None else {**description, "user_id": user_id})
    fake.reply("GET", PROJECT, 200, access(20))
    assert row_of(all_rows(tmp_cfg, repo), "gitlab project").status == "warn"
    assert [r["path"] for r in fake.requests] == [SELF, PROJECT, VERSION, PROJECT]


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
    """With all eight rows green, and again with a 401 whose body echoes the token: the token is in no row, output, argv of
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


ROW = "gitlab git auth"
FIX = ("check `token` and `git_auth` of gitlab.connections[0] in your user config, "
       "and that git can reach gitlab.com")
CA_FIX = "; for the certificate, point git's http.sslCAInfo at a file that holds the public CAs and your company's CA"
CA_FIX_WINDOWS = ("; for the certificate, set git's http.sslBackend to schannel, "
                  "or point http.sslCAInfo at your company's CA")
CERTIFICATE = ("fatal: unable to access 'https://gitlab.com/fabrikam/app.git/': "
               "SSL certificate problem: unable to get local issuer certificate")


def connection(token: str = "env:MY_GL", git_auth: str = "token") -> GitLabConnection:
    return GitLabConnection(0, "gitlab", "gitlab.com", "fabrikam", token, git_auth)


@pytest.fixture
def served(gitlab_served, git_call, monkeypatch):
    """A work repository whose real `origin` answers 401 without the header, read by the real git."""
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    monkeypatch.setenv("MY_GL", GL_SENTINEL)
    git_call.result = None
    return gitlab_served


def faked_row(repo: Path) -> Check:
    """The row of a connected `gitlab.com` repository whose git answers as `git_call` says."""
    origin(repo, URLS["gitlab"])
    gitlab_user("gitlab")
    return doctor_gitlab.gitlab_git_row(repo, connection("env:GL_PAT"))


def test_git_auth_ok_over_real_git(tmp_cfg, repo, served, fake, git_call):
    green(fake, "/api/v4/projects/fabrikam%2Fapp")
    rows = rows_of(tmp_cfg, served.work)[1]
    assert [r.name for r in rows] == NAMES
    assert rows[-2] == Check(ROW, "ok", "git reads origin (env)")  # the remote refuses a call without the header
    assert git_call.argvs[-1][-3:] == ["ls-remote", "origin", "HEAD"]


@pytest.mark.parametrize("git_auth, url, label", [
    ("credential_manager", "https://gitlab.com/fabrikam/app.git", "credential manager"),
    ("token", "git@gitlab.com:fabrikam/app.git", "ssh"),
])
def test_git_auth_without_the_header(git_auth, url, label, served, git_call, monkeypatch):
    test_git_auth_gitlab.write_gitlab_user(git_auth=git_auth)
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: url)
    run_git(served.work, "remote", "set-url", "origin", str(served.bare))  # what git itself reads, with no login
    row = doctor_gitlab.gitlab_git_row(served.work, connection(git_auth=git_auth))
    assert row == Check(ROW, "ok", f"git reads origin ({label})")
    assert not [name for name in git_call.envs[-1] if name.startswith("GIT_CONFIG_")]


def test_git_auth_fails_on_a_rejected_token(served, monkeypatch):
    monkeypatch.setenv("MY_GL", "wrongtoken0123")
    row = doctor_gitlab.gitlab_git_row(served.work, connection())
    assert row == Check(ROW, "fail", GITLAB_REJECTED_LINE.format(who="gitlab.com/fabrikam"), FIX)


def test_git_auth_fails_on_a_host_that_cannot_be_reached(served):
    run_git(served.work, "remote", "set-url", "origin", "http://127.0.0.1:1/repo.git")  # a closed port
    row = doctor_gitlab.gitlab_git_row(served.work, connection())
    assert (row.name, row.status, row.fix) == (ROW, "fail", FIX)
    assert row.detail.startswith("git could not read origin: fatal: unable to access 'http://127.0.0.1:1/repo.git/'")


def test_git_auth_fails_on_an_untrusted_certificate(repo, git_call, monkeypatch):
    monkeypatch.setattr(token_store, "platform_name", lambda: "linux")
    git_call.result = (128, CERTIFICATE)
    assert faked_row(repo) == Check(ROW, "fail", f"git could not read origin: {CERTIFICATE}", FIX + CA_FIX)


@pytest.mark.parametrize("platform, part", [("darwin", CA_FIX), ("linux", CA_FIX), ("win32", CA_FIX_WINDOWS)])
@pytest.mark.parametrize("output", [
    CERTIFICATE, "fatal: CERTIFICATE verify failed", "fatal: schannel: sec_e_untrusted_root (0x80090325)",
])
def test_the_certificate_fix(output, platform, part, repo, git_call, monkeypatch):
    monkeypatch.setattr(token_store, "platform_name", lambda: platform)
    git_call.result = (128, output)
    fix = faked_row(repo).fix
    assert fix == FIX + part
    assert "sslverify" not in fix.lower() and "no_verify" not in fix.lower()


def test_git_auth_that_cannot_make_the_header_runs_no_git(repo, git_call, monkeypatch):
    monkeypatch.delenv("GL_PAT")
    row = faked_row(repo)
    assert (row.name, row.status) == (ROW, "fail")
    assert "GL_PAT" in row.detail and "GL_PAT" in row.fix
    assert git_call.argvs == []


def test_git_auth_never_shows_the_token(tmp_cfg, repo, fake, git_call):
    token = "GL-SENTINEL-TOKEN-4b1e"  # the `repo` fixture's GL_PAT
    basic = base64.b64encode(f"oauth2:{token}".encode()).decode("ascii")
    forms = [token, f"oauth2:{token}", basic, basic.rstrip("=")]
    git_call.result = (128, f"fatal: unable to access: {' '.join(forms)}")
    green(fake)
    origin(repo, "https://gitlab.com/fabrikam/api.git")
    gitlab_user("gitlab")
    checks = run_checks(load(tmp_cfg), repo)
    row = [c for c in checks if c.name == ROW][0]
    assert row.status == "fail" and "[redacted]" in row.detail
    shown = repr(checks) + render(checks)
    assert not [form for form in forms if form in shown]


def test_git_auth_never_prompts(repo, git_call, monkeypatch):
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "1")
    faked_row(repo)
    assert git_call.envs[-1]["GIT_TERMINAL_PROMPT"] == "0"


CI_ROW = "gitlab ci config"
UNREAD = "couldn't read the CI file setting"


def ci_row(tmp_cfg, repo: Path, fake, reply: object, code: int = 200) -> Check:
    """The `gitlab ci config` row when the read of the project that it makes is answered with `code` and `reply`."""
    green(fake)
    fake._replies.pop(("GET", PROJECT))
    fake.reply("GET", PROJECT, 200, access(30))  # what `gitlab project` reads first
    fake.reply("GET", PROJECT, code, reply)
    return row_of(all_rows(tmp_cfg, repo), CI_ROW)


@pytest.mark.parametrize("reply, status, text", [
    ({"ci_config_path": None}, "ok", ".gitlab-ci.yml"), ({"ci_config_path": ""}, "ok", ".gitlab-ci.yml"),
    ({"ci_config_path": ".gitlab/ci/main.yml"}, "ok", ".gitlab/ci/main.yml"),
    ({"ci_config_path": "build/ci.yml"}, "warn", "add it to `verify.ci_paths`"),
    ({"ci_config_path": ".gitlab/ci/../../build/ci.yml"}, "warn", "add it to `verify.ci_paths`"),
    ({"ci_config_path": "ci.yml@fabrikam/shared"}, "ok", "outside this repository"),
    ({"ci_config_path": "https://ci.example/a.yml"}, "ok", "outside this repository"),
    ({"ci_config_path": "http://ci.example/a.yml"}, "ok", "outside this repository"),
    ({}, "warn", UNREAD), ({"ci_config_path": 3}, "warn", UNREAD), ([], "warn", UNREAD),
])
def test_gitlab_ci_row(reply, status, text, tmp_cfg, repo, fake):
    row = ci_row(tmp_cfg, repo, fake, reply)
    assert row.status == status
    assert text in f"{row.detail} {row.fix}"
    assert status == "ok" or row.fix


@pytest.mark.parametrize("code, kind", [
    (301, "moved"), (401, "auth"), (403, "forbidden"), (404, "not_found"), (429, "throttled"), (503, "server"),
    (418, "refused"),
])
def test_gitlab_ci_row_errors_only_warn(code, kind, tmp_cfg, repo, fake):
    row = ci_row(tmp_cfg, repo, fake, {}, code)
    assert (row.status, row.detail) == ("warn", gitlab_http.MESSAGES[kind])
    assert row.fix


def test_gitlab_ci_row_reads_the_packs_own_ci_paths(tmp_cfg, repo, fake):
    def patch(data: dict) -> None:
        patch_pack(data)
        data["verify"] = {**data.get("verify", {}), "ci_paths": ["build/*.yml"]}

    fake.reply("GET", PROJECT, 200, {"ci_config_path": "build/ci.yml"})
    origin(repo, "https://gitlab.com/fabrikam/api.git")
    gitlab_user("gitlab")
    cfg = load_config(tmp_cfg(patch))
    row = doctor_gitlab.gitlab_ci_row(cfg, connection("env:GL_PAT"), "GL-SENTINEL-TOKEN-4b1e", "fabrikam/api")
    assert (row.name, row.status) == (CI_ROW, "ok")
    assert "build/ci.yml" in row.detail


def test_gitlab_ci_row_prints_the_path_as_one_short_line(tmp_cfg, repo, fake):
    path = "build/a\nfail  forged row\x1b[31m" + "x" * 500
    row = ci_row(tmp_cfg, repo, fake, {"ci_config_path": path})
    assert row.status == "warn" and "build/a fail forged row [31mxxx" in row.detail
    assert "\n" not in row.detail and "\x1b" not in row.detail
    assert len(row.detail) < 260 and "xxx" not in row.fix


def test_gitlab_ci_row_never_shows_the_token(tmp_cfg, repo, fake):
    token = "GL-SENTINEL-TOKEN-4b1e"  # the `repo` fixture's GL_PAT
    row = ci_row(tmp_cfg, repo, fake, {"ci_config_path": f"ci/{token}.yml"})
    assert "[redacted]" in row.detail and token not in repr(row)


def test_no_gitlab_ci_row_on_another_forge(tmp_cfg, repo, fake):
    origin(repo, "https://github.com/fabrikam/app.git")
    write_user(gitlab={"enabled": True, "connections": [CONNECTIONS["gitlab"]]})
    assert CI_ROW not in [c.name for c in run_checks(load(tmp_cfg), repo)]
    assert fake.requests == []


MERGE_ROW = "gitlab merge settings"
MERGE_NAMES = [*NAMES[:-1], MERGE_ROW, NAMES[-1]]
SETTINGS = {"merge_method": "merge", "squash_option": "default_off", "merge_trains_enabled": False}


def merge_row(tmp_cfg, repo: Path, fake, reply: object, method: str = "squash", code: int = 200) -> Check:
    """The `gitlab merge settings` row of a pack that merges the `feature` lane with `method`, when the read of the
    project that it makes is answered with `code` and `reply`."""
    def patch(data: dict) -> None:
        patch_pack(data)
        data["ci"] = {**data.get("ci", {}), "auto_merge": ["feature"], "merge_method": method}

    green(fake)
    fake._replies.pop(("GET", PROJECT))
    fake.reply("GET", PROJECT, 200, access(30))  # what `gitlab project` reads first
    fake.reply("GET", PROJECT, code, reply)
    fake.reply("GET", PROJECT, 200, {"ci_config_path": None})  # what `gitlab ci config` reads last
    origin(repo, "https://gitlab.com/fabrikam/api.git")
    gitlab_user("gitlab")
    rows = [c for c in run_checks(load_config(tmp_cfg(patch)), repo) if c.name.startswith("gitlab ")]
    assert [r.name for r in rows] == MERGE_NAMES  # between `gitlab git auth` and `gitlab ci config`
    assert {request["method"] for request in fake.requests} == {"GET"}
    assert "GL-SENTINEL-TOKEN-4b1e" not in repr(rows)
    return rows[MERGE_NAMES.index(MERGE_ROW)]


@pytest.mark.parametrize("method, theirs", [("merge", "merge"), ("squash", "merge"), ("rebase", "ff")])
def test_merge_settings_that_fit(method, theirs, tmp_cfg, repo, fake):
    row = merge_row(tmp_cfg, repo, fake, {**SETTINGS, "merge_method": theirs}, method)
    assert (row.status, row.detail) == ("ok", f"the project's settings fit `ci.merge_method: {method}`")


@pytest.mark.parametrize("change, method, detail, names", [
    ({"merge_method": "ff"}, "merge",
     "the project's `merge_method` is `ff`, which `ci.merge_method: merge` can't use",
     ["`merge_method`", "`ci.merge_method`"]),
    ({"merge_trains_enabled": True}, "squash", "the project uses merge trains (`merge_trains_enabled: true`)",
     ["`merge_trains_enabled`", "`ci.merge_method`"]),
])
def test_merge_settings_that_do_not_fit(change, method, detail, names, tmp_cfg, repo, fake):
    row = merge_row(tmp_cfg, repo, fake, {**SETTINGS, **change}, method)
    assert (row.status, row.detail) == ("warn", detail)
    assert all(name in row.fix for name in names)


@pytest.mark.parametrize("method, theirs", [("merge", "merge"), ("rebase", "ff")])
def test_merge_settings_that_squash_by_default(method, theirs, tmp_cfg, repo, fake):
    reply = {**SETTINGS, "merge_method": theirs, "squash_option": "default_on"}
    row = merge_row(tmp_cfg, repo, fake, reply, method)
    assert row.status == "warn"
    assert "set to squash" in row.detail and "left for a person" in row.detail
    assert "`squash_option`" in row.fix and "`ci.merge_method: squash`" in row.fix


def test_squash_by_default_fits_a_squash(tmp_cfg, repo, fake):
    assert merge_row(tmp_cfg, repo, fake, {**SETTINGS, "squash_option": "default_on"}).status == "ok"


@pytest.mark.parametrize("reply", [{}, [], {**SETTINGS, "squash_option": "evil"}])
def test_merge_settings_that_cannot_be_read(reply, tmp_cfg, repo, fake):
    row = merge_row(tmp_cfg, repo, fake, reply)
    assert (row.status, row.detail) == ("warn", "couldn't read the merge settings")
    assert row.fix and "evil" not in repr(row)


@pytest.mark.parametrize("code, kind", [
    (401, "auth"), (403, "forbidden"), (404, "not_found"), (429, "throttled"), (503, "server"), (418, "refused"),
])
def test_merge_settings_errors_only_warn(code, kind, tmp_cfg, repo, fake):
    row = merge_row(tmp_cfg, repo, fake, {}, code=code)
    assert (row.status, row.detail) == ("warn", gitlab_http.MESSAGES[kind])
    assert row.fix


# ---------------------------------------------------------------- the rows of a connection that is not saved yet

APP = "/api/v4/projects/fabrikam%2Fapp"
GROUP = "/api/v4/projects/fabrikam"
GROUP_PROJECTS = "/api/v4/groups/fabrikam/projects"
TOKEN = "GL-SENTINEL-TOKEN-4b1e"


def path_row(path: str) -> Check:
    return doctor_gitlab.path_row(connection("env:GL_PAT"), TOKEN, path, DESCRIPTION)


def test_path_row_reads_the_project(fake):
    fake.reply("GET", APP, 200, access(30))
    row = path_row("fabrikam/app")
    assert (row.name, row.status) == ("gitlab project", "ok")
    assert row.detail.startswith("fabrikam/app: ")
    assert [r["path"] for r in fake.requests] == [APP]


def test_path_row_keeps_the_verdict_on_the_project(fake):
    fake.reply("GET", APP, 200, access(20))
    fake.reply("GET", f"{APP}/members/all/7", 200, {"access_level": 20})
    row = path_row("fabrikam/app")
    assert (row.status, row.detail) == ("fail", "fabrikam/app: the role is lower than Developer")
    assert GROUP_PROJECTS not in [r["path"] for r in fake.requests]


def test_path_row_falls_back_to_the_groups_projects(fake):
    fake.reply("GET", GROUP, 404, {})
    fake.reply("GET", GROUP_PROJECTS, 200, [{"id": 1}])
    row = path_row("fabrikam")
    assert (row.name, row.status) == ("gitlab project", "ok")
    assert row.detail.startswith("fabrikam: ")
    assert [r["path"] for r in fake.requests] == [GROUP, GROUP_PROJECTS]
    assert parse_qs(fake.requests[-1]["query"]) == {"include_subgroups": ["true"], "min_access_level": ["30"]}


def test_path_row_with_an_empty_group_fails(fake):
    fake.reply("GET", GROUP, 404, {})
    fake.reply("GET", GROUP_PROJECTS, 200, [])
    row = path_row("fabrikam")
    assert (row.name, row.status) == ("gitlab project", "fail")
    assert row.fix == "give the address of a project under `fabrikam`"


def test_path_row_with_a_group_that_is_not_visible_fails(fake):
    fake.reply("GET", GROUP, 404, {})
    fake.reply("GET", GROUP_PROJECTS, 404, {})
    row = path_row("fabrikam")
    assert (row.status, row.fix) == ("fail", "give the address of a project under `fabrikam`")
    assert [r["path"] for r in fake.requests] == [GROUP, GROUP_PROJECTS]


@pytest.mark.parametrize("body", [{}, None, "x"])
def test_path_row_with_a_group_reply_that_is_no_list_fails(body, fake):
    fake.reply("GET", GROUP, 404, {})
    fake.reply("GET", GROUP_PROJECTS, 200, b"null" if body is None else body)
    row = path_row("fabrikam")
    assert (row.status, row.detail) == ("fail", "fabrikam: " + gitlab_http.MESSAGES["refused"])


@pytest.mark.parametrize("code, status, kind", [(401, "fail", "auth"), (503, "warn", "server")])
def test_path_row_gives_any_other_error_as_the_project_row_does(code, status, kind, fake):
    fake.reply("GET", APP, code, {})
    row = path_row("fabrikam/app")
    assert (row.name, row.status, row.detail) == ("gitlab project", status, "fabrikam/app: " + gitlab_http.MESSAGES[kind])
    assert [r["path"] for r in fake.requests] == [APP]


def test_path_row_gives_an_error_of_the_group_the_same_way(fake):
    fake.reply("GET", GROUP, 404, {})
    fake.reply("GET", GROUP_PROJECTS, 503, {})
    row = path_row("fabrikam")
    assert (row.status, row.detail) == ("warn", "fabrikam: " + gitlab_http.MESSAGES["server"])


def test_path_row_quotes_a_nested_path_whole(fake):
    fake.reply("GET", "/api/v4/groups/fabrikam%2Fteam%2Fapp/projects", 200, [{"id": 1}])
    assert path_row("fabrikam/team/app").status == "ok"
    assert [r["path"] for r in fake.requests] == [
        "/api/v4/projects/fabrikam%2Fteam%2Fapp", "/api/v4/groups/fabrikam%2Fteam%2Fapp/projects"]


@pytest.mark.parametrize("kind", gitlab_http.KINDS)
def test_error_kind_reads_the_fixed_text_back(kind):
    text = gitlab_http.MESSAGES[kind]
    assert doctor_gitlab.error_kind(Check("gitlab project", "warn", text)) == kind
    assert doctor_gitlab.error_kind(Check("gitlab project", "fail", "fabrikam/app: " + text)) == kind


def test_error_kind_reads_a_throttled_wait():
    detail = "fabrikam/app: " + gitlab_http.GitLabError("throttled", 429, 7).message
    assert doctor_gitlab.error_kind(Check("gitlab project", "warn", detail)) == "throttled"


@pytest.mark.parametrize("detail", [
    "the role is lower than Developer", "fabrikam/app: the role is lower than Developer", "",
])
def test_error_kind_of_any_other_row_is_none(detail):
    assert doctor_gitlab.error_kind(Check("gitlab project", "fail", detail)) is None


def test_connect_git_row_uses_the_pasted_token(served, git_call):
    user_config_file().unlink()
    row = doctor_gitlab.connect_git_row(served.work, connection("file"), GL_SENTINEL)
    assert row == Check(ROW, "ok", "git reads origin")  # the remote refuses a call without the header
    assert git_call.argvs[-1][-3:] == ["ls-remote", "origin", "HEAD"]
    assert not user_config_file().exists()


def test_connect_git_row_fails_on_a_rejected_token(served):
    user_config_file().unlink()
    row = doctor_gitlab.connect_git_row(served.work, connection("file"), "wrongtoken0123")
    assert (row.name, row.status, row.fix) == (ROW, "fail", FIX)
    assert row.detail.startswith("git could not read origin: ")
    assert "wrongtoken0123" not in repr(row)


def test_connect_git_row_sends_no_header_for_the_credential_manager(repo, git_call, monkeypatch):
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    row = doctor_gitlab.connect_git_row(repo, connection(git_auth="credential_manager"), GL_SENTINEL)
    assert row == Check(ROW, "ok", "git reads origin")
    assert not [name for name in git_call.envs[-1] if name.startswith("GIT_CONFIG_")]


def test_connect_git_row_shows_no_token(repo, git_call):
    git_call.result = (128, f"fatal: {GL_SENTINEL} refused")
    row = doctor_gitlab.connect_git_row(repo, connection(), GL_SENTINEL)
    assert (row.status, row.detail) == ("fail", "git could not read origin: fatal: [redacted] refused")
    assert GL_SENTINEL not in repr(row)


def test_connect_git_row_never_prompts(repo, git_call, monkeypatch):
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "1")
    doctor_gitlab.connect_git_row(repo, connection(), GL_SENTINEL)
    assert git_call.envs[-1]["GIT_TERMINAL_PROMPT"] == "0"


def test_connect_git_row_with_a_bad_git_config_count_runs_no_git(repo, git_call, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_COUNT", "x")
    row = doctor_gitlab.connect_git_row(repo, connection(), GL_SENTINEL)
    assert (row.name, row.status, row.detail, row.fix) == (ROW, "fail", GIT_CONFIG_COUNT_LINE, FIX)
    assert git_call.argvs == []

"""GitHub Enterprise git over HTTPS (github-enterprise-e2, task 4): the scoped token header of `git_auth.env_for`,
`ghe_source`, `redact` and `explain` for a GHE `https` origin."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import user_config_file
from test_git_auth import (
    GH_SENTINEL,
    SERVER_ROOT,
    Served,
    _http_backend,
    _recording,
    gh_leaks,
    git,
)
from test_git_auth import REJECTED_TEXT as GITHUB_TEXT

from agentflow import claims, ghe_auth, git_auth, github_auth, gitops, integrations_run
from agentflow.gitops import GitError
from agentflow.tests.fake_ado import FakeAdo

GHE_ORIGIN = "https://github.contoso.com/fabrikam/app.git"
GHE_B64 = base64.b64encode(f"x-access-token:{GH_SENTINEL}".encode()).decode("ascii")
GHE_SCOPE = "https://github.contoso.com/"
REJECTED_TEXT = "fatal: Authentication failed for 'https://github.contoso.com/fabrikam/app.git/'"
NO_USER_TEXT = "fatal: could not read Username for 'https://github.contoso.com': terminal prompts disabled"


def write_ghe_user(enabled=True, token="env:MY_GHE", git_auth="token", hostname="github.contoso.com", *,
                   github=True, extra=()) -> None:
    lines = ["github:", f"  enabled: {str(github).lower()}", "azure_devops:", "  enabled: false",
             "github_enterprise:", f"  enabled: {str(enabled).lower()}"]
    rows = []
    if hostname is not None:
        rows.append((hostname, "fabrikam", token, git_auth))
    rows += list(extra)
    if rows:
        lines.append("  connections:")
    for host, org, tok, auth in rows:
        lines += [f"    - hostname: {host}", f"      organization: {org}", f"      token: {tok}",
                  f"      git_auth: {auth}"]
    user_config_file().write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("GIT_CONFIG_COUNT", "AGENTFLOW_TESTING", "AGENTFLOW_GITHUB_GIT_BASE", "AGENTFLOW_GHE_GIT_BASE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MY_GHE", GH_SENTINEL)


@pytest.fixture
def origin(monkeypatch):
    def put(url: str | None) -> None:
        monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: url)

    put(GHE_ORIGIN)
    return put


@pytest.fixture
def reads(monkeypatch):
    """A recorder for `ghe_auth.token`: the connections a token was asked for."""
    asked: list[object] = []

    def token(conn):
        asked.append(conn)
        return GH_SENTINEL

    monkeypatch.setattr(ghe_auth, "token", token)
    return asked


@pytest.fixture
def dropped(monkeypatch):
    """A recorder for `ghe_auth.drop_cached`: the connections whose cached token was dropped."""
    calls: list[object] = []
    monkeypatch.setattr(ghe_auth, "drop_cached", calls.append)
    return calls


def test_env_for_ghe_gives_the_three_variables(origin):
    write_ghe_user()
    env = git_auth.env_for(Path("."))
    assert env["GIT_CONFIG_COUNT"] == "1"
    assert env["GIT_CONFIG_KEY_0"] == "http.https://github.contoso.com/.extraheader"
    value = env["GIT_CONFIG_VALUE_0"]
    assert value.startswith("Authorization: Basic ")
    assert base64.b64decode(value[len("Authorization: Basic "):]).decode() == "x-access-token:" + GH_SENTINEL
    assert set(env) == {"GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0"}


@pytest.mark.parametrize("case", [
    "off", "ssh", "credential_manager", "other_owner", "lookalike", "no_connections",
])
def test_env_for_ghe_is_empty(origin, reads, case):
    url = GHE_ORIGIN
    if case == "off":
        write_ghe_user(enabled=False)
    elif case == "ssh":
        write_ghe_user()
        url = "git@github.contoso.com:fabrikam/app.git"
    elif case == "credential_manager":
        write_ghe_user(git_auth="credential_manager")
    elif case == "other_owner":
        write_ghe_user()
        url = "https://github.contoso.com/other/app.git"
    elif case == "lookalike":
        write_ghe_user()
        url = "https://github.contoso.com.evil.test/fabrikam/app.git"
    else:
        write_ghe_user(hostname=None)
    origin(url)
    assert git_auth.env_for(Path(".")) == {}
    assert reads == []


def test_env_for_ghe_off_loads_nothing_of_ghe():
    code = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "from agentflow import git_auth, integrations_run\n"
        f"integrations_run._origin_url = lambda repo: {GHE_ORIGIN!r}\n"
        "env = git_auth.env_for(Path('.'))\n"
        "print(json.dumps([env, 'agentflow.ghe_auth' in sys.modules]))\n"
    )
    write_ghe_user(enabled=False)
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=SERVER_ROOT,
                          env={**os.environ, "PYTHONPATH": str(SERVER_ROOT)}, timeout=60)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [{}, False]


def test_env_for_ghe_with_github_off(origin):
    write_ghe_user(github=False)
    env = git_auth.env_for(Path("."))
    assert env["GIT_CONFIG_KEY_0"] == f"http.{GHE_SCOPE}.extraheader"


def test_env_for_ghe_appends_after_existing_git_config(origin, monkeypatch):
    write_ghe_user()
    monkeypatch.setenv("GIT_CONFIG_COUNT", "2")
    env = git_auth.env_for(Path("."))
    assert env["GIT_CONFIG_COUNT"] == "3"
    assert env["GIT_CONFIG_KEY_2"] == f"http.{GHE_SCOPE}.extraheader"
    assert "GIT_CONFIG_KEY_0" not in env


def test_env_for_ghe_token_failure_is_loud(origin, monkeypatch):
    write_ghe_user()
    monkeypatch.delenv("MY_GHE")
    with pytest.raises(GitError) as caught:
        git_auth.env_for(Path("."))
    assert "github.contoso.com/fabrikam" in str(caught.value)
    assert GH_SENTINEL not in str(caught.value)


def test_env_for_ghe_unreadable_user_file(origin):
    user_config_file().write_text("github_enterprise: [unclosed\n", encoding="utf-8")
    with pytest.raises(GitError):
        git_auth.env_for(Path("."))


def test_env_for_ghe_never_writes_os_environ(origin):
    write_ghe_user()
    before = dict(os.environ)
    git_auth.env_for(Path("."))
    assert dict(os.environ) == before


def test_ghe_seam_scope(monkeypatch):
    assert git_auth._ghe_seam_scope() is None  # no seam variables at all
    monkeypatch.setenv("AGENTFLOW_GHE_GIT_BASE", "http://127.0.0.1:8123/")
    assert git_auth._ghe_seam_scope() is None  # AGENTFLOW_TESTING is not 1
    monkeypatch.setenv("AGENTFLOW_TESTING", "1")
    assert git_auth._ghe_seam_scope() == "http://127.0.0.1:8123/"
    monkeypatch.setenv("AGENTFLOW_GHE_GIT_BASE", "http://127.0.0.1:65535/")
    assert git_auth._ghe_seam_scope() == "http://127.0.0.1:65535/"
    for bad in ("http://localhost:1/", "http://127.0.0.1:0/", "http://127.0.0.1:70000/", "http://127.0.0.1:80",
                "https://127.0.0.1:80/", "http://127.0.0.1:80/x/", ""):
        monkeypatch.setenv("AGENTFLOW_GHE_GIT_BASE", bad)
        assert git_auth._ghe_seam_scope() is None, bad


def test_env_for_ghe_seam_scope(origin, monkeypatch):
    write_ghe_user()
    monkeypatch.setenv("AGENTFLOW_TESTING", "1")
    monkeypatch.setenv("AGENTFLOW_GHE_GIT_BASE", "http://127.0.0.1:8123/")
    env = git_auth.env_for(Path("."))
    assert env["GIT_CONFIG_KEY_0"] == "http.http://127.0.0.1:8123/.extraheader"


def test_redact_scrubs_the_ghe_header(origin):
    write_ghe_user()
    env = git_auth.env_for(Path("."))
    text = (f"fatal: {GH_SENTINEL} x-access-token:{GH_SENTINEL} {GHE_B64} {GHE_B64.rstrip('=')} "
            f"Authorization: Basic {GHE_B64}")
    out = git_auth.redact(text, env)
    assert not gh_leaks(out)
    assert out.startswith("fatal: [redacted]")


def test_explain_ghe_rejected_names_the_connection_and_drops_the_cache(origin, dropped):
    write_ghe_user()
    env = git_auth.env_for(Path("."))
    out = git_auth.explain(REJECTED_TEXT, env)
    assert out == git_auth.GHE_REJECTED_LINE.format(who="github.contoso.com/fabrikam") + "\n" + REJECTED_TEXT
    assert out.startswith("GitHub Enterprise (github.contoso.com/fabrikam) refused the token")
    assert [conn.organization for conn in dropped] == ["fabrikam"]
    again = git_auth.explain(NO_USER_TEXT, env)  # git's other word for a refused header
    assert again.startswith("GitHub Enterprise (github.contoso.com/fabrikam) refused the token")
    assert len(dropped) == 2


def test_explain_ghe_with_two_connections_names_the_host(origin, dropped):
    write_ghe_user(extra=[("github.contoso.com", "other", "env:MY_GHE", "token")])
    env = git_auth.env_for(Path("."))
    out = git_auth.explain(REJECTED_TEXT, env)
    assert out == git_auth.GHE_REJECTED_LINE.format(who="github.contoso.com") + "\n" + REJECTED_TEXT
    assert sorted(conn.organization for conn in dropped) == ["fabrikam", "other"]


def test_explain_ghe_seam_names_every_connection(origin, dropped, monkeypatch):
    write_ghe_user()
    monkeypatch.setenv("AGENTFLOW_TESTING", "1")
    monkeypatch.setenv("AGENTFLOW_GHE_GIT_BASE", "http://127.0.0.1:8123/")
    env = git_auth.env_for(Path("."))
    text = "fatal: Authentication failed for 'http://127.0.0.1:8123/fabrikam/app.git/'"
    out = git_auth.explain(text, env)
    assert out == git_auth.GHE_REJECTED_LINE.format(who="github.contoso.com/fabrikam") + "\n" + text
    assert len(dropped) == 1


def test_explain_ghe_leaves_other_text_and_github_alone(origin, dropped, monkeypatch):
    write_ghe_user()
    env = git_auth.env_for(Path("."))
    for text in ("fatal: unable to access: Could not resolve host", "", "fatal: repository not found"):
        assert git_auth.explain(text, env) == text
    # a failure for another host is not this connection's
    other = "fatal: Authentication failed for 'https://elsewhere.example/a/b.git/'"
    assert git_auth.explain(other, env) == other
    assert dropped == []
    # the GitHub text with a GitHub env is still GitHub's
    monkeypatch.setattr(github_auth, "forget", lambda: None)
    out = git_auth.explain(GITHUB_TEXT, github_auth.git_env(GH_SENTINEL))
    assert out.startswith("GitHub refused the token")
    assert "Enterprise" not in out
    assert dropped == []


def test_explain_ghe_never_raises(origin, monkeypatch):
    write_ghe_user()
    env = git_auth.env_for(Path("."))

    def boom(conn):
        raise RuntimeError("cache broke")

    monkeypatch.setattr(ghe_auth, "drop_cached", boom)
    assert git_auth.explain(REJECTED_TEXT, env) == REJECTED_TEXT


def test_explain_without_a_ghe_header_imports_nothing_of_ghe():
    code = (
        "import json, sys\n"
        "from agentflow import git_auth\n"
        "env = {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'http.https://dev.azure.com/contoso/.extraheader',\n"
        "       'GIT_CONFIG_VALUE_0': 'Authorization: Basic eA=='}\n"
        "text = \"fatal: Authentication failed for 'https://dev.azure.com/contoso/x/'\"\n"
        "out = git_auth.explain(text, env)\n"
        "print(json.dumps([out == text, 'agentflow.ghe_auth' in sys.modules]))\n"
    )
    write_ghe_user()
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=SERVER_ROOT,
                          env={**os.environ, "PYTHONPATH": str(SERVER_ROOT)}, timeout=60)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [True, False]


@pytest.mark.parametrize(("token", "expected"), [
    ("keychain", "keychain"), ("file", "file"), ("env:MY_GHE", "env"),
])
def test_ghe_source(origin, monkeypatch, token, expected):
    def forbidden(*args, **kwargs):
        raise AssertionError("ghe_source must read nothing")

    monkeypatch.setattr(ghe_auth, "token", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    write_ghe_user(token=token)
    assert git_auth.ghe_source(Path(".")) == expected


def test_ghe_source_credential_manager(origin):
    write_ghe_user(git_auth="credential_manager")
    assert git_auth.ghe_source(Path(".")) == "credential_manager"


def test_ghe_source_is_none_when_it_does_not_apply(origin):
    write_ghe_user(enabled=False)
    assert git_auth.ghe_source(Path(".")) is None
    write_ghe_user()
    origin("git@github.contoso.com:fabrikam/app.git")
    assert git_auth.ghe_source(Path(".")) is None
    origin("https://github.contoso.com/other/app.git")
    assert git_auth.ghe_source(Path(".")) is None
    origin(None)
    assert git_auth.ghe_source(Path(".")) is None


def test_ghe_source_never_raises_on_an_unreadable_user_file(origin):
    user_config_file().write_text("github_enterprise: [unclosed\n", encoding="utf-8")
    assert git_auth.ghe_source(Path(".")) is None


# ---------------------------------------------------------------- real git


@pytest.fixture
def ghe_served(tmp_path, monkeypatch):
    """A work repository whose real `origin` is a smart-HTTP remote that answers 401 without the GHE header, while the
    engine reads `origin` as `GHE_ORIGIN` and the seam points the header's scope at the remote."""
    if not _http_backend():
        pytest.skip("git http-backend is not installed")
    bare = tmp_path / "server" / "repo.git"
    bare.parent.mkdir()
    git(bare.parent, "init", "--bare", "-b", "main", str(bare))
    work = tmp_path / "work"
    work.mkdir()
    git(work, "init", "-b", "main")
    git(work, "config", "user.name", "T")
    git(work, "config", "user.email", "t@example.com")
    (work / "a.txt").write_text("one\n", encoding="utf-8")
    git(work, "add", ".")
    git(work, "commit", "-m", "first")
    sha = git(work, "rev-parse", "HEAD").stdout.strip()
    write_ghe_user()
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    monkeypatch.delenv("GIT_ASKPASS", raising=False)
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: GHE_ORIGIN)
    with FakeAdo() as fake:
        remote = fake.serve_git(bare, auth="Basic " + GHE_B64)
        monkeypatch.setenv("AGENTFLOW_TESTING", "1")
        monkeypatch.setenv("AGENTFLOW_GHE_GIT_BASE", fake.url)
        git(work, "remote", "add", "origin", remote)
        git(work, "config", "credential.helper", "")
        yield Served(bare, work, sha, [])


def test_ghe_token_reaches_a_remote_that_requires_the_header(ghe_served, monkeypatch):
    work = ghe_served.work
    assert git(work, "push", "origin", "main", check=False).returncode != 0
    assert git(work, "ls-remote", "origin", check=False).returncode != 0
    env = {**os.environ, **git_auth.env_for(work)}
    assert git(work, "ls-remote", "origin", env=env).returncode == 0
    with _recording(monkeypatch, ghe_served.argvs):
        gitops.push(work, "main")
        assert git(ghe_served.bare, "rev-parse", "refs/heads/main").stdout.strip() == ghe_served.sha
        assert gitops.sync_branch(work, "main") == ""
        claims._ls_remote(work, "refs/agentflow/claims/x")
    assert not gh_leaks(*ghe_served.argvs)
    assert not gh_leaks((work / ".git" / "config").read_text(encoding="utf-8"))
    assert not gh_leaks((ghe_served.bare / "config").read_text(encoding="utf-8"))
    assert not [name for name in os.environ if name.startswith("GIT_CONFIG_")]
    assert not [name for name, value in os.environ.items() if name != "MY_GHE" and gh_leaks(value)]


def test_ghe_wrong_token_is_explained(ghe_served, monkeypatch):
    monkeypatch.setenv("MY_GHE", "wrongtoken0123")
    line = gitops.sync_branch(ghe_served.work, "main")
    assert line.startswith("GitHub Enterprise (github.contoso.com/fabrikam) refused the token")
    assert "wrongtoken0123" not in line

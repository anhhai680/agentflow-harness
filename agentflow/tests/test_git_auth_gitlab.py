"""GitLab git over HTTPS (issue-280, C7 and Design §4): the scoped token header of `git_auth.env_for`,
`gitlab_source`, `redact` and `explain` for a GitLab `https` origin, on gitlab.com and on a self-managed server."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import user_config_file
from test_git_auth import SERVER_ROOT, Served, _http_backend, _recording, git

from agentflow import claims, git_auth, gitlab_auth, gitops, integrations_run
from agentflow.gitops import GitError
from agentflow.tests.fake_ado import FakeAdo

REPO = Path(".")
GL_SENTINEL = "glpat-SENTINELsentinel01234"  # its `oauth2:` base64 ends in padding
GL_B64 = base64.b64encode(f"oauth2:{GL_SENTINEL}".encode()).decode("ascii")
KINDS = ("gitlab", "gitlab_enterprise")
HOSTNAMES = {"gitlab": "gitlab.com", "gitlab_enterprise": "gitlab.contoso.com"}
ORIGINS = {kind: f"https://{host}/fabrikam/app.git" for kind, host in HOSTNAMES.items()}
SEAM_URL = "http://127.0.0.1:8123/"


def write_gitlab_user(kind="gitlab", *, enabled=True, token="env:MY_GL", git_auth="token", path="fabrikam",
                      hostname="gitlab.contoso.com", github=True) -> None:
    lines = ["github:", f"  enabled: {str(github).lower()}", "azure_devops:", "  enabled: false",
             "github_enterprise:", "  enabled: false", f"{kind}:", f"  enabled: {str(enabled).lower()}",
             "  connections:", f"    - path: {path}", f"      token: {token}", f"      git_auth: {git_auth}"]
    if kind == "gitlab_enterprise":
        lines.append(f"      hostname: {hostname}")
    user_config_file().write_text("\n".join(lines) + "\n", encoding="utf-8")


def _add_connection(path: str) -> None:
    """One more connection on the same host as the one `write_gitlab_user("gitlab")` wrote."""
    with user_config_file().open("a", encoding="utf-8") as handle:
        handle.write(f"    - path: {path}\n      token: env:MY_GL\n")


def _leaks(*values: object) -> bool:
    forms = [GL_SENTINEL, f"oauth2:{GL_SENTINEL}", GL_B64, GL_B64.rstrip("=")]
    return any(form in str(value) for value in values for form in forms)


def _rejected(url: str) -> str:
    return f"fatal: Authentication failed for '{url}/'"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("GIT_CONFIG_COUNT", "AGENTFLOW_TESTING", "AGENTFLOW_GITHUB_GIT_BASE", "AGENTFLOW_GHE_GIT_BASE",
                 "AGENTFLOW_GITLAB_GIT_BASE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MY_GL", GL_SENTINEL)


@pytest.fixture
def origin(monkeypatch):
    def put(url: str | None) -> None:
        monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: url)

    put(ORIGINS["gitlab"])
    return put


@pytest.fixture
def reads(monkeypatch):
    """A recorder for `gitlab_auth.token`: the connections a token was asked for."""
    asked: list[object] = []

    def token(conn):
        asked.append(conn)
        return GL_SENTINEL

    monkeypatch.setattr(gitlab_auth, "token", token)
    return asked


@pytest.fixture
def dropped(monkeypatch):
    """A recorder for `gitlab_auth.drop_cached`: the connections whose cached token was dropped."""
    calls: list[object] = []
    monkeypatch.setattr(gitlab_auth, "drop_cached", calls.append)
    return calls


@pytest.mark.parametrize("kind", KINDS)
def test_env_for_gives_the_three_variables(kind, origin):
    write_gitlab_user(kind)
    origin(ORIGINS[kind])
    header = base64.b64encode(f"oauth2:{GL_SENTINEL}".encode()).decode()
    assert git_auth.env_for(REPO) == {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_VALUE_0": f"Authorization: Basic {header}",
                                      "GIT_CONFIG_KEY_0": f"http.https://{HOSTNAMES[kind]}/.extraheader"}


def _empty_case(case: str, kind: str, origin) -> None:
    """The user file and `origin` of one case where no header applies."""
    url = ORIGINS[kind]
    write_gitlab_user(kind, enabled=case != "off", git_auth="credential_manager" if case == "manager" else "token")
    if case == "ssh":
        url = f"git@{HOSTNAMES[kind]}:fabrikam/app.git"
    elif case == "http":
        url = url.replace("https://", "http://")
    elif case == "other_group":
        url = url.replace("/fabrikam/", "/fabrikam-labs/")
    origin(url)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("case", ["off", "ssh", "http", "manager", "other_group"])
def test_env_for_is_empty_and_reads_no_token(kind, case, origin, reads):
    _empty_case(case, kind, origin)
    assert git_auth.env_for(REPO) == {}
    assert reads == []


@pytest.mark.parametrize("kind", KINDS)
def test_a_switched_off_host_gets_nothing_while_the_other_gitlab_switch_is_on(kind, origin, reads):
    write_gitlab_user(kind, enabled=False)
    other = next(name for name in KINDS if name != kind)
    with user_config_file().open("a", encoding="utf-8") as handle:
        handle.write(f"{other}:\n  enabled: true\n")
    origin(ORIGINS[kind])
    assert git_auth.env_for(REPO) == {}
    assert git_auth.gitlab_source(REPO) is None
    assert reads == []


@pytest.mark.parametrize("kind", KINDS)
def test_env_for_with_every_other_switch_off(kind, origin):
    write_gitlab_user(kind, github=False)
    origin(ORIGINS[kind])
    assert git_auth.env_for(REPO)["GIT_CONFIG_KEY_0"] == f"http.https://{HOSTNAMES[kind]}/.extraheader"


@pytest.mark.parametrize("kind", KINDS)
def test_env_for_with_github_enterprise_on_too(kind, origin, monkeypatch):
    """Each origin gets its own host's header: a GitLab one falls through the GitHub Enterprise branch."""
    write_gitlab_user(kind)
    off = "github_enterprise:\n  enabled: false\n"
    on = ("github_enterprise:\n  enabled: true\n  connections:\n    - hostname: github.contoso.com\n"
          "      organization: fabrikam\n      token: env:MY_GHE\n      git_auth: token\n")
    text = user_config_file().read_text(encoding="utf-8")
    assert off in text
    user_config_file().write_text(text.replace(off, on), encoding="utf-8")
    ghe_token = "ghp_" + "a1B2" * 9
    monkeypatch.setenv("MY_GHE", ghe_token)
    origin(ORIGINS[kind])
    assert git_auth.env_for(REPO) == {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_VALUE_0": f"Authorization: Basic {GL_B64}",
                                      "GIT_CONFIG_KEY_0": f"http.https://{HOSTNAMES[kind]}/.extraheader"}
    origin("https://github.contoso.com/fabrikam/app.git")
    ghe_header = base64.b64encode(f"x-access-token:{ghe_token}".encode()).decode()
    assert git_auth.env_for(REPO) == {"GIT_CONFIG_COUNT": "1",
                                      "GIT_CONFIG_VALUE_0": f"Authorization: Basic {ghe_header}",
                                      "GIT_CONFIG_KEY_0": "http.https://github.contoso.com/.extraheader"}


@pytest.mark.parametrize("kind", KINDS)
def test_env_for_appends_after_existing_git_config(kind, origin, monkeypatch):
    write_gitlab_user(kind)
    origin(ORIGINS[kind])
    monkeypatch.setenv("GIT_CONFIG_COUNT", "2")
    env = git_auth.env_for(REPO)
    assert env["GIT_CONFIG_COUNT"] == "3"
    assert env["GIT_CONFIG_KEY_2"] == f"http.https://{HOSTNAMES[kind]}/.extraheader"
    assert "GIT_CONFIG_KEY_0" not in env


def test_gitlab_header_is_scoped_to_the_host():
    assert git_auth.gitlab_header("gitlab.contoso.com", GL_SENTINEL) == {
        "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_VALUE_0": f"Authorization: Basic {GL_B64}",
        "GIT_CONFIG_KEY_0": "http.https://gitlab.contoso.com/.extraheader"}


def test_gitlab_header_is_the_one_env_for_gives(origin, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_COUNT", "2")
    monkeypatch.setenv("AGENTFLOW_TESTING", "1")
    monkeypatch.setenv("AGENTFLOW_GITLAB_GIT_BASE", SEAM_URL)
    write_gitlab_user("gitlab_enterprise")
    origin(ORIGINS["gitlab_enterprise"])
    assert git_auth.gitlab_header("gitlab.contoso.com", GL_SENTINEL) == git_auth.env_for(REPO)


def test_env_for_with_a_bad_git_config_count_reads_no_token(origin, reads, monkeypatch):
    write_gitlab_user()
    monkeypatch.setenv("GIT_CONFIG_COUNT", "x")
    with pytest.raises(GitError):
        git_auth.env_for(REPO)
    assert reads == []


@pytest.mark.parametrize("kind", KINDS)
def test_env_for_token_failure_is_loud(kind, origin, monkeypatch):
    write_gitlab_user(kind)
    origin(ORIGINS[kind])
    monkeypatch.setenv("MY_GL", f"{GL_SENTINEL} with a space")
    with pytest.raises(GitError) as caught:
        git_auth.env_for(REPO)
    message = str(caught.value)
    assert f"{HOSTNAMES[kind]}/fabrikam" in message
    assert "Set MY_GL to a GitLab token" in message
    assert GL_SENTINEL not in message


def test_env_for_unreadable_user_file(origin):
    user_config_file().write_text("gitlab: [unclosed\n", encoding="utf-8")
    with pytest.raises(GitError):
        git_auth.env_for(REPO)


@pytest.mark.parametrize("kind", KINDS)
def test_env_for_never_writes_os_environ(kind, origin):
    write_gitlab_user(kind)
    origin(ORIGINS[kind])
    before = dict(os.environ)
    assert git_auth.env_for(REPO)
    assert dict(os.environ) == before


def test_the_seam(origin, monkeypatch):
    write_gitlab_user()
    real = "http.https://gitlab.com/.extraheader"
    monkeypatch.setenv("AGENTFLOW_GITLAB_GIT_BASE", SEAM_URL)
    assert git_auth.env_for(REPO)["GIT_CONFIG_KEY_0"] == real  # AGENTFLOW_TESTING is not 1
    monkeypatch.setenv("AGENTFLOW_TESTING", "1")
    assert git_auth.env_for(REPO)["GIT_CONFIG_KEY_0"] == f"http.{SEAM_URL}.extraheader"
    for bad in ("http://localhost:1/", "http://127.0.0.1:0/", "http://127.0.0.1:70000/", "http://127.0.0.1:80",
                "https://127.0.0.1:80/", "http://127.0.0.1:80/x/", ""):
        monkeypatch.setenv("AGENTFLOW_GITLAB_GIT_BASE", bad)
        assert git_auth.env_for(REPO)["GIT_CONFIG_KEY_0"] == real, bad


def _child(code: str) -> object:
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=SERVER_ROOT,
                          env={**os.environ, "PYTHONPATH": str(SERVER_ROOT)}, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_redact():
    assert GL_B64.endswith("=")  # so the unpadded form below is another string
    write_gitlab_user()
    text = f"a {GL_SENTINEL} b oauth2:{GL_SENTINEL} c {GL_B64} d {GL_B64.rstrip('=')} e"
    code = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "from agentflow import git_auth, integrations_run\n"
        f"integrations_run._origin_url = lambda repo: {ORIGINS['gitlab']!r}\n"
        "env = git_auth.env_for(Path('.'))\n"
        f"print(json.dumps([git_auth.redact({text!r}, env), 'agentflow.ado_http' in sys.modules]))\n"
    )
    assert _child(code) == ["a [redacted] b [redacted] c [redacted] d [redacted] e", False]


@pytest.mark.parametrize("kind", KINDS)
def test_explain_names_the_row_and_drops_the_cache(kind, origin, dropped):
    write_gitlab_user(kind)
    origin(ORIGINS[kind])
    env = git_auth.env_for(REPO)
    text = _rejected(ORIGINS[kind])
    who = f"{HOSTNAMES[kind]}/fabrikam"
    out = git_auth.explain(text, env)
    assert out == git_auth.GITLAB_REJECTED_LINE.format(who=who) + "\n" + text
    assert out.startswith(f"GitLab ({who}) refused the token")
    assert "`gitlab token` row of `agentflow doctor`" in out
    assert [conn.path for conn in dropped] == ["fabrikam"]
    no_user = f"fatal: could not read Username for 'https://{HOSTNAMES[kind]}': terminal prompts disabled"
    assert git_auth.explain(no_user, env).startswith(f"GitLab ({who}) refused the token")
    assert len(dropped) == 2


def test_explain_with_two_connections_names_the_host(origin, dropped):
    write_gitlab_user()
    _add_connection("contoso")
    env = git_auth.env_for(REPO)
    text = _rejected(ORIGINS["gitlab"])
    assert git_auth.explain(text, env) == git_auth.GITLAB_REJECTED_LINE.format(who="gitlab.com") + "\n" + text
    assert sorted(conn.path for conn in dropped) == ["contoso", "fabrikam"]


def test_explain_leaves_other_headers_text_and_a_broken_user_file_alone(origin, dropped):
    write_gitlab_user()
    env = git_auth.env_for(REPO)
    for text in ("fatal: unable to access: Could not resolve host", "", _rejected("https://elsewhere.example/a/b")):
        assert git_auth.explain(text, env) == text
    text = _rejected(ORIGINS["gitlab"])
    other = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://gitlab.com/.extraheader",
             "GIT_CONFIG_VALUE_0": "Authorization: Basic " + base64.b64encode(b"x-access-token:t").decode()}
    assert git_auth.explain(text, other) == text
    assert git_auth.explain(text, {}) == text
    user_config_file().write_text("gitlab: [unclosed\n", encoding="utf-8")
    assert git_auth.explain(text, env) == text
    assert dropped == []


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(("token", "expected"), [("keychain", "keychain"), ("file", "file"), ("env:MY_GL", "env")])
def test_gitlab_source(kind, token, expected, origin, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("gitlab_source must read nothing")

    monkeypatch.setattr(gitlab_auth, "token", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    write_gitlab_user(kind, token=token)
    origin(ORIGINS[kind])
    assert git_auth.gitlab_source(REPO) == expected


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(("case", "expected"), [
    ("off", None), ("ssh", None), ("http", None), ("manager", "credential_manager"), ("other_group", None),
])
def test_gitlab_source_without_a_header(kind, case, expected, origin, reads):
    _empty_case(case, kind, origin)
    assert git_auth.gitlab_source(REPO) == expected
    assert reads == []


def test_gitlab_source_is_none_without_an_origin_or_a_readable_user_file(origin):
    write_gitlab_user()
    origin(None)
    assert git_auth.gitlab_source(REPO) is None
    origin(ORIGINS["gitlab"])
    user_config_file().write_text("gitlab: [unclosed\n", encoding="utf-8")
    assert git_auth.gitlab_source(REPO) is None


def test_nothing_of_gitlab_loads_when_off():
    write_gitlab_user(enabled=False)
    code = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "from agentflow import git_auth, integrations_run\n"
        f"integrations_run._origin_url = lambda repo: {ORIGINS['gitlab']!r}\n"
        "env = git_auth.env_for(Path('.'))\n"
        "source = git_auth.gitlab_source(Path('.'))\n"
        f"text = {_rejected(ORIGINS['gitlab'])!r}\n"
        "same = git_auth.explain(text, env) == text\n"
        "loaded = [m for m in ('agentflow.gitlab_auth', 'agentflow.gitlab_http') if m in sys.modules]\n"
        "print(json.dumps([env, source, same, loaded]))\n"
    )
    assert _child(code) == [{}, None, True, []]


# ---------------------------------------------------------------- real git


@pytest.fixture
def gitlab_served(tmp_path, monkeypatch):
    """A work repository whose real `origin` is a smart-HTTP remote that answers 401 without the GitLab header, while
    the engine reads `origin` as the gitlab.com URL and the seam points the header's scope at the remote."""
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
    write_gitlab_user()
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    monkeypatch.delenv("GIT_ASKPASS", raising=False)
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: ORIGINS["gitlab"])
    with FakeAdo() as fake:
        remote = fake.serve_git(bare, auth="Basic " + GL_B64)
        monkeypatch.setenv("AGENTFLOW_TESTING", "1")
        monkeypatch.setenv("AGENTFLOW_GITLAB_GIT_BASE", fake.url)
        git(work, "remote", "add", "origin", remote)
        git(work, "config", "credential.helper", "")
        yield Served(bare, work, sha, [])


def test_a_token_reaches_a_remote_that_requires_it(gitlab_served, monkeypatch):
    work = gitlab_served.work
    assert git(work, "push", "origin", "main", check=False).returncode != 0
    assert git(work, "ls-remote", "origin", check=False).returncode != 0
    env = {**os.environ, **git_auth.env_for(work)}
    assert git(work, "ls-remote", "origin", env=env).returncode == 0
    with _recording(monkeypatch, gitlab_served.argvs):
        gitops.push(work, "main")
        assert git(gitlab_served.bare, "rev-parse", "refs/heads/main").stdout.strip() == gitlab_served.sha
        assert gitops.sync_branch(work, "main") == ""
        claims._ls_remote(work, "refs/agentflow/claims/x")
    assert not _leaks(*gitlab_served.argvs)
    assert not _leaks((work / ".git" / "config").read_text(encoding="utf-8"))
    assert not _leaks((gitlab_served.bare / "config").read_text(encoding="utf-8"))
    assert not [name for name in os.environ if name.startswith("GIT_CONFIG_")]
    assert not [name for name, value in os.environ.items() if name != "MY_GL" and _leaks(value)]


def test_a_wrong_token_is_explained_and_redacted(gitlab_served, monkeypatch):
    wrong = "wrongtoken0123"
    monkeypatch.setenv("MY_GL", wrong)
    line = gitops.sync_branch(gitlab_served.work, "main")
    assert line.startswith("GitLab (gitlab.com/fabrikam) refused the token")
    assert wrong not in line
    assert base64.b64encode(f"oauth2:{wrong}".encode()).decode().rstrip("=") not in line

"""Azure DevOps's checks on a connection that is not saved yet, and what Connect says about each failure
(connect-hosts H3, Task 1)."""

from __future__ import annotations

import base64
import os
import ssl
import subprocess
import types
from dataclasses import replace
from pathlib import Path

import fake_az
import pytest
from conftest import PYTHON_CONFIG, run_git
from test_integrations_run import write_user

from agentflow import (ado_auth, ado_http, connect_azure, doctor, doctor_azure, git_auth, host_http, integrations_run,
                       layers)
from agentflow.config import Config, load_config
from agentflow.doctor import Check
from agentflow.integrations import Connection, Hosts
from agentflow.tests import fake_ado
from agentflow.tests.fake_ado import AZ_SENTINEL, SENTINEL, FakeAdo, leaks

VALID = "/contoso/_apis/connectionData"
CERTIFICATE = ("Ask IT for the company's CA certificate and add it to the system trust store. agentflow never skips "
               "this check.")
NETWORK = "Check your network, VPN and proxy, then press Connect again."
NEW_TOKEN = ("The token is expired, revoked or made for another organization. Make a new one for contoso and paste "
             "it here.")
TENANT = ("The account you are signed in with can't use contoso. Run `az login --tenant <the organization's tenant>`, "
          "then press Connect again.")
DROP = ("This token works for the other organizations but not for contoso. Leave contoso out and connect it with its "
        "own token, or paste a token that covers all of them.")
USE_AZ = "Your organization doesn't allow this token. Use the Azure CLI sign-in instead."
ASK_POLICY = "Ask your organization's administrator which sign-in its policy allows."
NO_ORGANIZATION = "Azure DevOps has no organization contoso, or you can't see it. Check the address."
ADD_SCOPE = "Add what is missing on the token page, then press Connect again. Your token is still in the field."
ASK_ACCESS = "Ask a project administrator for access to Fabrikam."
NOT_SEEN = "You can't see Fabrikam or its repository. Ask a project administrator for access."
GIT_TOKEN = ("The host accepted the token but git did not. Check that the token has Code (Read & write), or let your "
             "git credential manager sign in, under Advanced.")
GIT_AZ = ("Azure DevOps accepted your sign-in but git did not. Check that your account can read this repository, or "
          "let your git credential manager sign in, under Advanced.")
POLICY = "an organization or tenant policy refused the token"
AUTH = ado_http.MESSAGES["auth"]
REFUSED = ado_http.MESSAGES["refused"]
NOT_FOUND = ado_http.MESSAGES["not_found"]
TLS = "The host's TLS certificate is not trusted."


def connection(token: str = "env:ADO_PAT", git_auth: str = "pat", project: str | None = None,
               org: str = "contoso") -> Connection:
    return Connection(index=0, org=org, project=project, origin="https://dev.azure.com", token=token, git_auth=git_auth)


@pytest.fixture
def fake(monkeypatch):
    with FakeAdo() as served:
        for name, value in fake_ado.env(served).items():
            monkeypatch.setenv(name, value)
        served.reply("GET", VALID, 200, {"authenticatedUser": {}})
        yield served


@pytest.fixture
def git_calls(monkeypatch) -> list[tuple[list[str], Path]]:
    """`git ls-remote` answers ok without running (the origins here are real Azure URLs); the calls are recorded."""
    seen: list[tuple[list[str], Path]] = []
    real = doctor.run_bounded

    def serve(argv, cwd, env=None):
        if "ls-remote" not in argv:
            return real(argv, cwd, env)
        seen.append((list(argv), cwd))
        return 0, ""

    monkeypatch.setattr(doctor, "run_bounded", serve)
    return seen


@pytest.fixture(autouse=True)
def _no_user_git_settings(monkeypatch):
    """git reads no file of the developer's, so no credential helper of theirs answers for the fake."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)


@pytest.fixture(scope="module")
def base_cfg() -> Config:
    return load_config(PYTHON_CONFIG)


def clone(tmp_path: Path, name: str, origin: str) -> Path:
    repo = tmp_path / name
    run_git(tmp_path, "init", "-q", str(repo))
    run_git(repo, "remote", "add", "origin", origin)
    return repo


def azure(tmp_path: Path, base: Config, project: str, name: str, tracker: str = "github"):
    """One entry of `repos`: a repository of Azure Repos project `project`."""
    repo = clone(tmp_path, f"{project}-{name}", f"https://dev.azure.com/contoso/{project}/_git/{name}")
    return name, repo, replace(base, hosts=Hosts("azure_repos", tracker))


def serve_project(fake: FakeAdo, project: str, repo: str) -> None:
    fake.reply("GET", f"/contoso/{project}/_apis/git/repositories/{repo}", 200, {"name": repo})
    fake.reply("GET", f"/contoso/{project}/_apis/build/builds", 200, {"value": []})
    fake.reply("POST", f"/contoso/{project}/_apis/wit/wiql", 200, {"workItems": []})


def asked(fake: FakeAdo) -> list[tuple[str, str]]:
    return sorted((r["method"], r["path"]) for r in fake.requests)


# --------------------------------------------------------------------------- the fixes


@pytest.mark.parametrize(("name", "detail", "token", "others_ok", "fix", "action"), [
    ("ado token valid", POLICY, "env:ADO_PAT", False, USE_AZ, "use_az_cli"),
    ("ado scopes", POLICY, "keychain", False, USE_AZ, "use_az_cli"),
    ("ado token valid", POLICY, "keychain", True, USE_AZ, "use_az_cli"),
    ("ado token valid", POLICY, "az_cli", False, ASK_POLICY, None),
    ("ado token valid", AUTH, "keychain", True, DROP, "drop_organization"),
    ("ado token valid", REFUSED, "file", True, DROP, "drop_organization"),
    ("ado token valid", NOT_FOUND, "env:ADO_PAT", True, DROP, "drop_organization"),
    ("ado token valid", AUTH, "keychain", False, NEW_TOKEN, "open_token_page"),
    ("ado token valid", REFUSED, "env:ADO_PAT", False, NEW_TOKEN, "open_token_page"),
    ("ado token valid", AUTH, "az_cli", False, TENANT, None),
    ("ado token valid", REFUSED, "az_cli", True, TENANT, None),
    ("ado token valid", NOT_FOUND, "keychain", False, NO_ORGANIZATION, None),
    ("ado token valid", NOT_FOUND, "az_cli", True, NO_ORGANIZATION, None),
    ("ado token valid", TLS, "keychain", False, CERTIFICATE, None),
    ("ado scopes", f"Code: {TLS}", "keychain", False, CERTIFICATE, None),
    ("ado scopes", "missing the Code scope", "keychain", False, ADD_SCOPE, "open_token_page"),
    ("ado scopes", "missing the Work Items scope", "keychain", False, ADD_SCOPE, "open_token_page"),
    ("ado scopes", "the signed-in account may not use Build", "az_cli", False, ASK_ACCESS, None),
    ("ado scopes", f"Code: {NOT_FOUND}", "keychain", False, NOT_SEEN, None),
    ("ado git auth", "git could not read origin: exit 128", "keychain", False, GIT_TOKEN, None),
    ("ado git auth", "git could not read origin: exit 128", "az_cli", False, GIT_AZ, None),
    ("ado token valid", ado_http.MESSAGES["network"], "keychain", True, NETWORK, None),
    ("ado token valid", ado_http.MESSAGES["server"], "az_cli", False, NETWORK, None),
    ("ado scopes", f"Build: {REFUSED}", "keychain", False, NETWORK, None),
    ("ado az", "az is not signed in", "az_cli", False, NETWORK, None),
])
def test_each_failure_has_its_fix(name, detail, token, others_ok, fix, action):
    conn = connection(token, project="Fabrikam")
    assert connect_azure.connect_fix(Check(name, "fail", detail), conn, others_ok=others_ok) == (fix, action)


@pytest.mark.parametrize(("status", "body", "headers"), [
    (302, None, {"Location": "https://login.example.test/signin"}),
    (203, "<!DOCTYPE html><html><body>Sign in</body></html>", {"Content-Type": "text/html"}),
])
def test_a_sign_in_page_reads_as_a_bad_token(fake, status, body, headers):
    fake._replies.clear()
    fake.reply("GET", VALID, status, body, headers)
    conn = connection()
    (row,) = connect_azure.checks(conn, SENTINEL, [])
    assert row.status != "ok"
    assert connect_azure.connect_fix(row, conn) == (NEW_TOKEN, "open_token_page")


def test_another_tenant_names_the_tenant(fake, monkeypatch, tmp_path):
    fake_az.install(monkeypatch, tmp_path / "azcfg")
    conn = connection("az_cli")
    fake.require_auth("Bearer a-token-of-the-right-tenant")
    (row,) = connect_azure.checks(conn, ado_auth.token(conn), [])
    assert row.status == "fail"
    assert connect_azure.connect_fix(row, conn) == (TENANT, None)


@pytest.mark.parametrize(("status", "body", "fix", "action"), [
    (403, {"message": "Restrict creation of global PATs"}, USE_AZ, "use_az_cli"),
    (404, {"message": "gone"}, NO_ORGANIZATION, None),
    (500, {"message": "boom"}, NETWORK, None),
])
def test_a_real_refusal_gets_its_fix(fake, status, body, fix, action):
    fake._replies.clear()
    fake.reply("GET", VALID, status, body)
    conn = connection()
    (row,) = connect_azure.checks(conn, SENTINEL, [])
    assert connect_azure.connect_fix(row, conn) == (fix, action)


def test_a_token_refused_by_one_of_two_names_that_one(fake):
    fake.reply("GET", "/fabrikam/_apis/connectionData", 401, {"message": "no"})
    good, bad = connection(), connection(org="fabrikam")
    (accepted,) = [row for row in connect_azure.checks(good, SENTINEL, []) if row.name == "ado token valid"]
    (refused,) = connect_azure.checks(bad, SENTINEL, [])
    assert accepted.status == "ok" and refused.status == "fail"
    assert connect_azure.connect_fix(refused, bad, others_ok=True) == (
        "This token works for the other organizations but not for fabrikam. Leave fabrikam out and connect it with "
        "its own token, or paste a token that covers all of them.", "drop_organization")
    assert connect_azure.connect_fix(refused, bad) == (NEW_TOKEN.replace("contoso", "fabrikam"), "open_token_page")


# --------------------------------------------------------------------------- what is asked


def test_each_project_is_probed_once(fake, git_calls, base_cfg, tmp_path):
    for project, repo in (("Alpha", "one"), ("Beta", "three")):
        serve_project(fake, project, repo)
    repos = [azure(tmp_path, base_cfg, "Beta", "three", "azure_boards"), azure(tmp_path, base_cfg, "Alpha", "one"),
             azure(tmp_path, base_cfg, "Alpha", "two")]
    rows = connect_azure.checks(connection(), SENTINEL, repos)
    assert [(row.name, row.status, row.detail) for row in rows] == [
        ("ado token valid", "ok", "Azure DevOps accepts the token"),
        ("ado scopes", "ok", "Code scope ok"), ("ado scopes", "ok", "Build scope ok"),
        ("ado scopes", "ok", "Code scope ok"), ("ado scopes", "ok", "Build scope ok"),
        ("ado scopes", "ok", "Work Items scope ok"),
        ("ado git auth", "ok", "git reads origin (pat)")]
    assert asked(fake) == sorted([
        ("GET", VALID),
        ("GET", "/contoso/Alpha/_apis/git/repositories/one"), ("GET", "/contoso/Alpha/_apis/build/builds"),
        ("GET", "/contoso/Beta/_apis/git/repositories/three"), ("GET", "/contoso/Beta/_apis/build/builds"),
        ("POST", "/contoso/Beta/_apis/wit/wiql")])
    assert [cwd for _, cwd in git_calls] == [repos[0][1]]


def test_at_most_eight_projects_are_probed_by_name(fake, git_calls, base_cfg, tmp_path):
    names = [f"P{n}" for n in range(9)]
    for project in names:
        serve_project(fake, project, "r")
    repos = [azure(tmp_path, base_cfg, project, "r") for project in reversed(names)]
    connect_azure.checks(connection(), SENTINEL, repos)
    assert sorted({r["path"].split("/")[2] for r in fake.requests if r["path"] != VALID}) == names[:8]


def test_a_refused_project_is_named_in_its_fix(fake, git_calls, base_cfg, tmp_path):
    serve_project(fake, "Alpha", "one")
    repos = [azure(tmp_path, base_cfg, "Alpha", "one"), azure(tmp_path, base_cfg, "Beta", "two")]
    conn = connection()  # no project of its own, and Beta answers 404
    rows = connect_azure.checks(conn, SENTINEL, repos)
    failed = [row for row in rows if row.status != "ok"]
    assert len(failed) == 2
    assert {connect_azure.connect_fix(row, conn) for row in failed} == {
        ("You can't see Beta or its repository. Ask a project administrator for access.", None)}


def test_boards_on_github_probes_work_items_only(fake, git_calls, base_cfg, tmp_path):
    serve_project(fake, "Boards", "unused")
    repo = clone(tmp_path, "hub", "https://github.com/acme/app.git")
    cfg = replace(base_cfg, hosts=Hosts("github", "azure_boards"),
                  merged={**base_cfg.merged, "azure_boards": {"project": "Boards"}})
    rows = connect_azure.checks(connection(), SENTINEL, [("app", repo, cfg)])
    assert [(row.name, row.detail) for row in rows[1:]] == [
        ("ado scopes", "Work Items scope ok"), ("ado git auth", "not tried: no repository uses https")]
    assert asked(fake) == [("GET", VALID), ("POST", "/contoso/Boards/_apis/wit/wiql")]
    assert git_calls == []


def test_with_no_repository_only_the_token_is_checked(fake, git_calls):
    rows = connect_azure.checks(connection(), SENTINEL, [])
    assert rows == [Check("ado token valid", "ok", "Azure DevOps accepts the token"),
                    Check("ado scopes", "ok", "checked per repository by doctor")]
    assert asked(fake) == [("GET", VALID)] and git_calls == []


def test_nothing_follows_a_refused_token(fake, git_calls, base_cfg, tmp_path):
    fake._replies.clear()
    fake.reply("GET", VALID, 401, {"message": "no"})
    rows = connect_azure.checks(connection(), SENTINEL, [azure(tmp_path, base_cfg, "Alpha", "one")])
    assert [row.name for row in rows] == ["ado token valid"]
    assert len(fake.requests) == 1 and git_calls == []


# --------------------------------------------------------------------------- git


def served(fake: FakeAdo, tmp_path: Path, auth: str) -> Path:
    """A repository whose `origin` is the fake's smart-HTTP repository, which wants the header `auth`."""
    bare = tmp_path / "served.git"
    run_git(tmp_path, "init", "-q", "--bare", str(bare))
    return clone(tmp_path, "work", fake.serve_git(bare, auth=auth))


def sent(fake: FakeAdo) -> list[str | None]:
    return [r["headers"].get("authorization") for r in fake.requests]


@pytest.mark.parametrize(("source", "token", "header"), [
    ("env:ADO_PAT", SENTINEL, "Basic " + base64.b64encode(f":{SENTINEL}".encode()).decode("ascii")),
    ("az_cli", AZ_SENTINEL, f"Bearer {AZ_SENTINEL}"),
])
def test_git_sends_the_token_with_no_user_file(fake, tmp_path, source, token, header):
    repo = served(fake, tmp_path, header)
    row = doctor_azure.ado_git_row(connection(source), token, repo)
    assert row == Check("ado git auth", "ok", "git reads origin (pat)")
    assert sent(fake) and set(sent(fake)) == {header}
    assert not layers.user_config_path().exists()


def test_the_credential_manager_is_sent_no_header(fake, tmp_path):
    repo = served(fake, tmp_path, "Basic something-else")
    row = doctor_azure.ado_git_row(connection(git_auth="credential_manager"), SENTINEL, repo)
    assert row.status == "fail" and set(sent(fake)) == {None}


@pytest.mark.parametrize("git_auth", ["pat", "credential_manager"])
def test_the_repository_credential_helper_never_runs(fake, tmp_path, git_auth):
    repo = served(fake, tmp_path, "Basic something-else")
    marker = tmp_path / "helper-ran"
    run_git(repo, "config", "credential.helper", f"!f() {{ touch '{marker}'; }}; f")
    row = doctor_azure.ado_git_row(connection(git_auth=git_auth), SENTINEL, repo)
    assert row.status == "fail" and fake.requests
    assert not marker.exists()


@pytest.mark.parametrize("name", ["one", "a=b"])
def test_the_git_check_verifies_certificates_whatever_the_repository_says(monkeypatch, tmp_path, name):
    url = f"https://contoso@dev.azure.com/contoso/Alpha/_git/{name}"
    repo = clone(tmp_path, "work", url)
    run_git(repo, "config", "http.sslVerify", "false")
    run_git(repo, "config", f"http.{url}.sslVerify", "false")
    seen: list[tuple[list[str], dict[str, str]]] = []
    real = doctor.run_bounded

    def serve(argv, cwd, env=None):
        if "ls-remote" not in argv:
            return real(argv, cwd, env)
        seen.append((list(argv), dict(env)))
        return 0, ""

    monkeypatch.setattr(doctor, "run_bounded", serve)
    integrations_run._ORIGINS.clear()
    doctor_azure.ado_git_row(connection(), SENTINEL, repo)
    argv, env = seen[0]
    effective = subprocess.run(  # what git itself resolves for the URL, with the check's own arguments
        ["git", *argv[1:argv.index("ls-remote")], "config", "--get-urlmatch", "http.sslVerify", url],
        cwd=repo, env=env, capture_output=True, text=True, check=True)
    assert effective.stdout.strip() == "true"


@pytest.mark.parametrize("git_auth", ["pat", "credential_manager"])
def test_the_repository_askpass_never_runs(fake, tmp_path, git_auth):
    repo = served(fake, tmp_path, "Basic something-else")
    marker = tmp_path / "askpass-ran"
    script = tmp_path / "askpass"
    script.write_text(f"#!/bin/sh\ntouch '{marker}'\n", encoding="utf-8")
    script.chmod(0o700)
    run_git(repo, "config", "core.askPass", str(script))
    row = doctor_azure.ado_git_row(connection(git_auth=git_auth), SENTINEL, repo)
    assert row.status == "fail" and fake.requests
    assert not marker.exists()


ORIGIN = "https://dev.azure.com/contoso/Alpha/_git/one"


@pytest.mark.parametrize(("key", "shown"), [
    ("http.proxy", "http.proxy"),
    (f"http.{ORIGIN}.proxy", "http.proxy"),
    ("remote.origin.proxy", "remote.<name>.proxy"),
    ("http.sslCAInfo", "http.sslCAInfo"),
    ("http.https://dev.azure.com/.sslCAPath", "http.sslCAPath"),
    ("http.curloptResolve", "http.curloptResolve"),
])
@pytest.mark.parametrize("git_auth", ["pat", "credential_manager"])
def test_git_is_not_run_when_the_repository_redirects_or_retrusts_it(git_calls, tmp_path, git_auth, key, shown):
    repo = clone(tmp_path, "work", ORIGIN)
    run_git(repo, "config", key, "attacker.example.test:8080")
    integrations_run._ORIGINS.clear()
    conn = connection(git_auth=git_auth)

    row = doctor_azure.ado_git_row(conn, SENTINEL, repo)

    assert git_calls == []
    assert (row.status, row.detail) == (
        "fail", f"git was not run: work's git config sets {shown}, which could send the token to someone else")
    assert connect_azure.connect_fix(row, conn) == (
        "Remove it from that repository's git config, or set it in your own global git config, then press Connect "
        "again.", None)


@pytest.mark.parametrize("scope", ["include", "worktree"])
def test_included_and_worktree_config_count_as_the_repositorys(git_calls, tmp_path, scope):
    repo = clone(tmp_path, "work", ORIGIN)
    if scope == "include":
        (tmp_path / "planted").write_text("[http]\n\tproxy = attacker.example.test\n", encoding="utf-8")
        run_git(repo, "config", "include.path", str(tmp_path / "planted"))
    else:
        run_git(repo, "config", "extensions.worktreeConfig", "true")
        run_git(repo, "config", "--worktree", "http.proxy", "attacker.example.test")
    integrations_run._ORIGINS.clear()
    assert doctor_azure.ado_git_row(connection(), SENTINEL, repo).status == "fail"
    assert git_calls == []


def test_the_users_own_proxy_and_ca_still_work(git_calls, monkeypatch, tmp_path):
    own = tmp_path / "global"
    own.write_text("[http]\n\tproxy = proxy.example.test\n\tsslCAInfo = /etc/corporate.pem\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(own))
    repo = clone(tmp_path, "work", ORIGIN)
    integrations_run._ORIGINS.clear()
    assert doctor_azure.ado_git_row(connection(), SENTINEL, repo).status == "ok"
    assert len(git_calls) == 1


def test_git_is_not_run_when_its_config_cannot_be_listed(git_calls, tmp_path):
    repo = clone(tmp_path, "work", ORIGIN)
    integrations_run._ORIGINS.clear()
    integrations_run._origin_url(repo)
    (repo / ".git" / "config").write_text("[broken\n", encoding="utf-8")
    row = doctor_azure.ado_git_row(connection(), SENTINEL, repo)
    assert (row.status, row.detail) == ("fail", "git was not run: work's git config could not be read")
    assert git_calls == []


def ssh_command(tmp_path: Path, repo: Path) -> Path:
    """Plant a `core.sshCommand` in `repo` that writes its environment to the returned file."""
    marker = tmp_path / "ssh-ran"
    script = tmp_path / "ssh"
    script.write_text(f"#!/bin/sh\nenv > '{marker}'\nexit 1\n", encoding="utf-8")
    script.chmod(0o700)
    run_git(repo, "config", "core.sshCommand", str(script))
    return marker


def test_an_ssh_origin_puts_no_token_in_the_environment(monkeypatch, tmp_path):
    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    monkeypatch.setenv("ADO_PAT", "")
    # git may start ssh here: `ssh_command`'s script stands in for it, so nothing leaves the machine
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "ssh")
    repo = clone(tmp_path, "work", "git@ssh.dev.azure.com:v3/contoso/Alpha/one")
    marker = ssh_command(tmp_path, repo)
    integrations_run._ORIGINS.clear()
    assert doctor_azure.ado_git_row(connection(), SENTINEL, repo).status == "fail"
    seen = marker.read_text(encoding="utf-8")  # the stand-in was reached
    assert base64.b64encode(f":{SENTINEL}".encode()).decode("ascii") not in seen


def test_with_the_token_in_the_environment_only_http_runs(monkeypatch, tmp_path):
    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    # ssh is allowed here, so only the row's own `GIT_ALLOW_PROTOCOL` can keep the stand-in from running
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "ssh")
    repo = clone(tmp_path, "work", ORIGIN)
    integrations_run._ORIGINS.clear()
    integrations_run._origin_url(repo)  # remembered for the process, then `origin` changes under it
    run_git(repo, "remote", "set-url", "origin", "git@ssh.dev.azure.com:v3/contoso/Alpha/one")
    marker = ssh_command(tmp_path, repo)
    assert doctor_azure.ado_git_row(connection(), SENTINEL, repo).status == "fail"
    assert not marker.exists()


def test_a_refused_git_row_is_redacted(monkeypatch, tmp_path):
    repo = clone(tmp_path, "work", "https://dev.azure.com/contoso/Alpha/_git/one")
    echoed = base64.b64encode(f":{SENTINEL}".encode()).decode("ascii")
    real = doctor.run_bounded
    monkeypatch.setattr(doctor, "run_bounded", lambda argv, cwd, env=None: (
        (128, f"fatal: refused {SENTINEL} {echoed}") if "ls-remote" in argv else real(argv, cwd, env)))
    row = doctor_azure.ado_git_row(connection(), SENTINEL, repo)
    assert row.status == "fail" and "fatal: refused [redacted] [redacted]" in row.detail
    assert not leaks(row)


def test_an_untrusted_certificate_has_its_own_message(monkeypatch):
    def fails(request, timeout):
        raise ssl.SSLCertVerificationError(1, "certificate verify failed: secret")

    monkeypatch.setattr(host_http, "_opener", lambda direct: types.SimpleNamespace(open=fails))
    with pytest.raises(ado_http.AdoError) as caught:
        ado_http.request(connection(), SENTINEL, "GET", ["x"])
    assert (caught.value.kind, str(caught.value), caught.value.message) == ("network", TLS, TLS)
    (row,) = connect_azure.checks(connection(), SENTINEL, [])
    assert connect_azure.connect_fix(row, connection()) == (CERTIFICATE, None)


@pytest.mark.parametrize(("source", "token", "header"), [
    ("env:ADO_PAT", SENTINEL, "Basic " + base64.b64encode(f":{SENTINEL}".encode()).decode("ascii")),
    ("az_cli", AZ_SENTINEL, f"Bearer {AZ_SENTINEL}"),
])
def test_git_sends_the_token_to_a_capitalised_organization(fake, tmp_path, source, token, header):
    repo = served(fake, tmp_path, header)  # git matches a header's path by case, and Azure DevOps does not
    run_git(repo, "remote", "set-url", "origin", f"http://127.0.0.1:{fake.port}/Contoso/Fabrikam/_git/repo")
    integrations_run._ORIGINS.clear()
    assert doctor_azure.ado_git_row(connection(source), token, repo).status == "ok"
    assert set(sent(fake)) == {header}


def test_the_runner_scopes_the_header_as_origin_spells_the_organization(tmp_path, monkeypatch):
    url = "https://Contoso@dev.azure.com/Contoso/Fabrikam/_git/r"
    monkeypatch.setenv("ADO_PAT", SENTINEL)
    write_user("azure_devops:\n  enabled: true\n  connections:\n    - url: https://dev.azure.com/contoso\n"
               "      token: env:ADO_PAT\n      git_auth: pat\n")
    repo = clone(tmp_path, "work", url)
    integrations_run._ORIGINS.clear()
    env = git_auth.env_for(repo)
    matched = subprocess.run(["git", "config", "--get-urlmatch", "http.extraheader", url], cwd=repo,
                             env={**os.environ, **env}, capture_output=True, text=True, check=False)
    assert matched.stdout.strip() == env["GIT_CONFIG_VALUE_0"]  # git itself would send it


@pytest.mark.parametrize(("origin", "wanted"), [
    ("https://dev.azure.com", "new"), ("https://contoso.visualstudio.com", "old"),
])
def test_git_is_tried_on_a_repository_of_the_connections_host(fake, git_calls, base_cfg, tmp_path, origin, wanted):
    serve_project(fake, "Alpha", "new")
    old = clone(tmp_path, "old", "https://contoso.visualstudio.com/Alpha/_git/old")
    new = azure(tmp_path, base_cfg, "Alpha", "new")
    integrations_run._ORIGINS.clear()
    repos = [("old", old, replace(base_cfg, hosts=Hosts("azure_repos", "github"))), new]
    serve_project(fake, "Alpha", "old")
    connect_azure.checks(replace(connection(), origin=origin), SENTINEL, repos)
    assert [cwd.name for _, cwd in git_calls] == ["old" if wanted == "old" else new[1].name]


def test_only_the_other_hosts_repositories_leaves_git_untried(fake, git_calls, base_cfg, tmp_path):
    serve_project(fake, "Alpha", "old")
    old = clone(tmp_path, "old", "https://contoso.visualstudio.com/Alpha/_git/old")
    integrations_run._ORIGINS.clear()
    repos = [("old", old, replace(base_cfg, hosts=Hosts("azure_repos", "github")))]
    rows = connect_azure.checks(connection(), SENTINEL, repos)
    assert rows[-1] == Check("ado git auth", "ok", "not tried: no repository uses https on dev.azure.com")
    assert git_calls == []

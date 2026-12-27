"""The GitHub Enterprise checks as Connect runs them (connect-hosts H2): before the connection is saved, with the token
the developer pasted, and with the fix each failure gets on that form."""

from __future__ import annotations

import base64
import json
import subprocess

import pytest
from conftest import user_config_file
import test_doctor_ghe
import test_git_auth_ghe
from test_git_auth import GH_SENTINEL
from test_git_auth_ghe import GHE_B64

from agentflow import doctor, doctor_ghe, ghe_checks, git_auth
from agentflow.integrations import GheConnection

# the fake-`gh` repository of the doctor tests and the real-git remote of the GHE git tests, under their own names
repo = test_doctor_ghe.repo
ghe_served = test_git_auth_ghe.ghe_served
_clean_env = test_git_auth_ghe._clean_env

HOST = "github.contoso.com"
TOKEN_CONN = GheConnection(0, HOST, "fabrikam", "keychain", "token")
MANAGER_CONN = GheConnection(0, HOST, "fabrikam", "keychain", "credential_manager")
NEW_TOKEN = f"Make a new token on {HOST} and paste it here."
CERTIFICATE = ("Ask IT for the company's CA certificate and add it to the system trust store. agentflow never skips "
               "this check.")
INSTALL_GH = "Install the GitHub CLI (gh), then press Connect again."
NETWORK = "Check the name, your VPN and your proxy, then press Connect again."
ORGANIZATION = ("Check that the token's owner belongs to fabrikam. If your company uses single sign-on, authorize the "
                "token for it on the token page.")
SCOPES = "Add what is missing on the token page, then press Connect again. Your token is still in the field."
GIT = ("The host accepted the token but git did not. Check that the token may read this repository, or let your git "
       "credential manager sign in, under Advanced.")


@pytest.mark.parametrize("name, detail, fix, action", [
    ("ghe token valid", "the host refused the token (expired, revoked or made for another host)", NEW_TOKEN,
     "open_token_page"),
    ("ghe token valid", "the host's TLS certificate is not trusted", CERTIFICATE, None),
    ("ghe token valid", "[Errno 2] No such file or directory: 'gh'", INSTALL_GH, None),
    ("ghe token valid", "[WinError 2] The system cannot find the file specified", INSTALL_GH, None),
    ("ghe token valid", "timed out", NETWORK, None),
    ("ghe organization", f"the token cannot see fabrikam on {HOST}", ORGANIZATION, "open_token_page"),
    ("ghe scopes", "missing the repo scope", SCOPES, "open_token_page"),
    ("ghe git auth", "git could not read origin: exit 128", GIT, None),
])
def test_each_failure_has_its_fix(name, detail, fix, action):
    assert ghe_checks.connect_fix(name, detail, HOST, "fabrikam") == (fix, action)


def test_a_fine_grained_token_is_probed_on_an_unsaved_host(repo, monkeypatch):
    user_config_file().write_text("", encoding="utf-8")
    subprocess.run(["git", "remote", "set-url", "origin", f"https://{HOST}/fabrikam/api.git"], cwd=repo, check=True,
                   capture_output=True)
    monkeypatch.delenv("FAKE_GH_SCOPES")

    rows = doctor.ghe_scope_rows(TOKEN_CONN, GH_SENTINEL, repo)

    assert [(c.name, c.status) for c in rows] == [("ghe scopes", "ok")]
    calls = [json.loads(line)[-1] for line in (repo / "gh.log").read_text(encoding="utf-8").splitlines()]
    assert calls[1:] == ["repos/fabrikam/api", "repos/fabrikam/api/pulls?per_page=1",
                         "repos/fabrikam/api/issues?per_page=1"]

    monkeypatch.setenv("FAKE_GH_GHE_FAIL", "repos/fabrikam/api/issues?per_page=1")
    rows = doctor.ghe_scope_rows(TOKEN_CONN, GH_SENTINEL, repo)

    assert [(c.name, c.status, c.detail) for c in rows] == [
        ("ghe scopes", "fail", "the token cannot read the repository's issues")]


@pytest.fixture
def unsaved(ghe_served, monkeypatch):
    """The served repository with no readable user file (reading it would raise) and no token in the environment."""
    user_config_file().write_text("github_enterprise: [unclosed\n", encoding="utf-8")
    monkeypatch.delenv("MY_GHE")
    monkeypatch.delenv("SSH_ASKPASS", raising=False)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")  # no credential helper of this machine may answer
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    return ghe_served.work


def test_git_row_sends_the_pasted_token_with_no_user_file(unsaved):
    row = doctor_ghe.connect_git_row(unsaved, TOKEN_CONN, GH_SENTINEL)

    assert (row.name, row.status, row.detail) == ("ghe git auth", "ok", "git reads origin")


def test_git_row_with_the_credential_manager_sends_no_header(unsaved):
    row = doctor_ghe.connect_git_row(unsaved, MANAGER_CONN, GH_SENTINEL)

    # the remote answers 401 without the header, and no helper is configured
    assert (row.name, row.status, row.fix) == ("ghe git auth", "fail", GIT)
    assert row.detail.startswith("git could not read origin: ")


def test_a_refused_git_row_is_redacted(unsaved, monkeypatch):
    echoed = f"fatal: refused {GH_SENTINEL} Authorization: Basic {GHE_B64}"
    monkeypatch.setattr(doctor_ghe, "run_bounded", lambda argv, cwd, env: (128, echoed))

    row = doctor_ghe.connect_git_row(unsaved, TOKEN_CONN, GH_SENTINEL)

    assert row.status == "fail" and row.detail.startswith("git could not read origin: fatal: refused [redacted]")
    for secret in (GH_SENTINEL, GHE_B64, base64.b64encode(GH_SENTINEL.encode()).decode("ascii")):
        assert secret not in row.detail + row.fix


def test_the_header_goes_to_the_host_only():
    env = git_auth.ghe_header(HOST, GH_SENTINEL)

    assert [value for name, value in env.items() if name.startswith("GIT_CONFIG_KEY_")] == [
        f"http.https://{HOST}/.extraheader"]
    assert env["GIT_CONFIG_VALUE_0"] == f"Authorization: Basic {GHE_B64}"
    assert env["GIT_CONFIG_COUNT"] == "1"

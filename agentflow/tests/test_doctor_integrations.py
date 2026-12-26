"""The doctor's `integrations` row for a host agentflow doesn't know (connect-hosts H1, C2)."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import run_git
from test_integrations_run import configure, write_user

from agentflow import integrations_run
from agentflow.config import load_config
from agentflow.doctor import Check
from agentflow.doctor_integrations import SETTINGS_FIX, integrations_check
from agentflow.integrations import PARKED_LINE

DETAIL = "origin is on git.contoso.com, which agentflow doesn't know, so it is treated as github.com"
CONNECT_FIX = ("if it is GitHub Enterprise or GitLab, connect it in Your settings → Integrations in `agentflow "
               "dashboard`; if it is an SSH alias for github.com, set forge.host: github in the pack")
ADDRESS_FIX = ("agentflow reads https:// addresses with no port, and ssh addresses with the user git; change origin "
               "to one of them")
GITHUB_OK = Check("integrations", "ok", "forge github, tracker github")


@pytest.fixture(autouse=True)
def fresh_origins():
    integrations_run._ORIGINS.clear()
    yield
    integrations_run._ORIGINS.clear()


def row_for(repo: Path, origin: str, **blocks: dict) -> Check:
    run_git(repo, "remote", "add", "origin", origin)
    return integrations_check(load_config(configure(repo, **blocks)), repo)


def test_an_unknown_host_warns(pack_repo_python):
    row = row_for(pack_repo_python, "https://git.contoso.com/fabrikam/api.git")
    assert row == Check("integrations", "warn", DETAIL, CONNECT_FIX)


@pytest.mark.parametrize("origin", [
    "http://git.contoso.com/o/r",
    "https://git.contoso.com:8443/o/r",
    "alice@git.contoso.com:o/r",
])
def test_an_address_that_cannot_be_connected_warns(pack_repo_python, origin):
    assert row_for(pack_repo_python, origin) == Check("integrations", "warn", DETAIL, ADDRESS_FIX)


def test_an_alias_is_ok(pack_repo_python):
    assert row_for(pack_repo_python, "git@github.com-work:o/r") == GITHUB_OK


def test_forge_host_set_is_ok(pack_repo_python):
    assert row_for(pack_repo_python, "https://git.contoso.com/o/r", forge={"host": "github"}) == GITHUB_OK


def test_a_github_repository_is_ok(pack_repo_python):
    assert row_for(pack_repo_python, "https://github.com/fabrikam/api.git") == GITHUB_OK


def test_a_parked_repository_still_fails(pack_repo_python):
    write_user("github:\n  enabled: false\nazure_devops:\n  enabled: true\n")
    row = row_for(pack_repo_python, "https://git.contoso.com/o/r")
    assert row == Check("integrations", "fail", PARKED_LINE["github"], SETTINGS_FIX)


def test_the_password_in_origin_is_not_printed(pack_repo_python):
    row = row_for(pack_repo_python, "https://u:sentinel@git.contoso.com/o/r")
    assert row == Check("integrations", "warn", DETAIL, CONNECT_FIX)
    assert "sentinel" not in repr(row)

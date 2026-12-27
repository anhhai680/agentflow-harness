"""`host_setup.py`: which `origin` names an unconnected host, and the rows Integrations lists (connect-hosts H1)."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import run_git
from test_integrations_run import configure

from agentflow import forge, integrations_run
from agentflow.config import load_config
from agentflow.host_setup import SetupRepo, UnknownHost, setup_rows, unknown_host
from agentflow.integrations import (
    NO_CONNECTION_LINE,
    NO_GHE_CONNECTION_LINE,
    NO_GITLAB_CONNECTION_LINE,
    PARKED_LINE,
    Parked,
)

HOSTNAME = "git.contoso.com"


def repo_row(name: str, url: str, parked: Parked | None = None, forge_set: bool = False,
             enterprise: frozenset[str] = frozenset()) -> SetupRepo:
    """A repository as `integrations_run.setup_repo` reads one whose `origin` is `url`."""
    return SetupRepo(name, forge.Remote.parse(url, enterprise), unknown_host(url, enterprise), forge_set, parked)


def row(kind: str | None, hostname: str, organization: str, repos: list[str], state: str) -> dict:
    return {"kind": kind, "hostname": hostname, "organization": organization, "project": None, "repos": repos, "state": state}


@pytest.mark.parametrize("url", [
    "https://github.contoso.com/fabrikam/api.git",
    "git@github.contoso.com:fabrikam/api.git",
    "ssh://git@github.contoso.com/fabrikam/api",
    "https://GitHub.Contoso.com/fabrikam/api",
])
def test_unknown_host_reads_every_form(url):
    assert unknown_host(url) == UnknownHost("github.contoso.com", "fabrikam", "github_enterprise", True)


@pytest.mark.parametrize(("hostname", "kind"), [
    ("contoso.ghe.com", "github_enterprise"),
    ("github.contoso.com", "github_enterprise"),
    ("gitlab.contoso.com", "gitlab_enterprise"),
    (HOSTNAME, None),
    ("git.xn--p1ai", None),
])
def test_the_kind_is_guessed_from_the_name(hostname, kind):
    assert unknown_host(f"https://{hostname}/o/r") == UnknownHost(hostname, "o", kind, True)


def test_a_gitlab_subgroup_is_the_organization():
    assert unknown_host(f"https://{HOSTNAME}/a/b/repo.git") == UnknownHost(HOSTNAME, "a/b", None, True)


@pytest.mark.parametrize("url", [
    "https://github.com/o/r",
    "http://github.com/o/r",
    "https://api.github.com/o/r",
    "ssh://git@ssh.github.com:443/o/r",
    "git@altssh.gitlab.com:o/r",
    "https://gitlab.com/o/r",
    "http://gitlab.com/o/r",
    "https://dev.azure.com/contoso/Fabrikam/_git/r",
    "http://dev.azure.com/contoso/Fabrikam/_git/r",
    "https://x.visualstudio.com/Fabrikam/_git/r",
    "http://visualstudio.com/o/r",
    "git@work:o/r",
    "git@github.com-work:o/r",
    "git@10.0.0.5:o/r",
    "/srv/git/r",
    "./git.contoso.com:o/r",
    "file:///srv/r",
    "file://git.contoso.com/srv/r",
    "C:\\r",
    "https://[::1]/o/r",
    "https://[git.contoso.com/o/r",
    "https://bad host.contoso.com/o/r",
    "https://\u212a.contoso.com/o/r",
    "",
    None,
    7,
])
def test_these_are_not_unknown(url):
    assert unknown_host(url) is None


@pytest.mark.parametrize("url", [
    "https://ghe.contoso.com/o/r",
    "http://ghe.contoso.com/o/r",
    "https://lab.contoso.com/a/b/r",
    "alice@lab.contoso.com:a/r",
])
def test_a_known_host_is_not_unknown(url):
    assert unknown_host(url, frozenset({"GHE.contoso.com"}), frozenset({"lab.contoso.com"})) is None


@pytest.mark.parametrize("url", [
    f"http://{HOSTNAME}/o/r",
    f"https://{HOSTNAME}:8443/o/r",
    f"alice@{HOSTNAME}:o/r",
    f"{HOSTNAME}:o/r",
    f"git://{HOSTNAME}/o/r",
    f"https://{HOSTNAME}/o%20x/r",
    "https://git_server.contoso.com/o/r",
])
def test_an_address_that_cannot_be_connected(url):
    found = unknown_host(url)
    assert found is not None
    assert (found.connectable, found.organization) == (False, "")


def test_a_password_never_survives():
    found = unknown_host(f"https://u:sentinel@{HOSTNAME}/o/r")
    assert found == UnknownHost(HOSTNAME, "o", None, True)
    assert "sentinel" not in repr(found)


@pytest.mark.parametrize("url", [
    f"https://sentinel.pw/x@{HOSTNAME}/o/r",
    f"https://sentinel.pw?x@{HOSTNAME}/o/r",
    f"https://sentinel.pw#x@{HOSTNAME}/o/r",
    f"user.name:sentinel@{HOSTNAME}:o/r",
])
def test_a_password_that_splits_the_address_is_not_read_as_a_host(url):
    assert unknown_host(url) is None


def test_rows_are_grouped():
    rows = setup_rows([
        repo_row("web", f"https://{HOSTNAME}/Fabrikam/web"),
        repo_row("other", f"https://{HOSTNAME}/contoso/other"),
        repo_row("api", f"https://{HOSTNAME.upper()}/fabrikam/api"),
    ])
    assert rows == [
        row(None, HOSTNAME, "Fabrikam", ["api", "web"], "unknown_host"),
        row(None, HOSTNAME, "contoso", ["other"], "unknown_host"),
    ]


@pytest.mark.parametrize("forge_set", [False, True])
def test_boards_on_a_github_repository_has_no_organization(forge_set):
    parked = Parked("azure_devops", NO_CONNECTION_LINE)
    rows = setup_rows([repo_row("api", "https://github.com/fabrikam/api", parked, forge_set)])
    assert rows == [row("azure_devops", "dev.azure.com", "", ["api"], "no_connection")]


def test_an_unknown_host_never_names_an_azure_organization():
    parked = Parked("azure_devops", NO_CONNECTION_LINE)
    rows = setup_rows([repo_row("api", f"https://{HOSTNAME}/fabrikam/api", parked, forge_set=True)])
    assert rows == [row("azure_devops", "dev.azure.com", "", ["api"], "no_connection")]


@pytest.mark.parametrize("url", [
    "https://dev.azure.com/Contoso/Fabrikam/_git/r",
    "https://contoso.visualstudio.com/Fabrikam/_git/r",
])
def test_an_azure_repository_carries_its_organization(url):
    rows = setup_rows([repo_row("api", url, Parked("azure_devops", PARKED_LINE["azure_devops"]))])
    organization = "Contoso" if "Contoso" in url else "contoso"
    assert rows == [row("azure_devops", "dev.azure.com", organization, ["api"], "off")]


def test_an_unknown_host_is_listed_while_github_is_off():
    rows = setup_rows([repo_row("api", f"https://{HOSTNAME}/fabrikam/api", Parked("github", PARKED_LINE["github"]))])
    assert rows == [row(None, HOSTNAME, "fabrikam", ["api"], "unknown_host")]


def test_forge_host_set_is_not_unknown():
    assert setup_rows([repo_row("api", f"https://{HOSTNAME}/fabrikam/api", forge_set=True)]) == []


def test_a_set_forge_host_with_no_connection_carries_the_unknown_name():
    parked = Parked("github_enterprise", NO_GHE_CONNECTION_LINE)
    rows = setup_rows([repo_row("api", f"https://{HOSTNAME}/fabrikam/api", parked, forge_set=True)])
    assert rows == [row("github_enterprise", HOSTNAME, "fabrikam", ["api"], "no_connection")]


def test_a_known_host_gives_the_remote_names():
    parked = Parked("github_enterprise", PARKED_LINE["github_enterprise"])
    enterprise = frozenset({HOSTNAME})
    rows = setup_rows([repo_row("api", f"git@{HOSTNAME}:Fabrikam/api", parked, enterprise=enterprise)])
    assert rows == [row("github_enterprise", HOSTNAME, "Fabrikam", ["api"], "off")]


def test_gitlab_com_is_always_the_gitlab_hostname():
    off = repo_row("web", "https://gitlab.com/a/b/web", Parked("gitlab", PARKED_LINE["gitlab"]))
    none = repo_row("api", f"https://{HOSTNAME}/a/b/api", Parked("gitlab", NO_GITLAB_CONNECTION_LINE["gitlab"]),
                    forge_set=True)
    assert setup_rows([off, none]) == [
        row("gitlab", "gitlab.com", "a/b", ["web"], "off"),
        row("gitlab", "gitlab.com", "a/b", ["api"], "no_connection"),
    ]


def test_a_repository_can_give_two_rows():
    parked = Parked("azure_devops", NO_CONNECTION_LINE)
    rows = setup_rows([repo_row("api", f"https://{HOSTNAME}/fabrikam/api", parked)])
    assert rows == [
        row("azure_devops", "dev.azure.com", "", ["api"], "no_connection"),
        row(None, HOSTNAME, "fabrikam", ["api"], "unknown_host"),
    ]


def test_a_name_the_kinds_parser_refuses_is_sent_empty():
    enterprise = frozenset({HOSTNAME})
    parked = Parked("github_enterprise", NO_GHE_CONNECTION_LINE)
    owner = repo_row("api", f"https://{HOSTNAME}/my_group/api", parked, enterprise=enterprise)
    assert setup_rows([owner]) == [row("github_enterprise", HOSTNAME, "", ["api"], "no_connection")]
    name = repo_row("web", "https://git_server.contoso.com/o/web", parked, forge_set=True)
    assert setup_rows([name]) == [row("github_enterprise", "", "", ["web"], "no_connection")]
    guessed = repo_row("lib", "https://github.contoso.com/a/b/lib")
    assert setup_rows([guessed]) == [row("github_enterprise", "github.contoso.com", "", ["lib"], "unknown_host")]


def test_a_host_that_cannot_be_connected_has_no_row():
    assert setup_rows([repo_row("api", f"http://{HOSTNAME}/o/r")]) == []


def test_github_off_has_no_row():
    assert setup_rows([repo_row("api", "https://github.com/o/r", Parked("github", PARKED_LINE["github"]))]) == []


def test_setup_repo_reads_the_repository(pack_repo_python: Path):
    run_git(pack_repo_python, "remote", "add", "origin", f"https://{HOSTNAME}/fabrikam/api.git")
    path = pack_repo_python / ".agentflow" / "config.yaml"
    unknown = UnknownHost(HOSTNAME, "fabrikam", None, True)

    found = integrations_run.setup_repo("api", pack_repo_python, load_config(path))
    assert found == SetupRepo("api", None, unknown, False, None, "dev.azure.com", "")

    configure(pack_repo_python, forge={"host": "github"})
    found = integrations_run.setup_repo("api", pack_repo_python, load_config(path))
    assert found == SetupRepo("api", None, unknown, True, None, "dev.azure.com", "")

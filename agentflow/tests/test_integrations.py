"""The pure host rules of `agentflow/integrations.py`: which hosts a repository uses, what it needs, and the lines."""

from __future__ import annotations

import ast
import os
import subprocess
from pathlib import Path

import pytest

from agentflow import integrations
from agentflow.forge import HostError
from agentflow.integrations import (
    GITHUB_ONLY,
    NO_CONNECTION_LINE,
    NOT_YET_FORGE,
    NOT_YET_ISSUE,
    PARKED_LINE,
    Connection,
    Hosts,
    HostOff,
    Parked,
    Switches,
    UnbuiltTracker,
    Usable,
    needs,
    not_yet,
    resolve_hosts,
    verdict,
)

CONN = Connection(
    index=0,
    org="acme",
    project=None,
    origin="https://dev.azure.com",
    token="keychain",
    git_auth="credential_manager",
)


@pytest.mark.parametrize(
    ("forge_key", "tracker_key", "origin_host", "want"),
    [
        ("auto", "auto", "azure_repos", Hosts("azure_repos", "azure_boards")),
        ("auto", "auto", None, GITHUB_ONLY),
        ("auto", "auto", "github", GITHUB_ONLY),
        ("auto", "azure_boards", "github", Hosts("github", "azure_boards")),
        ("github", "auto", "azure_repos", GITHUB_ONLY),
        ("azure_repos", "github", None, Hosts("azure_repos", "github")),
        ("azure_repos", "auto", None, Hosts("azure_repos", "azure_boards")),
    ],
)
def test_resolve_hosts_table(forge_key, tracker_key, origin_host, want):
    assert resolve_hosts(forge_key, tracker_key, origin_host) == want


@pytest.mark.parametrize(("forge_key", "tracker_key"), [("gitlab", "auto"), ("auto", "jira")])
def test_resolve_hosts_refuses_unknown_keys(forge_key, tracker_key):
    with pytest.raises(ValueError):
        resolve_hosts(forge_key, tracker_key, None)


@pytest.mark.parametrize(
    ("hosts", "want"),
    [
        (GITHUB_ONLY, {"github"}),
        (Hosts("azure_repos", "azure_boards"), {"azure_devops"}),
        (Hosts("github", "azure_boards"), {"github", "azure_devops"}),
        (Hosts("azure_repos", "github"), {"github", "azure_devops"}),
    ],
)
def test_needs(hosts, want):
    assert needs(hosts) == frozenset(want)


def test_verdict_rows():
    azure = Hosts("azure_repos", "azure_boards")
    both = Hosts("github", "azure_boards")
    assert verdict(GITHUB_ONLY, Switches(True, False), None) == Usable()
    assert verdict(GITHUB_ONLY, Switches(False, True), None) == Parked("github", PARKED_LINE["github"])
    assert verdict(azure, Switches(True, False), CONN) == Parked("azure_devops", PARKED_LINE["azure_devops"])
    assert verdict(both, Switches(False, False), CONN) == Parked("github", PARKED_LINE["github"])
    assert verdict(azure, Switches(False, True), None) == Parked("azure_devops", NO_CONNECTION_LINE)
    assert verdict(azure, Switches(False, True), CONN) == Usable()
    # GitHub on, Azure off, both needed: Azure's line.
    assert verdict(both, Switches(True, False), CONN) == Parked("azure_devops", PARKED_LINE["azure_devops"])


def test_not_yet():
    azure = Hosts("azure_repos", "azure_boards")
    boards = Hosts("github", "azure_boards")
    assert not_yet(azure, issue=False) == NOT_YET_FORGE
    assert not_yet(azure, issue=True) == NOT_YET_FORGE
    assert not_yet(boards, issue=True) == NOT_YET_ISSUE
    assert not_yet(boards, issue=False) is None
    assert not_yet(GITHUB_ONLY, issue=True) is None
    assert not_yet(GITHUB_ONLY, issue=False) is None


def test_lines_are_the_spec_texts():
    assert PARKED_LINE == {
        "github": "This repository uses GitHub (off). Turn it on in Your settings → Integrations.",
        "azure_devops": "This repository uses Azure DevOps (off). Turn it on in Your settings → Integrations.",
    }
    assert NO_CONNECTION_LINE == (
        "Azure DevOps is on, but no connection matches this repository. Add one in Your settings → Integrations."
    )
    assert NOT_YET_FORGE == "Azure Repos runs are not supported yet; they arrive in a later release."
    assert NOT_YET_ISSUE == "Reading Azure Boards work items arrives in a later release."
    assert integrations.BOTH_OFF == "At least one integration must stay on."
    assert integrations.NOT_YET_FINDINGS == (
        "Filing findings as Azure Boards work items arrives in a later release; use `human` or `carry`."
    )
    assert integrations.NOTE_NO_CARDS == (
        "GitHub issue cards are not synced here: this repository's tracker is Azure Boards."
    )


def test_defaults_and_names():
    assert integrations.HOSTS == ("github", "azure_devops")
    assert integrations.FORGES == ("github", "azure_repos")
    assert integrations.TRACKERS == ("github", "azure_boards")
    assert integrations.DEFAULT_SWITCHES == Switches(github=True, azure_devops=False)
    assert GITHUB_ONLY == Hosts("github", "github")


def test_host_off_is_a_host_error():
    assert isinstance(HostOff("github"), HostError)
    assert str(HostOff("azure_devops")) == PARKED_LINE["azure_devops"]
    assert HostOff("azure_devops").host == "azure_devops"


def test_unbuilt_tracker(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("the unbuilt tracker touched the machine")

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(os, "open", boom)
    t = UnbuiltTracker()
    repo = Path("/nonexistent")
    assert t.name == "azure_boards"
    with pytest.raises(HostError) as err:
        t.issue(repo, "7")
    assert str(err.value) == NOT_YET_ISSUE
    with pytest.raises(HostError) as err:
        t.create_issue(repo, "title", repo / "body.md", ["a"])
    assert str(err.value) == integrations.NOT_YET_FINDINGS
    assert t.issue_state(repo, "7") is None
    assert t.issue_status_facts(repo, "7") == (None, False)
    assert t.open_issues(repo, "label", 10) == ([], False)
    assert t.add_label(repo, "7", "x") is None
    assert t.remove_label(repo, "7", "x") is None
    assert t.create_label(repo, "x") is None
    assert t.create_label(repo, "x", "desc") is None
    assert t.comment(repo, "7", repo / "body.md") is None
    assert t.link_pr(repo, "7", "https://example.invalid/pr/1") == ""
    assert t.closing_line("7", False) == ""
    assert t.closing_line("7", True) == ""


def test_integrations_module_is_pure():
    source = Path(integrations.__file__).read_text(encoding="utf-8")
    banned = {
        "subprocess",
        "os",
        "socket",
        "urllib.request",
        "ssl",
        "time",
        "agentflow.forge_github",
        "agentflow.tracker_github",
        "agentflow.ado_http",
        "agentflow.ado_auth",
    }
    seen: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            seen += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            seen.append(node.module or "")
            if (node.module or "").startswith("agentflow"):
                assert node.module == "agentflow.forge"
                assert [a.name for a in node.names] == ["HostError"]
    assert not banned & set(seen), banned & set(seen)
    assert [m for m in seen if m.startswith("agentflow")] == ["agentflow.forge"]

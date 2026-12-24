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
    NO_GITLAB_CONNECTION_LINE,
    PAIR_GITLAB,
    PARKED_LINE,
    Connection,
    GitLabPairError,
    Hosts,
    HostOff,
    Parked,
    Switches,
    UnbuiltTracker,
    Usable,
    hub_on,
    needs,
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


@pytest.mark.parametrize(("forge_key", "tracker_key"), [("bitbucket", "auto"), ("auto", "jira")])
def test_resolve_hosts_refuses_unknown_keys(forge_key, tracker_key):
    with pytest.raises(ValueError):
        resolve_hosts(forge_key, tracker_key, None)


G, E = "gitlab", "gitlab_enterprise"


@pytest.mark.parametrize(
    ("forge_key", "tracker_key", "origin_host", "want"),
    [
        ("auto", "auto", G, Hosts(G, G)),
        ("auto", "auto", E, Hosts(E, E)),
        (G, "auto", None, Hosts(G, G)),
        (E, E, "github", Hosts(E, E)),
        ("auto", G, G, Hosts(G, G)),
        ("github", "auto", G, Hosts("github", "github")),
    ],
)
def test_resolve_gitlab(forge_key, tracker_key, origin_host, want):
    assert resolve_hosts(forge_key, tracker_key, origin_host) == want


@pytest.mark.parametrize(
    ("forge_key", "tracker_key", "origin_host", "loads"),
    [
        (G, E, None, G),
        (E, G, None, E),
        (G, "github", None, G),
        ("github", G, None, G),
        ("auto", G, "github", G),
        ("auto", "github", G, G),
        ("azure_repos", E, None, E),
        ("github_enterprise", G, None, G),
        (G, "azure_boards", None, G),
        (E, "github_enterprise", None, E),
    ],
)
def test_a_wrong_gitlab_pair(forge_key, tracker_key, origin_host, loads):
    with pytest.raises(GitLabPairError) as err:
        resolve_hosts(forge_key, tracker_key, origin_host)
    assert str(err.value) == PAIR_GITLAB and err.value.hosts == Hosts(loads, loads)


def test_an_unknown_key_is_reported_before_the_pair():
    with pytest.raises(ValueError) as err:
        resolve_hosts("gitlab", "jira", None)
    assert not isinstance(err.value, GitLabPairError)


@pytest.mark.parametrize("kind", [G, E])
def test_gitlab_verdict(kind):
    pair, on = Hosts(kind, kind), Switches(False, False, **{kind: True})
    assert needs(pair) == frozenset({kind})
    assert verdict(pair, Switches(True, True, True), None) == Parked(kind, PARKED_LINE[kind])
    assert verdict(pair, on, None) == Parked(kind, NO_GITLAB_CONNECTION_LINE[kind])
    assert verdict(pair, on, None, None, object()) == Usable()
    assert hub_on(pair, Switches(True, True, True, True, True)) is False


def test_the_gitlab_pair_and_connection_texts_are_the_spec_texts():
    assert PAIR_GITLAB == ("a GitLab forge and tracker go only with each other; for a repository on GitLab, leave "
                           "forge.host and tracker.kind at auto or set both to the same GitLab host")
    assert NO_GITLAB_CONNECTION_LINE == {
        "gitlab": ("GitLab is on, but no connection matches this repository. Add one under gitlab.connections in your "
                   "user config. GitLab runs are not available in this version yet."),
        "gitlab_enterprise": ("GitLab Enterprise is on, but no connection matches this repository. Add one under "
                              "gitlab_enterprise.connections in your user config. GitLab runs are not available in "
                              "this version yet."),
    }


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


def test_not_yet_is_gone():
    assert not hasattr(integrations, "not_yet")  # reading a work item is built (issue-160)
    assert not hasattr(integrations, "NOT_YET_ISSUE")


def test_lines_are_the_spec_texts():
    assert PARKED_LINE == {
        "github": "This repository uses GitHub (off). Turn it on in Your settings → Integrations.",
        "azure_devops": "This repository uses Azure DevOps (off). Turn it on in Your settings → Integrations.",
        "github_enterprise": "This repository uses GitHub Enterprise (off). Turn it on in Your settings → Integrations.",
        "gitlab": ("This repository uses GitLab (off). Set gitlab.enabled: true in your user config. "
                   "GitLab runs are not available in this version yet."),
        "gitlab_enterprise": ("This repository uses GitLab Enterprise (off). Set gitlab_enterprise.enabled: true in "
                              "your user config. GitLab runs are not available in this version yet."),
    }
    assert integrations.GITLAB_NOT_AVAILABLE == "GitLab runs are not available in this version yet."
    assert all(PARKED_LINE[kind].endswith(integrations.GITLAB_NOT_AVAILABLE) for kind in integrations.GITLAB_KINDS)
    assert NO_CONNECTION_LINE == (
        "Azure DevOps is on, but no connection matches this repository. Add one in Your settings → Integrations."
    )
    assert not hasattr(integrations, "NOT_YET_FORGE")  # Azure Repos runs are built (issue-157)
    assert integrations.BOTH_OFF == "At least one integration must stay on."
    assert integrations.NOTE_NO_CARDS == (
        "GitHub issue cards are not synced here: this repository's tracker is Azure Boards; set "
        "azure_boards.sync_tag to sync work items."
    )


def test_defaults_and_names():
    assert integrations.HOSTS == ("github", "azure_devops", "github_enterprise", "gitlab", "gitlab_enterprise")
    assert integrations.GITLAB_KINDS == ("gitlab", "gitlab_enterprise")
    assert integrations.FORGES == ("github", "azure_repos", "github_enterprise", "gitlab", "gitlab_enterprise")
    assert integrations.TRACKERS == ("github", "azure_boards", "github_enterprise", "gitlab", "gitlab_enterprise")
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
    assert t.issue_status_facts(repo, "7") == (None, False)
    assert t.open_issues(repo, "label", 10) == ([], False)
    for gone in ("issue", "issue_state", "add_label", "remove_label", "create_label", "comment", "link_pr", "closing_line"):
        assert not hasattr(UnbuiltTracker, gone), gone  # the Boards tracker (tracker_azure) implements these


def test_unbuilt_tracker_has_no_create_issue():
    assert not hasattr(integrations.UnbuiltTracker, "create_issue")  # findings are filed through file_finding (issue-162)
    assert not hasattr(integrations, "NOT_YET_FINDINGS")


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


# --- Task 2: connections, PAT shapes and owed writes -------------------------------------------------------------

CLASSIC = "a" * 52  # the classic PAT shape: 52 characters of [a-z2-7]
NEW84 = "AZDO" + "x" * 80  # the new PAT shape: 84 alphanumerics holding AZDO


def _parse(*entries):
    return integrations.parse_connections(list(entries))


@pytest.mark.parametrize(
    ("entry", "want"),
    [
        (
            {"url": "https://dev.azure.com/Contoso"},
            Connection(0, "contoso", None, "https://dev.azure.com", "keychain", "credential_manager"),
        ),
        (
            {"url": "https://dev.azure.com/contoso/My%20Project"},
            Connection(0, "contoso", "My Project", "https://dev.azure.com", "keychain", "credential_manager"),
        ),
        (
            {"url": "https://contoso.visualstudio.com/Fabrikam/"},
            Connection(0, "contoso", "Fabrikam", "https://contoso.visualstudio.com", "keychain", "credential_manager"),
        ),
        (
            {"url": "https://Contoso.visualstudio.com"},
            Connection(0, "contoso", None, "https://contoso.visualstudio.com", "keychain", "credential_manager"),
        ),
        (
            {"url": "https://dev.azure.com/contoso/", "token": "env:ADO_PAT", "git_auth": "pat"},
            Connection(0, "contoso", None, "https://dev.azure.com", "env:ADO_PAT", "pat"),
        ),
        (
            {"url": "https://dev.azure.com/contoso", "token": "file"},
            Connection(0, "contoso", None, "https://dev.azure.com", "file", "credential_manager"),
        ),
        (
            {"url": "https://dev.azure.com/contoso", "token": "az_cli"},
            Connection(0, "contoso", None, "https://dev.azure.com", "az_cli", "credential_manager"),
        ),
    ],
)
def test_parse_connections_valid_forms(entry, want):
    assert _parse(entry) == ([want], [])


def test_az_cli_is_the_one_spelling():
    assert integrations.AZ_CLI == "az_cli"
    assert integrations._TOKEN_SOURCES == ("keychain", "file", "az_cli")


def test_bad_token_message_names_az_cli():
    _, errors = integrations.parse_connections([{"url": "https://dev.azure.com/contoso", "token": "AZ_CLI"}])
    assert errors[0][1] == "must be keychain, file, az_cli, or env:NAME with NAME in capitals, digits and _"


HOSTILE = [
    {"url": "https://u:p@dev.azure.com/c"},
    {"url": "https://dev.azure.com:443/c"},
    {"url": "https://dev.azure.com/c?x=1"},
    {"url": "https://dev.azure.com/c#frag"},
    {"url": "http://dev.azure.com/c"},
    {"url": "https://dev.azure.com/c/p/_git/r"},
    {"url": "https://dev.azure.com/c//"},
    {"url": "https://dev.azure.com/c/.."},
    {"url": "https://dev.azure.com/c/a%2Fb"},
    {"url": "https://dev.azure.com/c/a%5Cb"},
    {"url": "https://dev.azure.com/c/a%5cb"},
    {"url": "https://dev.azure.com/c\\p"},
    {"url": "https://dev.azure.com/c/p%0A"},
    {"url": "https://dev.azure.com/c/p\n"},
    {"url": "https://dev.azure.com/c/%C3%28"},
    {"url": "https://dev.azure.com/" + "a" * 51},
    {"url": "https://dev.azure.com/-bad"},
    {"url": "https://dev.azure.com/c/" + "p" * 65},
    {"url": "https://dev.azure.com.evil.example/c"},
    {"url": "https://visualstudio.com/c"},
    {"url": "https://a.b.visualstudio.com/c"},
    {"url": "https://dev.azure.com"},
    {"url": "https://dev.azure.com/"},
    {"url": 7},
    {"url": None},
    {"token": "keychain"},
    {"url": "https://dev.azure.com/c", "token": "env:lower"},
    {"url": "https://dev.azure.com/c", "token": "env:"},
    {"url": "https://dev.azure.com/c", "token": "vault"},
    {"url": "https://dev.azure.com/c", "token": 5},
    {"url": "https://dev.azure.com/c", "git_auth": "ssh"},
    {"url": "https://dev.azure.com/c", "password": "x"},
    "https://dev.azure.com/c",
    ["https://dev.azure.com/c"],
    None,
]


@pytest.mark.parametrize("entry", HOSTILE, ids=[repr(e)[:50] for e in HOSTILE])
def test_parse_connections_hostile(entry):
    conns, errors = _parse(entry)
    assert conns == []
    assert errors, "a rejected entry must say so"
    for path, message in errors:
        assert path in ("azure_devops.connections[0]", "azure_devops.connections[0].url") or path.startswith(
            "azure_devops.connections[0]."
        )
        assert isinstance(message, str) and message


def test_parse_connections_hostile_entry_leaves_the_rest_in_place():
    good = {"url": "https://dev.azure.com/ok"}
    conns, errors = _parse({"url": "http://dev.azure.com/x"}, good)
    assert [c.index for c in conns] == [1]
    assert [p for p, _ in errors] == ["azure_devops.connections[0].url"]


def test_parse_connections_bounds():
    conns, errors = integrations.parse_connections("not a list")
    assert conns == []
    assert [p for p, _ in errors] == ["azure_devops.connections"]
    conns, errors = integrations.parse_connections({"url": "https://dev.azure.com/c"})
    assert conns == [] and [p for p, _ in errors] == ["azure_devops.connections"]

    many = [{"url": f"https://dev.azure.com/org{i}"} for i in range(33)]
    conns, errors = integrations.parse_connections(many)
    assert len(conns) == integrations.MAX_CONNECTIONS == 32
    assert [p for p, _ in errors] == ["azure_devops.connections"]

    conns, errors = _parse(
        {"url": "https://dev.azure.com/Same/Proj"},
        {"url": "https://dev.azure.com/same/proj"},
    )
    assert [c.index for c in conns] == [0]
    assert [p for p, _ in errors] == ["azure_devops.connections[1]"]

    # the same organization with two different projects is fine
    conns, errors = _parse(
        {"url": "https://dev.azure.com/same/one"},
        {"url": "https://dev.azure.com/same/two"},
        {"url": "https://dev.azure.com/same"},
    )
    assert [c.index for c in conns] == [0, 1, 2] and errors == []


def test_parse_connections_never_echoes_a_secret():
    long_url = "https://dev.azure.com/" + "z" * 200 + "/more/segments"
    _, errors = _parse({"url": long_url})
    assert errors
    for _, message in errors:
        assert "z" * 81 not in message
    _, errors = _parse({"url": "https://dev.azure.com/c", "token": CLASSIC})
    assert errors
    for _, message in errors:
        assert CLASSIC not in message
    _, errors = _parse({"url": "https://dev.azure.com/c", CLASSIC: "x"})
    assert errors
    for _, message in errors:
        assert CLASSIC not in message
    _, errors = _parse({"url": NEW84})
    for _, message in errors:
        assert NEW84 not in message


def test_parse_connections_survives_odd_input():
    deep: object = "x"
    for _ in range(5000):
        deep = [deep]
    for raw in (None, 5, "x", b"x", deep, [deep], [{"url": "\ud800"}], [{"url": "https://dev.azure.com/" + "é" * 3}]):
        conns, errors = integrations.parse_connections(raw)
        assert conns == [] or isinstance(conns[0], Connection)
        assert isinstance(errors, list)


def _c(index, org, project):
    return Connection(index, org, project, "https://dev.azure.com", "keychain", "credential_manager")


def test_match_most_specific_and_tie():
    conns = [_c(0, "contoso", None), _c(1, "contoso", "Fabrikam"), _c(2, "other", None)]
    assert integrations.match(conns, "Contoso", "fabrikam") is conns[1]
    assert integrations.match(conns, "contoso", "other") is conns[0]
    assert integrations.match(conns, "contoso", None) is conns[0]
    assert integrations.match(conns, "nobody", None) is None
    assert integrations.match([_c(0, "contoso", "Fabrikam")], "contoso", None) is None
    with pytest.raises(integrations.Tie) as err:
        integrations.match([_c(0, "contoso", None), _c(5, "contoso", None), _c(7, "contoso", None)], "contoso", None)
    assert err.value.indexes == (0, 5)
    assert isinstance(err.value, ValueError)


def test_match_project():
    conns = [_c(0, "a", None), _c(1, "a", "Shared"), _c(2, "b", "Other")]
    assert integrations.match_project(conns, "SHARED") is conns[1]
    assert integrations.match_project(conns, "none-such") is None
    assert integrations.match_project([_c(0, "a", None)], "a") is None
    with pytest.raises(integrations.Tie) as err:
        integrations.match_project([_c(0, "a", "Shared"), _c(1, "a", None), _c(2, "b", "shared")], "Shared")
    assert err.value.indexes == (0, 2)


def test_pat_shaped():
    data = {"a": {"b": ["x", CLASSIC]}, "c": NEW84, "d": "plain"}
    assert integrations.pat_shaped(data) == ["a.b[1]", "c"]
    assert integrations.pat_shaped([CLASSIC]) == ["[0]"]
    near_misses = [
        "a" * 51,
        "a" * 53,
        "a" * 51 + "A",  # an upper-case letter in a classic shape
        "0123456789abcdef0123456789abcdef01234567",  # a 40-hex sha
        "0123456789abcdef" * 4,  # a 64-hex digest
        "x" * 84,  # 84 alphanumerics without AZDO
        "AZDO" + "x" * 79,
        "AZDO" + "x" * 79 + "-",
    ]
    assert integrations.pat_shaped({f"k{i}": v for i, v in enumerate(near_misses)}) == []
    assert integrations.pat_shaped("a" * 52) == []  # a bare string has no path to name; only containers are walked
    assert integrations.pat_shaped(None) == []


def test_pat_shaped_is_bounded_and_never_returns_a_value():
    deep: object = CLASSIC
    for _ in range(5000):
        deep = {"k": deep}
    assert integrations.pat_shaped(deep) == []  # past the depth bound nothing is read, and nothing recurses
    shallow: object = CLASSIC
    for _ in range(3):
        shallow = {"k": shallow}
    found = integrations.pat_shaped(shallow)
    assert found == ["k.k.k"]
    assert all(CLASSIC not in key for key in found)


def _ev(type_, what, target, host="github"):
    return {"type": type_, "host": host, "what": what, "target": target}


def test_pending():
    log = [
        _ev("host_write_pending", "claim_release", "x"),
        _ev("host_write_pending", "issue_label_remove", "7"),
        _ev("host_write_done", "claim_release", "x"),
    ]
    assert integrations.pending(log) == [log[1]]


def test_pending_rules():
    p = _ev("host_write_pending", "claim_release", "x")
    # a failure settles nothing
    assert integrations.pending([p, _ev("host_write_failed", "claim_release", "x")]) == [p]
    # a done for another host, what or target settles nothing
    assert integrations.pending([p, _ev("host_write_done", "claim_release", "x", host="azure_devops")]) == [p]
    assert integrations.pending([p, _ev("host_write_done", "issue_label_remove", "x")]) == [p]
    assert integrations.pending([p, _ev("host_write_done", "claim_release", "y")]) == [p]
    # a done that comes before the pending settles nothing
    assert integrations.pending([_ev("host_write_done", "claim_release", "x"), p]) == [p]
    # order of the log is kept, and unrelated or odd lines are skipped
    q = _ev("host_write_pending", "claim_release", "z")
    assert integrations.pending([q, "junk", {"type": 5}, p, None]) == [q, p]

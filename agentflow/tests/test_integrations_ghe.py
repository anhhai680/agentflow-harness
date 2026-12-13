"""The GitHub Enterprise part of the pure host rules in `agentflow/integrations.py` (github-enterprise-e1, C1)."""

from __future__ import annotations

import itertools

import pytest

from agentflow import integrations
from agentflow.integrations import (
    GITHUB_ONLY,
    NO_GHE_CONNECTION_LINE,
    PAIR_GHE_FORGE_TRACKER,
    PAIR_NEEDS_GHE_FORGE,
    PARKED_LINE,
    GheConnection,
    Hosts,
    Parked,
    Switches,
    Usable,
    match_ghe,
    needs,
    parse_ghe_connections,
    resolve_hosts,
    verdict,
)

P = "github_enterprise.connections"
SERVER = GheConnection(0, "github.contoso.com", "fabrikam", "keychain", "token")
GHE = Hosts("github_enterprise", "github_enterprise")


def _parse(*entries):
    return parse_ghe_connections(list(entries))


def _good(**over):
    entry = {"hostname": "github.contoso.com", "organization": "fabrikam", "token": "keychain"}
    entry.update(over)
    return entry


def test_names_lines_and_defaults():
    assert integrations.HOSTS == ("github", "azure_devops", "github_enterprise")
    assert integrations.FORGES == ("github", "azure_repos", "github_enterprise")
    assert integrations.TRACKERS == ("github", "azure_boards", "github_enterprise")
    assert Switches(True, False).github_enterprise is False
    assert integrations.DEFAULT_SWITCHES == Switches(True, False, False)
    assert PARKED_LINE["github_enterprise"] == (
        "This repository uses GitHub Enterprise (off). Turn it on in Your settings → Integrations."
    )
    assert NO_GHE_CONNECTION_LINE == (
        "GitHub Enterprise is on, but no connection matches this repository's host and organization. "
        "Add one in Your settings → Integrations."
    )
    assert integrations.GHE_VULN_LANE == (
        "the vuln lane needs GitHub (Dependabot and its advisories); remove vuln from lanes on GitHub Enterprise."
    )
    assert integrations.GHE_VULN_SYNC == "vuln.sync needs GitHub's Dependabot alerts; set it to false on GitHub Enterprise."
    assert integrations.GHE_VULN_REVIEW == (
        "vuln.dependency_review needs GitHub's dependency review; set it to false on GitHub Enterprise."
    )
    assert PAIR_NEEDS_GHE_FORGE == "GitHub Enterprise issues need a GitHub Enterprise forge"
    assert PAIR_GHE_FORGE_TRACKER == "a GitHub Enterprise forge takes a GitHub Enterprise or Azure Boards tracker"


@pytest.mark.parametrize(
    ("forge_key", "tracker_key", "origin", "want"),
    [
        ("auto", "auto", "github_enterprise", GHE),
        ("auto", "auto", None, Hosts("github", "github")),  # a GHE-looking origin with no connection: as today
        ("github_enterprise", "auto", None, GHE),
        ("github_enterprise", "azure_boards", None, Hosts("github_enterprise", "azure_boards")),
        ("auto", "github_enterprise", "github_enterprise", GHE),
    ],
)
def test_resolve_hosts_ghe(forge_key, tracker_key, origin, want):
    assert resolve_hosts(forge_key, tracker_key, origin) == want
    assert resolve_hosts("auto", "auto", None) == GITHUB_ONLY


@pytest.mark.parametrize(
    ("forge_key", "tracker_key", "origin", "text"),
    [
        ("github", "github_enterprise", None, PAIR_NEEDS_GHE_FORGE),
        ("azure_repos", "github_enterprise", None, PAIR_NEEDS_GHE_FORGE),
        ("auto", "github_enterprise", "github", PAIR_NEEDS_GHE_FORGE),
        ("github_enterprise", "github", None, PAIR_GHE_FORGE_TRACKER),
        ("auto", "github", "github_enterprise", PAIR_GHE_FORGE_TRACKER),
    ],
)
def test_resolve_hosts_refuses_other_ghe_pairs(forge_key, tracker_key, origin, text):
    with pytest.raises(ValueError) as caught:
        resolve_hosts(forge_key, tracker_key, origin)
    assert str(caught.value) == text


def test_needs_ghe():
    assert needs(GHE) == frozenset({"github_enterprise"})
    assert needs(Hosts("github_enterprise", "azure_boards")) == frozenset({"github_enterprise", "azure_devops"})


@pytest.mark.parametrize("on", list(itertools.product([False, True], repeat=3)))
def test_verdict_every_switch_combination(on):
    switches = Switches(*on)
    got = verdict(GHE, switches, None, SERVER)
    assert got == (Usable() if on[2] else Parked("github_enterprise", PARKED_LINE["github_enterprise"]))
    if on[2]:
        assert verdict(GHE, switches, None, None) == Parked("github_enterprise", NO_GHE_CONNECTION_LINE)
    assert verdict(GITHUB_ONLY, switches, None) == (Usable() if on[0] else Parked("github", PARKED_LINE["github"]))


def test_verdict_azure_connection_is_checked_before_the_ghe_one():
    both = Hosts("github_enterprise", "azure_boards")
    on = Switches(False, True, True)
    assert verdict(both, on, None, None) == Parked("azure_devops", integrations.NO_CONNECTION_LINE)
    assert verdict(both, Switches(False, False, True), None, SERVER) == Parked(
        "azure_devops", PARKED_LINE["azure_devops"]
    )


def test_parse_ghe_valid():
    conns, errors = _parse({"hostname": "GitHub.Contoso.com", "organization": "Fabrikam", "token": "keychain"})
    assert errors == []
    assert conns == [GheConnection(0, "github.contoso.com", "fabrikam", "keychain", "token")]
    for over in ({"token": "env:GHE_PAT"}, {"token": "file"}, {"git_auth": "credential_manager"},
                 {"hostname": "contoso.ghe.com"}):
        conns, errors = _parse(_good(**over))
        assert errors == [] and len(conns) == 1, over
    assert _parse(_good(git_auth="credential_manager"))[0][0].git_auth == "credential_manager"


MISSING = "is required and must be a string"
DNS = "must be a DNS name with no scheme, port, path or userinfo"
ITSELF = "names GitHub itself; use the GitHub integration"
OWNER = "must be a GitHub owner name (letters, digits and -, 1 to 39)"
TOKEN = "must be keychain, file, or env:NAME with NAME in capitals, digits and _"


@pytest.mark.parametrize(
    ("entry", "want"),
    [
        *[(_good(**{k: v}), (f"{P}[0].{k}", MISSING)) for k in ("hostname", "organization", "token") for v in (7, None)],
        *[
            ({k: v for k, v in _good().items() if k != key}, (f"{P}[0].{key}", MISSING))
            for key in ("hostname", "organization", "token")
        ],
        *[
            (_good(hostname=h), (f"{P}[0].hostname", DNS))
            for h in ("https://h.example", "h.example:8443", "h.example/x", "u@h.example", "localhost", "-bad.example")
        ],
        *[(_good(hostname=h), (f"{P}[0].hostname", ITSELF)) for h in ("github.com", "api.github.com", "GITHUB.COM")],
        *[(_good(organization=o), (f"{P}[0].organization", OWNER)) for o in ("a" * 40, "-x", "a_b")],
        *[(_good(token=t), (f"{P}[0].token", TOKEN)) for t in ("gh", "env:lower", "keychain ")],
        (_good(git_auth="pat"), (f"{P}[0].git_auth", "must be token or credential_manager")),
        (_good(url="https://x.example"), (f"{P}[0]", "has an unknown key 'url'")),
        ("nope", (f"{P}[0]", "must be a mapping with hostname, organization, token and git_auth keys")),
    ],
)
def test_parse_ghe_errors(entry, want):
    conns, errors = _parse(entry)
    assert conns == []
    assert want in errors


def test_parse_ghe_raw_must_be_a_list():
    assert parse_ghe_connections({"hostname": "h.example"}) == ([], [(P, "must be a list of connections")])
    assert parse_ghe_connections(None) == ([], [(P, "must be a list of connections")])


SHAPES = ["ghp_" + "a" * 36, "github_pat_" + "x" * 30, "gho_" + "b" * 36, "ghs_" + "c" * 36, "0123456789abcdef" * 2 + "01234567"]
SHAPED = "looks like a token; store it in the keychain, a file or a variable"


@pytest.mark.parametrize("secret", SHAPES)
@pytest.mark.parametrize("key", ["token", "hostname", "organization", "url"])
def test_parse_ghe_token_shaped_values_never_echoed(secret, key):
    conns, errors = _parse(_good(**{key: secret}))
    assert conns == []
    assert (f"{P}[0].{key}", SHAPED) in errors
    assert all(secret not in path and secret not in message for path, message in errors)


def test_parse_ghe_token_shaped_key_name_is_hidden():
    secret = "ghp_" + "a" * 36
    conns, errors = _parse(_good(**{secret: "x"}))
    assert conns == []
    assert (f"{P}[0]", "has an unknown key '<hidden>'") in errors
    assert all(secret not in path and secret not in message for path, message in errors)


def test_parse_ghe_repeats_and_bounds():
    conns, errors = _parse(_good(), _good(hostname="GITHUB.contoso.COM", organization="FABRIKAM"))
    assert len(conns) == 1
    assert errors == [(f"{P}[1]", "repeats the hostname and organization of an earlier connection")]
    many = [_good(organization=f"org{i}") for i in range(33)]
    conns, errors = parse_ghe_connections(many)
    assert len(conns) == 32
    assert errors == [(P, "holds more than 32 connections; the rest are not read")]
    conns, errors = _parse(_good(), _good(organization="-bad"), _good(organization="other"))
    assert [c.index for c in conns] == [0, 2]
    assert len(errors) == 1


def test_match_ghe():
    conns = [SERVER, GheConnection(1, "github.contoso.com", "alice", "file", "token")]
    assert match_ghe(conns, "GitHub.Contoso.com", "Fabrikam") is SERVER
    assert match_ghe(conns, "github.contoso.com.evil.test", "fabrikam") is None
    assert match_ghe(conns, "evil.github.contoso.com", "fabrikam") is None
    assert match_ghe(conns, "github.contoso.com", "other") is None
    assert match_ghe(conns, "github.contoso.com", "alice") == conns[1]

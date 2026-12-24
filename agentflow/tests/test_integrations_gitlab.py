"""GitLab L1, C3: parsing and matching the connections of the two GitLab switches."""
from __future__ import annotations

import ast
import itertools
from pathlib import Path

import pytest

from agentflow import integrations_gitlab
from agentflow.integrations import GheConnection
from agentflow.integrations_gitlab import GitLabConnection, match_path, parse_connections, shared_hostnames

SHAPED = "looks like a token; store it in the keychain, a file or a variable"
GOOD = {"path": "fabrikam", "token": "keychain"}


def test_parse_both_kinds():
    conns, errors = parse_connections("gitlab", [{"path": "Fabrikam/Platform", "token": "env:GL_PAT"}])
    assert errors == []
    assert conns == [GitLabConnection(0, "gitlab", "gitlab.com", "fabrikam/platform", "env:GL_PAT", "token")]
    conns, errors = parse_connections("gitlab_enterprise", [{"hostname": "GitLab.Contoso.com", "path": "a",
                                                             "token": "file", "git_auth": "credential_manager"}])
    assert errors == []
    assert (conns[0].kind, conns[0].hostname, conns[0].git_auth) == ("gitlab_enterprise", "gitlab.contoso.com",
                                                                     "credential_manager")


@pytest.mark.parametrize("raw", [None, "x", 7, {"path": "a"}])
def test_a_list_problem_is_reported_at_the_list(raw):
    conns, errors = parse_connections("gitlab", raw)
    assert conns == [] and [at for at, _ in errors] == ["gitlab.connections"]


@pytest.mark.parametrize("entry, where", [
    ("x", "[0]"), ({"path": "a"}, "[0].token"), ({"token": "file"}, "[0].path"), (dict(GOOD, path=2024), "[0].path"),
    (dict(GOOD, token="env:lower"), "[0].token"), (dict(GOOD, git_auth="pat"), "[0].git_auth"),
    (dict(GOOD, hostname="gitlab.com"), "[0]"), (dict(GOOD, extra=1), "[0]"), ({**GOOD, 5: "x"}, "[0]"),
])
def test_one_problem_and_where(entry, where):
    conns, errors = parse_connections("gitlab", [entry, {"path": "ok", "token": "file"}])
    assert [at for at, _ in errors] == [f"gitlab.connections{where}"]
    assert [c.index for c in conns] == [1]  # the bad entry keeps its place


def test_the_hostname_is_required_for_enterprise():
    conns, errors = parse_connections("gitlab_enterprise", [GOOD])
    assert conns == [] and [at for at, _ in errors] == ["gitlab_enterprise.connections[0].hostname"]


@pytest.mark.parametrize("path", ["", "/a", "a/", "a//b", ".", "a/..", "a/-/b", "-a", "a/b.git", "a/b.atom", "a/b.GIT",
                                  "a b", "ä", "\u212a", "a\n", "a%2Fb", "/".join(["a"] * 21), "a" * 513])
def test_bad_paths(path):
    conns, errors = parse_connections("gitlab", [dict(GOOD, path=path)])
    assert conns == [] and [at for at, _ in errors] == ["gitlab.connections[0].path"]


@pytest.mark.parametrize("path", ["a", "A_b.c-d/_x", "/".join(["a"] * 20), "a" * 512])
def test_good_paths(path):
    assert parse_connections("gitlab", [dict(GOOD, path=path)])[1] == []


@pytest.mark.parametrize("hostname", ["https://gitlab.contoso.com", "gitlab.contoso.com:8443", "u@gitlab.contoso.com",
                                      "gitlab.contoso.com/x", "", "gitlab.contoso.com\n", "a" * 254,
                                      "a." * 127 + "com", "git\u212a.contoso.com"])
def test_bad_hostnames(hostname):
    _, errors = parse_connections("gitlab_enterprise", [dict(GOOD, hostname=hostname)])
    assert [at for at, _ in errors] == ["gitlab_enterprise.connections[0].hostname"]


@pytest.mark.parametrize("hostname", ["gitlab.com", "GitLab.com", "x.gitlab.com"])
def test_gitlab_com_is_not_an_enterprise_host(hostname):
    conns, errors = parse_connections("gitlab_enterprise", [dict(GOOD, hostname=hostname)])
    assert conns == []
    assert "use the GitLab integration (gitlab.connections) for gitlab.com" in errors[0][1]


PREFIXES = ("glpat-", "gloas-", "gldt-", "glrt-", "glrtr-", "glcbt-", "gljsrt-", "glptt-", "glft-", "glimt-", "glagent-",
            "glwt-", "glsoat-", "glffct-", "glhcat-")


@pytest.mark.parametrize("prefix", PREFIXES)
@pytest.mark.parametrize("field", ["path", "token", "git_auth", "note"])
def test_a_token_in_any_key_is_refused_and_not_repeated(prefix, field):
    secret = prefix + "x" * 20
    conns, errors = parse_connections("gitlab", [{**GOOD, field: secret}])
    assert conns == []
    assert (f"gitlab.connections[0].{field}", SHAPED) in errors
    assert secret not in repr(errors)


def test_a_token_as_a_hostname_is_refused_and_not_repeated():
    secret = "glpat-" + "x" * 20
    _, errors = parse_connections("gitlab_enterprise", [dict(GOOD, hostname=secret)])
    assert errors == [("gitlab_enterprise.connections[0].hostname", SHAPED)]


def test_unknown_key_names():
    _, errors = parse_connections("gitlab", [{**GOOD, "k" * 60: 1, "glpat-" + "x" * 20: 1}])
    assert "k" * 40 in errors[0][1] and "k" * 41 not in errors[0][1]
    assert "<hidden>" in errors[1][1] and "glpat-" not in repr(errors)


def test_a_repeated_pair_is_an_error_at_the_later_entry():
    conns, errors = parse_connections("gitlab", [GOOD, dict(GOOD, path="FABRIKAM", token="file")])
    assert [at for at, _ in errors] == ["gitlab.connections[1]"] and [c.index for c in conns] == [0]


def test_one_path_on_two_hosts_is_not_a_repeat():
    entries = [dict(GOOD, hostname="gitlab.contoso.com"), dict(GOOD, hostname="gitlab.fabrikam.com")]
    conns, errors = parse_connections("gitlab_enterprise", entries)
    assert errors == [] and [c.index for c in conns] == [0, 1]


def test_at_most_32():
    conns, errors = parse_connections("gitlab", [dict(GOOD, path=f"g{i}") for i in range(33)])
    assert len(conns) == 32 and [at for at, _ in errors] == ["gitlab.connections"]


@pytest.mark.parametrize("project, want", [
    ("fabrikam/api", "fabrikam"), ("Fabrikam/Platform/api", "fabrikam/platform"),
    ("fabrikam/platform/one", "fabrikam/platform/one"), ("fabrikam/platform-x/api", "fabrikam"),
    ("fabrikam-labs/api", None), ("other/fabrikam/api", None),
])
def test_match_path(project, want):
    paths = ["fabrikam", "fabrikam/platform", "fabrikam/platform/one"]
    for order in itertools.permutations(paths):
        conns, _ = parse_connections("gitlab", [dict(GOOD, path=path) for path in order])
        found = match_path(conns, "GITLAB.com", project)
        assert (found.path if found else None) == want
        assert match_path(conns, "gitlab.contoso.com", project) is None


def test_shared_hostnames():
    ghe = [GheConnection(0, "gitlab.contoso.com", "fabrikam", "file", "token"),
           GheConnection(1, "gitlab.com", "fabrikam", "file", "token")]
    enterprise, _ = parse_connections("gitlab_enterprise", [dict(GOOD, hostname="gitlab.fabrikam.com"),
                                                            dict(GOOD, hostname="GitLab.Contoso.com")])
    cloud, _ = parse_connections("gitlab", [GOOD])
    assert shared_hostnames(ghe, [*cloud, *enterprise]) == [enterprise[1]]
    assert shared_hostnames([], enterprise) == []


def test_the_module_is_pure():
    seen: list[str] = []
    for node in ast.walk(ast.parse(Path(integrations_gitlab.__file__).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            seen += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            seen += [f"{module}.{a.name}" for a in node.names] if module == "agentflow" else [module]
    assert {m for m in seen if m.startswith("agentflow")} == {"agentflow.integrations"}
    assert not {m.split(".")[0] for m in seen} & {"os", "subprocess", "urllib", "socket", "ssl", "time", "pathlib"}

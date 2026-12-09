"""The forge module's remote URL parser (docs/agentflow-issue-155-proposal.md §4)."""

import ast
import dataclasses
from pathlib import Path

import pytest

from agentflow import forge
from agentflow.forge import Remote, host_of

GH = Remote(host="github", owner="acme", name="repo")
AZ = Remote(host="azure_repos", org="org", project="p", repo="r")
AZ_SPACE = Remote(host="azure_repos", org="org", project="My Project", repo="r")

# (url, expected Remote). GitHub rows are also run with a `.git` suffix.
GITHUB_FORMS = [
    ("https://github.com/acme/repo", GH),
    ("https://user:secret@github.com/acme/repo", GH),
    ("https://user@github.com/acme/repo", GH),
    ("git@github.com:acme/repo", GH),
    ("ssh://git@github.com/acme/repo", GH),
    ("ssh://git@github.com:22/acme/repo", GH),
    ("https://GitHub.COM/acme/repo", GH),
    ("git@GITHUB.com:acme/repo", GH),
]

AZURE_FORMS = [
    ("https://dev.azure.com/org/p/_git/r", AZ),
    ("https://org@dev.azure.com/org/p/_git/r", AZ),
    ("https://DEV.azure.com/org/p/_git/r", AZ),
    ("https://dev.azure.com/org/My%20Project/_git/r", AZ_SPACE),
    ("https://org.visualstudio.com/DefaultCollection/p/_git/r", AZ),
    ("https://org.visualstudio.com/p/_git/r", AZ),
    ("https://ORG.visualstudio.com/p/_git/r", AZ),
    ("git@ssh.dev.azure.com:v3/org/p/r", AZ),
    ("git@ssh.dev.azure.com:v3/org/My%20Project/r", AZ_SPACE),
    ("ssh://git@ssh.dev.azure.com/v3/org/p/r", AZ),
    ("ssh://git@ssh.dev.azure.com:22/v3/org/p/r", AZ),
    ("org@vs-ssh.visualstudio.com:v3/org/p/r", AZ),
    ("ssh://org@vs-ssh.visualstudio.com/v3/org/p/r", AZ),
]


def _github_rows():
    for url, want in GITHUB_FORMS:
        for suffix in ("", ".git", "/", ".git/"):
            yield url + suffix, want


def _recognised():
    return list(_github_rows()) + [(u, w) for u, w in AZURE_FORMS] + [(u + "/", w) for u, w in AZURE_FORMS]


HOSTILE = [
    # look-alike hosts
    "https://github.com.evil.example/o/r",
    "https://evilgithub.com/o/r",
    "https://github.com./o/r",
    "https://a.b.visualstudio.com/p/_git/r",
    "https://dev.azure.com.evil.example/org/p/_git/r",
    "https://vs-ssh.visualstudio.com/p/_git/r",
    "https://org.visualstudio.com.evil.example/p/_git/r",
    "git@github.com.evil.example:o/r",
    "https://Korg.visualstudio.com/p/_git/r",
    # userinfo tricks
    "https://github.com@evil.example/o/r",
    "https://evil.example\\@github.com/o/r",
    "https://github.com:x@evil.example/o/r",
    "ssh://evil@github.com/o/r",
    "ssh://git:secret@github.com/o/r",
    # hostile segments
    "https://github.com/o/..",
    "https://github.com/../r",
    "https://github.com/./r",
    "https://github.com//r",
    "https://github.com/o//r",
    "https://github.com/o%2Fx/r",
    "https://github.com/o%2fx/r",
    "https://github.com/o%5Cx/r",
    "https://github.com/o%5cx/r",
    "https://github.com/o\\x/r",
    "https://github.com/o/r%0A",
    "https://github.com/o/r\x00",
    "https://github.com/o/r\n",
    "https://github.com/o/%2E%2E",
    "https://github.com/o/%2e%2e",
    "https://github.com/o/%FF",
    "https://dev.azure.com/org/%2E%2E/_git/r",
    "git@github.com:/o/r",
    "git@github.com:o//r",
    # wrong shapes
    "https://github.com/o",
    "https://github.com/o/r/x",
    "https://github.com/",
    "https://dev.azure.com/org/p/r",
    "https://dev.azure.com/org/p/repo/x",
    "https://dev.azure.com/org/p/_git",
    "https://dev.azure.com/org/p/_git/r/extra",
    "https://org.visualstudio.com/DefaultCollection/p/q/_git/r",
    "https://org.visualstudio.com/A/B/p/_git/r",
    "git@ssh.dev.azure.com:org/p/r",
    "git@ssh.dev.azure.com:v3/org/p/r/extra",
    "git@ssh.dev.azure.com:v3/org/p",
    "org@vs-ssh.visualstudio.com:org/p/r",
    "ssh://git@ssh.dev.azure.com/org/p/r",
    # not a remote
    "file:///tmp/r",
    "/tmp/r",
    "http://",
    "https://",
    "http://github.com/o/r",
    "git://github.com/o/r",
    "",
    " https://github.com/o/r",
    # query, fragment, port, homoglyph, empty name
    "https://github.com/o/r?x=1",
    "https://github.com/o/r#y",
    "https://github.com/o/r?",
    "https://github.com:443/o/r",
    "https://github.com:/o/r",
    "https://dev.azure.com:443/org/p/_git/r",
    "ssh://git@github.com:abc/o/r",
    "ssh://git@github.com:/o/r",
    "https://gіthub.com/o/r",
    "https://github.com/o/.git",
    "https://github.com/o/.git/",
]


@pytest.mark.parametrize("url, want", _recognised())
def test_remote_parses_every_recognised_form(url, want):
    assert Remote.parse(url) == want


def test_remote_is_frozen_and_unused_fields_are_empty():
    got = Remote.parse("https://github.com/acme/repo")
    assert (got.org, got.project, got.repo) == ("", "", "")
    got = Remote.parse("https://dev.azure.com/org/p/_git/r")
    assert (got.owner, got.name) == ("", "")
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(got, "host", "github")


def test_remote_keeps_no_userinfo():
    urls = [u for u, _ in _recognised() if "@" in u]
    assert urls
    for url in urls:
        got = Remote.parse(url)
        assert got is not None
        for field in dataclasses.fields(got):
            value = getattr(got, field.name)
            assert "user" not in value and "secret" not in value and "@" not in value, (url, field.name)


@pytest.mark.parametrize("url", HOSTILE)
def test_remote_refuses_hostile_forms(url):
    assert Remote.parse(url) is None
    assert host_of(url) is None


@pytest.mark.parametrize("value", [None, b"https://github.com/o/r", 42, ["x"], {"a": 1}])
def test_remote_refuses_non_strings(value):
    assert Remote.parse(value) is None
    assert host_of(value) is None


def test_host_of_agrees_with_parse():
    for url in [u for u, _ in _recognised()] + HOSTILE:
        parsed = Remote.parse(url)
        assert host_of(url) == (parsed.host if parsed else None), url
    assert host_of("https://github.com/o/r") == "github"
    assert host_of("https://dev.azure.com/org/p/_git/r") == "azure_repos"


def test_forge_module_is_pure():
    tree = ast.parse(Path(forge.__file__).read_text(encoding="utf-8"))
    banned = {"subprocess", "os", "socket", "agentflow.forge_github", "agentflow.tracker_github"}
    imported: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            imported.add(module)
            imported.update(f"{module}.{alias.name}" for alias in node.names)
    assert not imported & banned, imported & banned
    assert not {name.split(".")[0] for name in imported} & {"subprocess", "os", "socket"}
    assert ast.get_docstring(tree)

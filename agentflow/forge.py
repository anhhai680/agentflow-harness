"""The forge: what a code host's pull requests and CI look like to the engine.

This module is pure. It reads no file, no clock, no environment and no network, and it runs no program: it must not
import `subprocess`, `os` or `socket`, nor `forge_github` or `tracker_github` (the host modules import it, never the
other way round). `agentflow/tests/test_forge.py` pins that with an AST check.

This part holds the remote URL parser (docs/agentflow-issue-155-proposal.md §4). A remote URL is untrusted input, so
`Remote.parse` is string handling only and answers `None` for anything it does not recognise exactly: it never
normalises a hostile form into a valid one.
"""

import re
import urllib.parse
from dataclasses import dataclass

GITHUB = "github"
AZURE_REPOS = "azure_repos"

_GITHUB_HOST = "github.com"
_AZURE_HTTPS_HOST = "dev.azure.com"
_AZURE_SSH_HOST = "ssh.dev.azure.com"
_VS_SSH_HOST = "vs-ssh.visualstudio.com"
_VS_SUFFIX = ".visualstudio.com"

# `user@host:path`, the scp form of an ssh remote; only the three known hosts are turned into an ssh:// URL.
_SCP = re.compile(r"^(?P<user>[^@/:]+)@(?P<host>[^@/:]+):(?P<path>.*)$")
# The part of a netloc after the userinfo: a host and, for ssh only, a decimal port.
_HOSTPORT = re.compile(r"^(?P<host>[^:]+)(?::(?P<port>[0-9]{1,5}))?$")
_ORG_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
_ENCODED_SLASH = re.compile(r"%(?:2f|5c)", re.IGNORECASE)


def _has_control(text: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def _segment(raw: str) -> str | None:
    """One path segment, percent-decoded once; None when the raw or the decoded text is hostile."""
    if raw in ("", ".", "..") or "\\" in raw or _ENCODED_SLASH.search(raw) or _has_control(raw):
        return None
    try:
        text = urllib.parse.unquote(raw, errors="strict")
    except ValueError:
        return None
    if text in ("", ".", "..") or "\\" in text or "/" in text or _has_control(text):
        return None
    return text


def _segments(path: str) -> list[str] | None:
    """The path's segments after the leading `/` and at most one trailing `/`, each checked."""
    if not path.startswith("/"):
        return None
    body = path[1:]
    if body.endswith("/"):
        body = body[:-1]
    out = []
    for raw in body.split("/"):
        text = _segment(raw)
        if text is None:
            return None
        out.append(text)
    return out


def _github(segments: list[str]) -> "Remote | None":
    if len(segments) != 2:
        return None
    owner, name = segments
    name = name.removesuffix(".git")
    if not name:
        return None
    return Remote(host=GITHUB, owner=owner, name=name)


def _azure_https(segments: list[str]) -> "Remote | None":
    if len(segments) != 4 or segments[2] != "_git":
        return None
    return Remote(host=AZURE_REPOS, org=segments[0], project=segments[1], repo=segments[3])


def _azure_visualstudio(org: str, segments: list[str]) -> "Remote | None":
    if len(segments) == 4 and segments[0].lower() == "defaultcollection":
        segments = segments[1:]
    if len(segments) != 3 or segments[1] != "_git":
        return None
    return Remote(host=AZURE_REPOS, org=org, project=segments[0], repo=segments[2])


def _azure_ssh(segments: list[str]) -> "Remote | None":
    if len(segments) != 4 or segments[0] != "v3":
        return None
    return Remote(host=AZURE_REPOS, org=segments[1], project=segments[2], repo=segments[3])


@dataclass(frozen=True)
class Remote:
    """A parsed git remote URL. The fields a host does not use are `""`; userinfo is never kept."""

    host: str
    org: str = ""
    project: str = ""
    repo: str = ""
    owner: str = ""
    name: str = ""

    @staticmethod
    def parse(url: object) -> "Remote | None":
        """The remote `url` names, or None for anything that is not exactly a recognised form."""
        if not isinstance(url, str) or not url or _has_control(url) or url != url.strip():
            return None
        if "\\" in url or "?" in url or "#" in url:
            return None
        if "://" not in url:
            match = _SCP.match(url)
            if match is None or not match["host"].isascii() or match["host"].lower() not in (
                _GITHUB_HOST,
                _AZURE_SSH_HOST,
                _VS_SSH_HOST,
            ):
                return None
            url = f"ssh://{match['user']}@{match['host']}/{match['path']}"
        try:
            parts = urllib.parse.urlsplit(url)
        except ValueError:
            return None
        if parts.query or parts.fragment or not parts.netloc.isascii():
            return None
        scheme = parts.scheme.lower()
        if scheme not in ("https", "ssh"):
            return None
        userinfo, at, hostport = parts.netloc.rpartition("@")
        match = _HOSTPORT.match(hostport)
        if match is None:
            return None
        host = match["host"].lower()
        port = match["port"]
        if port is not None and (scheme != "ssh" or not 0 < int(port) < 65536):
            return None
        segments = _segments(parts.path)
        if segments is None:
            return None
        if scheme == "https":
            if host == _GITHUB_HOST:
                return _github(segments)
            if host == _AZURE_HTTPS_HOST:
                return _azure_https(segments)
            org = host.removesuffix(_VS_SUFFIX)
            if host.endswith(_VS_SUFFIX) and org != "vs-ssh" and _ORG_LABEL.match(org):
                return _azure_visualstudio(org, segments)
            return None
        if host == _GITHUB_HOST and userinfo == "git" and at:
            return _github(segments)
        if host == _AZURE_SSH_HOST and userinfo == "git" and at:
            return _azure_ssh(segments)
        if host == _VS_SSH_HOST and userinfo and at:
            return _azure_ssh(segments)
        return None


def host_of(url: object) -> str | None:
    """The host kind (`"github"` or `"azure_repos"`) of a remote URL, or None; `Remote.parse(url).host`."""
    remote = Remote.parse(url)
    return remote.host if remote else None

"""The connections of the two GitLab switches: parsing them and matching a repository to one (issue-279, C3).

This module is pure: it reads no file, clock, process or network, and of the engine it imports `integrations` only.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

from agentflow import integrations

GITLAB_COM = "gitlab.com"
_KEYS = ("path", "token", "git_auth")
_ENTERPRISE_KEYS = ("hostname", *_KEYS)
_GIT_AUTHS = ("token", "credential_manager")
_PATH_MAX = 512
_PATH_DEPTH = 20
_SEGMENT = re.compile(r"[A-Za-z0-9_.-]+")
_TOKEN_PREFIXES = ("glpat-", "gloas-", "gldt-", "glrt-", "glrtr-", "glcbt-", "gljsrt-", "glptt-", "glft-", "glimt-",
                   "glagent-", "glwt-", "glsoat-", "glffct-", "glhcat-")
_SHAPED = "looks like a token; store it in the keychain, a file or a variable"


@dataclass(frozen=True)
class GitLabConnection:
    index: int  # its position in its own connections list (messages name it)
    kind: str  # "gitlab" | "gitlab_enterprise"
    hostname: str  # lower-cased; GITLAB_COM for "gitlab"
    path: str  # lower-cased, no leading or trailing slash
    token: str  # "keychain" | "file" | "env:NAME"
    git_auth: str  # "token" | "credential_manager"


def _shaped(value: object) -> bool:
    """Does this value start with a GitLab token prefix?"""
    return isinstance(value, str) and value.startswith(_TOKEN_PREFIXES)


def _clip(key: object) -> str:
    """An unknown key's name, fit for a message: never a token-shaped one."""
    return "<hidden>" if _shaped(key) else integrations._clip(key)


def _field(entry: dict, key: str, at: str, errors: list[tuple[str, str]], default: str | None = None) -> str | None:
    """The string value of a key (required without a `default`), or None after one error."""
    value = entry.get(key, default)
    if not isinstance(value, str):
        errors.append((f"{at}.{key}", "is required and must be a string" if default is None else "must be a string"))
        return None
    if _shaped(value):
        errors.append((f"{at}.{key}", _SHAPED))
        return None
    return value


def _hostname_problem(host: str) -> str:
    # ASCII first: lower-casing would turn a Kelvin sign into a plain "k"
    name = host.lower()
    if len(name) > 253 or not host.isascii() or integrations._DNS.fullmatch(name) is None:
        return "must be a DNS name with no scheme, port, path or userinfo"
    if name == GITLAB_COM or name.endswith(f".{GITLAB_COM}"):
        return "names gitlab.com; use the GitLab integration (gitlab.connections) for gitlab.com"
    return ""


def _path_problem(path: str) -> str:
    segments = path.split("/") if len(path) <= _PATH_MAX else []
    if not 1 <= len(segments) <= _PATH_DEPTH or not all(
            _SEGMENT.fullmatch(part) and part not in (".", "..") and not part.startswith("-")
            and not part.lower().endswith((".git", ".atom")) for part in segments):
        return ("must be a group, subgroup or project path as in the URL: 1 to 20 names of letters, digits, _, . and -, "
                "joined by /")
    return ""


def parse_connections(kind: str, raw: object) -> tuple[list[GitLabConnection], list[tuple[str, str]]]:
    """The valid connections of `<kind>.connections`, and (dotted path, message) for everything else.

    It never raises. A bad entry is left out of the list but keeps its place in the indexes. A message names the
    reason, never the value (an unknown key's name is cut to 40 characters, and a token-shaped one is hidden)."""
    where = f"{kind}.connections"
    keys = _ENTERPRISE_KEYS if kind == "gitlab_enterprise" else _KEYS
    errors: list[tuple[str, str]] = []
    if not isinstance(raw, list):
        return [], [(where, "must be a list of connections")]
    if len(raw) > integrations.MAX_CONNECTIONS:
        errors.append((where, f"holds more than {integrations.MAX_CONNECTIONS} connections; the rest are not read"))
    found: list[GitLabConnection] = []
    seen: set[tuple[str, str]] = set()
    for index, entry in enumerate(raw[:integrations.MAX_CONNECTIONS]):
        at = f"{where}[{index}]"
        if not isinstance(entry, dict):
            errors.append((at, f"must be a mapping with {', '.join(keys[:-1])} and {keys[-1]} keys"))
            continue
        before = len(errors)
        for key, value in entry.items():
            if key not in keys:
                errors.append((at, f"has an unknown key {_clip(key)!r}"))
                if _shaped(value):
                    errors.append((f"{at}.{_clip(key)}", _SHAPED))
        hostname: str | None = GITLAB_COM
        if kind == "gitlab_enterprise":
            hostname = _field(entry, "hostname", at, errors)
            if hostname is not None:
                problem = _hostname_problem(hostname)
                if problem:
                    errors.append((f"{at}.hostname", problem))
                hostname = hostname.lower()
        path = _field(entry, "path", at, errors)
        if path is not None:
            problem = _path_problem(path)
            if problem:
                errors.append((f"{at}.path", problem))
        token = _field(entry, "token", at, errors)
        if token is not None and not (token in ("keychain", "file") or integrations._TOKEN_ENV.fullmatch(token)):
            errors.append((f"{at}.token", "must be keychain, file, or env:NAME with NAME in capitals, digits and _"))
        git_auth = _field(entry, "git_auth", at, errors, default="token")
        if git_auth is not None and git_auth not in _GIT_AUTHS:
            errors.append((f"{at}.git_auth", "must be token or credential_manager"))
        if len(errors) > before or hostname is None or path is None or token is None or git_auth is None:
            continue
        identity = (hostname, path.lower())
        if identity in seen:
            errors.append((at, f"repeats the {'hostname and path' if 'hostname' in keys else 'path'} of an earlier "
                               "connection"))
            continue
        seen.add(identity)
        found.append(GitLabConnection(index, kind, hostname, path.lower(), token, git_auth))
    return found, errors


def match_path(conns: Sequence[GitLabConnection], hostname: str, project: str) -> GitLabConnection | None:
    """The connection for `project` (its full path): same host, and the longest `path` that equals it or is a
    whole-segment prefix of it, ignoring case. None when no connection covers it."""
    host, wanted = hostname.lower(), project.lower() + "/"
    found = [c for c in conns if c.hostname == host and wanted.startswith(c.path + "/")]
    return max(found, key=lambda c: len(c.path), default=None)


def shared_hostnames(ghe: Sequence[integrations.GheConnection],
                     gitlab: Sequence[GitLabConnection]) -> list[GitLabConnection]:
    """The GitLab Enterprise connections whose hostname a GitHub Enterprise connection also has."""
    taken = {conn.hostname for conn in ghe}
    return [conn for conn in gitlab if conn.kind == "gitlab_enterprise" and conn.hostname in taken]

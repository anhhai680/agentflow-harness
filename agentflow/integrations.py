"""Which code hosts a repository uses, what that needs, and the lines that say so (issue-156, slice A2).

This module is pure: it reads no file, clock, process or network, and it imports no host module. Its one import from
another engine module is `forge.HostError`. The actor that reads the user file and `origin` is `integrations_run.py`;
this module only decides from the values it is handed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import unquote, urlsplit

from agentflow.forge import HostError

HOSTS = ("github", "azure_devops")  # the switch names, in the order verdict() checks them
FORGES = ("github", "azure_repos")
TRACKERS = ("github", "azure_boards")


@dataclass(frozen=True)
class Switches:
    github: bool
    azure_devops: bool


DEFAULT_SWITCHES = Switches(github=True, azure_devops=False)  # the engine defaults


@dataclass(frozen=True)
class Hosts:
    forge: str  # one of FORGES
    tracker: str  # one of TRACKERS


GITHUB_ONLY = Hosts("github", "github")  # A1's answer, a cfg of None, a run with no recorded pair


@dataclass(frozen=True)
class Connection:
    index: int  # its position in azure_devops.connections (messages name it)
    org: str  # lower-cased
    project: str | None  # percent-decoded once; None when the URL names none
    origin: str  # "https://dev.azure.com" or "https://<org>.visualstudio.com", no path
    token: str  # "keychain" | "file" | "env:NAME"
    git_auth: str  # "credential_manager" | "pat"


@dataclass(frozen=True)
class Usable:
    pass


@dataclass(frozen=True)
class Parked:
    host: str  # one of HOSTS
    line: str  # PARKED_LINE[host] or NO_CONNECTION_LINE, verbatim


# The only texts for these cases (C8), used by validate, doctor, run, queue, the dashboard and init.
PARKED_LINE: dict[str, str] = {
    "github": "This repository uses GitHub (off). Turn it on in Your settings → Integrations.",
    "azure_devops": "This repository uses Azure DevOps (off). Turn it on in Your settings → Integrations.",
}
NO_CONNECTION_LINE = (
    "Azure DevOps is on, but no connection matches this repository. Add one in Your settings → Integrations."
)
NOT_YET_ISSUE = "Reading Azure Boards work items arrives in a later release."
BOTH_OFF = "At least one integration must stay on."
NOT_YET_FINDINGS = "Filing findings as Azure Boards work items arrives in a later release; use `human` or `carry`."
AZURE_EVIDENCE_CI = "verify.evidence: ci is not supported on Azure Repos yet; it arrives with Azure DevOps A4. Use local."
AZURE_AUTO_MERGE = "ci.auto_merge is not supported on Azure Repos yet; it arrives with Azure DevOps A5. Leave it empty."
AZURE_KEEP_MERGEABLE = ("ci.keep_mergeable is not supported on Azure Repos yet; it arrives with Azure DevOps A5. "
                        "Leave it empty.")
AZURE_VULN_LANE = "the vuln lane needs GitHub (Dependabot and its advisories); remove vuln from lanes on Azure Repos."
AZURE_VULN_SYNC = "vuln.sync needs GitHub's Dependabot alerts; set it to false on Azure Repos."
AZURE_VULN_REVIEW = "vuln.dependency_review needs GitHub's dependency review; set it to false on Azure Repos."
NOTE_NO_CARDS ="GitHub issue cards are not synced here: this repository's tracker is Azure Boards."


class HostOff(HostError):
    """A call reached a host whose switch is off. `str(e)` is that host's parked line."""

    def __init__(self, host: str) -> None:
        super().__init__(PARKED_LINE[host])
        self.host = host


def resolve_hosts(forge_key: str, tracker_key: str, origin_host: str | None) -> Hosts:
    """The forge and tracker a repository uses. `origin_host` is `forge.host_of(<origin URL>)`, or None."""
    if forge_key != "auto" and forge_key not in FORGES:
        raise ValueError(f"unknown forge.host: {forge_key!r}")
    if tracker_key != "auto" and tracker_key not in TRACKERS:
        raise ValueError(f"unknown tracker.kind: {tracker_key!r}")
    forge = forge_key
    if forge == "auto":
        forge = "azure_repos" if origin_host == "azure_repos" else "github"
    tracker = tracker_key
    if tracker == "auto":
        tracker = "azure_boards" if forge == "azure_repos" else "github"
    return Hosts(forge, tracker)


def needs(hosts: Hosts) -> frozenset[str]:
    """The switches a pair needs on."""
    found: set[str] = set()
    if "github" in (hosts.forge, hosts.tracker):
        found.add("github")
    if hosts.forge == "azure_repos" or hosts.tracker == "azure_boards":
        found.add("azure_devops")
    return frozenset(found)


def verdict(hosts: Hosts, switches: Switches, connection: Connection | None) -> Usable | Parked:
    """Usable, or the parked line that says why not. Never looks at `not_yet`."""
    wanted = needs(hosts)
    for host in HOSTS:
        if host in wanted and not getattr(switches, host):
            return Parked(host, PARKED_LINE[host])
    if "azure_devops" in wanted and connection is None:
        return Parked("azure_devops", NO_CONNECTION_LINE)
    return Usable()


def not_yet(hosts: Hosts, issue: bool) -> str | None:
    """The line for a pair this release does not run yet (`--issue` on an Azure Boards tracker); callers ask only
    after `verdict` is `Usable`."""
    if hosts.tracker == "azure_boards" and issue:
        return NOT_YET_ISSUE
    return None


class Tie(ValueError):
    """Two equally specific connections match."""

    def __init__(self, first: int, second: int) -> None:
        super().__init__(f"connections {first} and {second} match equally")
        self.indexes: tuple[int, int] = (first, second)


MAX_CONNECTIONS = 32
_MAX_DEPTH = 64  # layers.MAX_DEPTH, kept as a literal so this module imports no other engine module
_MAX_NODES = 100_000  # how many values pat_shaped looks at, so a shared-alias bomb costs a bounded walk
_URL_MAX = 512
_ORG = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,49}")
_TOKEN_ENV = re.compile(r"env:[A-Z_][A-Z0-9_]{0,63}")
_ENCODED_SLASH = re.compile(r"%(?:2f|5c)", re.IGNORECASE)
_CLASSIC_PAT = re.compile(r"[a-z2-7]{52}")
_NEW_PAT = re.compile(r"[A-Za-z0-9]{84}")
_TOKEN_SOURCES = ("keychain", "file")
_GIT_AUTHS = ("credential_manager", "pat")
_KEYS = ("url", "token", "git_auth")
_AT = "azure_devops.connections"
_VS_SUFFIX = ".visualstudio.com"


def _pat_value(value: object) -> bool:
    """Is this string one of the two PAT shapes? Length first, so a huge string is never scanned."""
    if not isinstance(value, str):
        return False
    if len(value) == 52:
        return _CLASSIC_PAT.fullmatch(value) is not None
    if len(value) == 84:
        return _NEW_PAT.fullmatch(value) is not None and "AZDO" in value
    return False


def _clip(value: object) -> str:
    """At most 40 printable ASCII characters of an untrusted name, or a fixed word; never a PAT-shaped value."""
    if not isinstance(value, str) or _pat_value(value):
        return "<hidden>"
    text = "".join(ch if " " <= ch <= "~" else "?" for ch in value[:40])
    return text + ("..." if len(value) > 40 else "")


def _project(segment: str) -> tuple[str | None, str]:
    """(project, problem) for one raw path segment: percent-decoded once, then checked."""
    if not segment:
        return None, "has an empty path segment"
    if "\\" in segment or _ENCODED_SLASH.search(segment):
        return None, "has a project with a slash or backslash"
    try:
        name = unquote(segment, errors="strict")
    except (ValueError, UnicodeError):
        return None, "has a project that is not valid UTF-8"
    if not 1 <= len(name) <= 64:
        return None, "has a project that is not 1 to 64 characters"
    if not name.isprintable() or "/" in name or "\\" in name or ".." in name:
        return None, "has a project with a control character, slash, backslash or '..'"
    return name, ""


def _parse_url(url: str) -> tuple[tuple[str, str, str | None] | None, str]:
    """((org, origin, project), problem) for one connection url."""
    if len(url) > _URL_MAX or not all(" " < ch <= "~" for ch in url):
        return None, "must be a plain ASCII https URL with no spaces or control characters"
    if "\\" in url or "?" in url or "#" in url or "@" in url:
        return None, "must have no userinfo, query, fragment or backslash"
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None, "is not a valid URL"
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or port is not None or parts.netloc.lower() != host:
        return None, "must be https://dev.azure.com/<org>[/<project>] or https://<org>.visualstudio.com[/<project>]"
    if parts.query or parts.fragment:
        return None, "must have no query or fragment"
    path = parts.path
    if path.endswith("/"):
        path = path[:-1]  # one trailing slash only; a second leaves an empty segment below
    segments = path[1:].split("/") if path else []
    if host == "dev.azure.com":
        if not segments or len(segments) > 2:
            return None, "must name an organization and at most a project"
        org, rest = segments[0], segments[1:]  # an encoded organization fails the pattern below
    elif host.endswith(_VS_SUFFIX):
        if len(segments) > 1:
            return None, "must name at most a project after the host"
        org, rest = host[: -len(_VS_SUFFIX)], segments
    else:
        return None, "must be on dev.azure.com or <org>.visualstudio.com"
    if not _ORG.fullmatch(org):
        return None, "has an organization that is not 1 to 50 letters, digits or hyphens, starting with one"
    project = None
    if rest:
        project, problem = _project(rest[0])
        if problem:
            return None, problem
    origin = "https://dev.azure.com" if host == "dev.azure.com" else f"https://{host}"
    return (org.lower(), origin, project), ""


def parse_connections(raw: object) -> tuple[list[Connection], list[tuple[str, str]]]:
    """The valid connections of `azure_devops.connections`, and (dotted path, message) for everything else.

    It never raises. A bad entry is left out of the list but keeps its place in the indexes. A message names the
    reason, never the value (a name is cut to 40 characters, and a PAT-shaped one is hidden)."""
    errors: list[tuple[str, str]] = []
    if not isinstance(raw, list):
        return [], [(_AT, "must be a list of connections")]
    if len(raw) > MAX_CONNECTIONS:
        errors.append((_AT, f"holds more than {MAX_CONNECTIONS} connections; the rest are not read"))
    found: list[Connection] = []
    seen: set[tuple[str, str | None]] = set()
    for index, entry in enumerate(raw[:MAX_CONNECTIONS]):
        at = f"{_AT}[{index}]"
        if not isinstance(entry, dict):
            errors.append((at, "must be a mapping with url, token and git_auth keys"))
            continue
        bad = False
        for key in entry:
            if key not in _KEYS:
                errors.append((at, f"has an unknown key {_clip(key)!r}"))
                bad = True
        url = entry.get("url")
        parsed = None
        if not isinstance(url, str):
            errors.append((f"{at}.url", "is required and must be a string"))
            bad = True
        else:
            parsed, problem = _parse_url(url)
            if parsed is None:
                errors.append((f"{at}.url", problem))
                bad = True
        token = entry.get("token", "keychain")
        if not isinstance(token, str) or not (token in _TOKEN_SOURCES or _TOKEN_ENV.fullmatch(token)):
            errors.append((f"{at}.token", "must be keychain, file, or env:NAME with NAME in capitals, digits and _"))
            bad = True
        git_auth = entry.get("git_auth", "credential_manager")
        if not isinstance(git_auth, str) or git_auth not in _GIT_AUTHS:
            errors.append((f"{at}.git_auth", "must be credential_manager or pat"))
            bad = True
        if bad or parsed is None or not isinstance(token, str) or not isinstance(git_auth, str):
            continue
        org, origin, project = parsed
        identity = (org, project.casefold() if project is not None else None)
        if identity in seen:
            errors.append((at, "repeats the organization and project of an earlier connection"))
            continue
        seen.add(identity)
        found.append(Connection(index, org, project, origin, token, git_auth))
    return found, errors


def _one(candidates: list[Connection]) -> Connection | None:
    """The one connection, None for none; Tie with the two lowest indexes for several."""
    ordered = sorted(candidates, key=lambda c: c.index)
    if len(ordered) > 1:
        raise Tie(ordered[0].index, ordered[1].index)
    return ordered[0] if ordered else None


def match(conns: Sequence[Connection], org: str, project: str | None) -> Connection | None:
    """The connection for an `azure_repos` forge: organization, and project when the connection names one.

    The one with a project wins over one without it; a tie at the most specific level raises `Tie`."""
    wanted = org.lower()
    same = [c for c in conns if c.org == wanted]
    if project is not None:
        exact = [c for c in same if c.project is not None and c.project.casefold() == project.casefold()]
        if exact:
            return _one(exact)
    return _one([c for c in same if c.project is None])


def match_project(conns: Sequence[Connection], project: str) -> Connection | None:
    """The connection for a GitHub forge with an `azure_boards` tracker: by project alone (a connection without
    a project never matches). `Tie` when two organizations hold it."""
    wanted = project.casefold()
    return _one([c for c in conns if c.project is not None and c.project.casefold() == wanted])


def pat_shaped(data: object) -> list[str]:
    """The sorted dotted keys (`a.b[2].c`) of every string in `data` that has a PAT's shape. It walks mappings
    and lists only, never deeper than `_MAX_DEPTH`, and never returns a value."""
    found: list[str] = []
    stack: list[tuple[object, str, int]] = [(data, "", 0)]
    budget = _MAX_NODES
    while stack and budget > 0:
        node, path, depth = stack.pop()
        budget -= 1
        if isinstance(node, dict):
            if depth < _MAX_DEPTH:
                for key, value in node.items():
                    stack.append((value, f"{path}.{key}" if path else str(key), depth + 1))
        elif isinstance(node, list):
            if depth < _MAX_DEPTH:
                for i, value in enumerate(node):
                    stack.append((value, f"{path}[{i}]", depth + 1))
        elif path and _pat_value(node):
            found.append(path)
    return sorted(found)


def pending(events: Sequence[dict]) -> list[dict]:
    """The `host_write_pending` events of one run's log, in log order, with no later `host_write_done` of the same
    host, what and target."""
    owed: list[dict] = []
    for event in events:
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind not in ("host_write_pending", "host_write_done"):
            continue
        key = (event.get("host"), event.get("what"), event.get("target"))
        if kind == "host_write_pending":
            owed.append(event)
        else:
            owed = [e for e in owed if (e.get("host"), e.get("what"), e.get("target")) != key]
    return owed


class UnbuiltTracker:
    """The `tracker.Tracker` for `azure_boards` until a later slice builds it. It touches nothing.

    A caller that writes checks `isinstance(tracker, UnbuiltTracker)` first and records `tracker_unsupported`."""

    name = "azure_boards"

    def issue(self, repo: Path, number: str) -> dict:
        raise HostError(NOT_YET_ISSUE)

    def issue_state(self, repo: Path, number: str) -> Any:
        return None

    def issue_status_facts(self, repo: Path, number: str) -> tuple[Any, bool]:
        return None, False

    def open_issues(self, repo: Path, label: str | None, limit: int) -> tuple[Any, bool]:
        return [], False

    def add_label(self, repo: Path, number: str, label: str) -> None:
        return None

    def remove_label(self, repo: Path, number: str, label: str) -> None:
        return None

    def create_label(self, repo: Path, label: str, description: str | None = None) -> None:
        return None

    def comment(self, repo: Path, number: str, body_file: Path) -> None:
        return None

    def link_pr(self, repo: Path, number: str, url: str) -> str:
        return ""

    def create_issue(self, repo: Path, title: str, body_file: Path, labels: Sequence[str]) -> str:
        raise HostError(NOT_YET_FINDINGS)

    def closing_line(self, number: str, epic: bool) -> str:
        return ""
